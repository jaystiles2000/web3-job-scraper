"""Find each target company's careers page, work out what runs it, and
check it really belongs to the company before saving it.

Rules (Jay, 15 Dec 2026):
  1. Find the website (Sheet, GitHub organisation, likely web addresses),
     then the careers page, then the platform (Ashby, Greenhouse, Lever,
     Workable, Teamtailor, Getro, Notion or custom).
  2. Verify before saving: the board links back to the company's own
     website, or its ads name the company. Save the careers URL, platform,
     how it's read and a confidence level. Anything uncertain is flagged
     for Jay, never guessed.
  3. No careers page: mark it and recheck monthly. New rows in the Sheet
     (companies Jay adds or approves) are discovered on the next run.
  5. Bot checks and CAPTCHAs are never bypassed: the row is marked
     blocked with another route to try.

A company with no careers page of its own is looked up on the job boards
the daily feed already reads (jobs.solana.com first, then the VC and
ecosystem boards). If it lists open roles there, that becomes its careers
source (Jay, 15 Dec 2026).

Results go to the Sheet's Targets tab. Jay gets a Telegram summary with the
companies that need him. The log prints counts only (the repo is public).
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import web3_job_scraper as w  # noqa: E402
import patches  # noqa: E402
from company_names import exact_company_key, normalise_company  # noqa: E402
from sheet import REJECTED_COL, SUGGESTED_COL  # noqa: E402

TIMEOUT = 20
HOST_DELAY = 0.4
RECHECK_DAYS = 30
PER_RUN = int(os.environ.get("DISCOVERY_PER_RUN", "50"))
AD_SAMPLE = 5
GITHUB_SEARCH_DELAY = 2.1        # GitHub allows 30 searches a minute
BOARD_DELAY = 0.3                # between requests to a job board's search
BOARD_PAGES = 80                 # 12 companies a page, so up to 960 per board
BOARD_JOB_PAGES = 10             # 20 roles a page

WATCHING = "watching"
NEEDS_JAY = "needs Jay"
NO_PAGE = "no careers page"
NO_SITE = "website not found"
BLOCKED = "blocked"
OFF = "off"
CONFIRMED = "confirmed by jay"
# Matched on name alone: watched, and Jay confirms it (Jay, 16 Dec 2026).
CHECK = "check"
WATCHED_CONFIDENCE = ("high", "medium", CHECK)
# A website taken from jobs.solana.com by name alone.
SITE_BY_NAME = "jobs.solana.com, same name"

API_PLATFORMS = {"Ashby", "Greenhouse", "Lever", "Workable", "Recruitee", "Breezy",
                 "SmartRecruiters", "Personio", "Pinpoint"}

# (platform, pattern whose group 1 is the board's id). Checked against
# links, page source and final URLs.
ATS_PATTERNS = [
    ("Ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9._%-]+)"),
    ("Ashby", r"ashbyhq\.com/([A-Za-z0-9._%-]+)/embed"),
    ("Greenhouse", r"greenhouse\.io/embed/job_board(?:/js)?\?for=([A-Za-z0-9_-]+)"),
    ("Greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/([A-Za-z0-9_-]+)"),
    ("Lever", r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9._-]+)"),
    ("Workable", r"apply\.workable\.com/([A-Za-z0-9_-]+)"),
    ("Teamtailor", r"([a-z0-9-]+)\.teamtailor\.com"),
    ("Recruitee", r"([a-z0-9-]+)\.recruitee\.com"),
    ("Breezy", r"([a-z0-9-]+)\.breezy\.hr"),
    ("Personio", r"([a-z0-9-]+)\.jobs\.personio\.(?:de|com)"),
    ("Pinpoint", r"([a-z0-9-]+)\.pinpointhq\.com"),
    ("SmartRecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)"),
    ("Wellfound", r"wellfound\.com/company/([a-z0-9-]+)"),
    ("Notion", r"([a-z0-9-]+\.notion\.site/[A-Za-z0-9/_?=%-]+)"),
]
_BAD_IDS = {"embed", "api", "v0", "v1", "js", "www", "jobs", "careers", "app", "static", "assets"}

_CAREER_TEXT_RE = re.compile(
    r"\b(careers?|jobs|join (?:us|the team|our team)|we'?re hiring|work with us|open (?:roles|positions))\b",
    re.IGNORECASE)
_CAREER_HREF_RE = re.compile(r"/(careers?|jobs|join(?:-us)?|hiring|work-with-us|open-roles)(?:[/?#]|$)",
                             re.IGNORECASE)
_PARKED_RE = re.compile(r"domain (?:is )?for sale|buy this domain|parked (?:free|domain)|domain parking",
                        re.IGNORECASE)
_TLDS = ["com", "xyz", "io", "fi", "so", "network", "foundation", "org", "finance", "app", "ai", "co",
         "trade", "exchange", "fun", "gg"]
_SOCIAL = re.compile(r"twitter\.com|x\.com|linkedin\.com|github\.com|discord|t\.me|medium\.com|youtube|"
                     r"facebook|instagram|mirror\.xyz|substack", re.IGNORECASE)


@dataclass
class Page:
    url: str
    status: int
    text: str
    blocked: str = ""


@dataclass
class Finding:
    website: str = ""
    website_how: str = ""      # "Sheet", "GitHub", "guessed"
    website_solana: bool = False
    careers_url: str = ""
    platform: str = ""
    how_read: str = ""
    confidence: str = ""       # high, medium, uncertain
    evidence: list[str] = field(default_factory=list)
    status: str = ""

    def as_row(self, today: str) -> dict:
        return {"Website": self.website, "Careers URL": self.careers_url, "Platform": self.platform,
                "How read": self.how_read, "Confidence": self.confidence,
                "Evidence": ". ".join(self.evidence)[:400], "Status": self.status, "Last checked": today}


# ---------------------------------------------------------------------------
# Fetching (polite, never past a bot check)
# ---------------------------------------------------------------------------

_LAST_HIT: dict[str, float] = {}


def _blocked(status: int, text: str) -> str:
    if w._BOT_CHECK_RE.search(text[:5000]):
        return "bot check or CAPTCHA"
    if status in (401, 403, 429):
        return f"refused ({status})"
    return ""


def fetch(url: str) -> Page | None:
    host = urlparse(url).netloc
    wait = HOST_DELAY - (time.time() - _LAST_HIT.get(host, 0.0))
    if wait > 0 and HOST_DELAY:
        time.sleep(wait)
    _LAST_HIT[host] = time.time()
    try:
        r = requests.get(url, headers=w.HEADERS, timeout=TIMEOUT)
    except requests.RequestException:
        return None
    text = r.text or ""
    return Page(getattr(r, "url", url) or url, r.status_code, text, _blocked(r.status_code, text))


def render(url: str) -> Page | None:
    """Load a JavaScript page in a headless browser. Stops at a bot check."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(user_agent=w.HEADERS["User-Agent"])
            resp = page.goto(url, timeout=45000, wait_until="load")
            page.wait_for_timeout(2500)
            html_text, final = page.content(), page.url
            status = resp.status if resp else 200
            browser.close()
    except Exception:  # noqa: BLE001
        return None
    return Page(final, status, html_text, _blocked(status, html_text))


def _json(url: str):
    page = fetch(url)
    if page is None or page.status >= 400:
        return None
    try:
        return json.loads(page.text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Names and web addresses
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Pages that were wrong for a company (Jay, 16 and 22 Dec 2026)
# ---------------------------------------------------------------------------
JAY_CHECKED_NO_PAGE = "Jay checked, no careers page"


def norm_page(url: str) -> str:
    """A careers page address in one spelling: no https, www or trailing slash."""
    u = (url or "").strip()
    if not u:
        return ""
    p = urlparse(u if "://" in u else "https://" + u)
    host = p.netloc.lower().removeprefix("www.")
    return host + p.path.rstrip("/").lower() + (f"?{p.query}" if p.query else "")


def _page_list(cell: str) -> list[str]:
    return [u for u in re.split(r"[\s,]+", cell or "") if u.strip()]


def rejected_pages(row: dict) -> set[str]:
    return {norm_page(u) for u in _page_list(row.get(REJECTED_COL, ""))}


def with_rejected(row: dict, url: str) -> str:
    """The row's Rejected pages cell with url added."""
    have = _page_list(row.get(REJECTED_COL, ""))
    if norm_page(url) and norm_page(url) not in {norm_page(u) for u in have}:
        have.append(url.strip())
    return " ".join(have)


def is_rejected(url: str, rejected: set[str]) -> bool:
    return bool(url) and norm_page(url) in rejected


def remember_rejections(tab, rows: list[dict], today: str) -> Counter:
    """Before the finder looks at anything: pages Jay deleted or replaced
    since the last run go into Rejected pages. A "needs Jay" row whose
    guess he deleted becomes "no careers page". Rows changed here are
    updated in place, so the rest of the run sees them."""
    counts: Counter = Counter()
    for row in rows:
        url = (row.get("Careers URL") or "").strip()
        suggested = (row.get(SUGGESTED_COL) or "").strip()
        status = (row.get("Status") or "").strip().lower()
        evidence = row.get("Evidence") or ""
        confirmed = (row.get("Confidence") or "").strip().lower() == CONFIRMED
        changes: dict = {}
        if suggested and norm_page(url) != norm_page(suggested):
            changes = {REJECTED_COL: with_rejected(row, suggested), SUGGESTED_COL: ""}
            counts["pages you deleted or replaced, never suggested again"] += 1
        elif not suggested and url and not confirmed and status not in ("", NO_PAGE, NO_SITE):
            changes = {SUGGESTED_COL: url}       # rows from before pages were remembered
        if not url and status == NEEDS_JAY.lower() and "discovery failed" not in evidence:
            changes.update({"Status": NO_PAGE, "Platform": "", "How read": "", "Confidence": "",
                            "Evidence": f"{JAY_CHECKED_NO_PAGE} ({today}). Job boards are still checked, "
                                        f"and the website again monthly",
                            "Last checked": today})
            counts["rows you cleared, now no careers page"] += 1
        if changes:
            tab.update_cells(row["_row"], changes)
            row.update(changes)
    return counts


def domain(url: str) -> str:
    host = urlparse(url if "//" in url else f"https://{url}").netloc.lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


def _same_site(a: str, b: str) -> bool:
    da, db = domain(a), domain(b)
    return bool(da and db) and (da == db or da.endswith("." + db) or db.endswith("." + da))


def _name_tokens(company: str) -> list[str]:
    n = re.split(r"\s*[/|(]\s*", company.strip().lower())[0]
    words = re.sub(r"[^a-z0-9]+", " ", n).split()
    while len(words) > 1 and words[-1] in {"labs", "lab", "protocol", "network", "foundation", "finance",
                                           "inc", "ltd", "technologies", "markets", "exchange", "xyz"}:
        words.pop()
    return words


def slug_candidates(company: str) -> list[str]:
    """Board ids to try, the full name first. "Nova Labs" tries novalabs and
    nova-labs before nova, which can be another company's board, such as a
    sister foundation's (16 Dec 2026)."""
    full = re.sub(r"[^a-z0-9]+", " ", re.split(r"\s*[/|(]\s*", company.strip().lower())[0]).split()
    full = [x for x in full if x not in {"inc", "ltd", "llc", "limited"}]
    words = _name_tokens(company)
    out = []
    for s in ("".join(full), "-".join(full), "".join(words), "-".join(words), words[0] if words else ""):
        if s and s not in out:
            out.append(s)
    return out


def _names_match(a: str, b: str) -> bool:
    return bool(normalise_company(a)) and normalise_company(a) == normalise_company(b)


def _mentions(text: str, company: str) -> bool:
    words = _name_tokens(company)
    if not words:
        return False
    return bool(re.search(r"\b" + r"[\s-]?".join(map(re.escape, words)) + r"\b", text, re.IGNORECASE))


def _crypto(text: str) -> bool:
    return bool(w.JAY_CRYPTO_CONTEXT_RE.search(text or ""))


# ---------------------------------------------------------------------------
# 1. Website
# ---------------------------------------------------------------------------

def website_from_github(company: str) -> str:
    token = os.environ.get("GITHUB_TOKEN", "")
    headers = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    if GITHUB_SEARCH_DELAY:
        time.sleep(GITHUB_SEARCH_DELAY)
    try:
        r = requests.get("https://api.github.com/search/users",
                         params={"q": f"{' '.join(_name_tokens(company))} type:org", "per_page": 5},
                         headers=headers, timeout=TIMEOUT)
        items = r.json().get("items", []) if r.status_code == 200 else []
    except (requests.RequestException, ValueError):
        return ""
    for item in items:
        try:
            org = requests.get(f"https://api.github.com/orgs/{item['login']}", headers=headers,
                               timeout=TIMEOUT).json()
        except (requests.RequestException, ValueError, KeyError):
            continue
        blog = (org.get("blog") or "").strip()
        if blog and (_names_match(org.get("name") or "", company) or _names_match(item["login"], company)):
            return blog if blog.startswith("http") else f"https://{blog}"
    return ""


def website_by_guessing(company: str) -> tuple[str, bool]:
    """Try likely addresses. Accept one only if the page names the company,
    talks about crypto and isn't a parked domain. Returns (address, whether
    the site mentions Solana)."""
    for slug in slug_candidates(company)[:2]:
        for tld in _TLDS:
            url = f"https://{slug}.{tld}"
            page = fetch(url)
            if page is None or page.status >= 400 or page.blocked:
                continue
            soup = BeautifulSoup(page.text, "lxml")
            title = (soup.title.get_text(" ") if soup.title else "")
            meta = " ".join(m.get("content", "") for m in soup.find_all("meta")
                            if m.get("property") in ("og:site_name", "og:title") or m.get("name") == "description")
            body = soup.get_text(" ")[:20000]
            if _PARKED_RE.search(body) or not _mentions(f"{title} {meta}", company):
                continue
            if _crypto(f"{title} {meta} {body}"):
                return page.url, bool(w.JAY_SOLANA_RE.search(f"{title} {meta} {body}"))
    return "", False


# ---------------------------------------------------------------------------
# 2. Careers page and platform
# ---------------------------------------------------------------------------

def detect_ats(text: str) -> tuple[str, str]:
    """(platform, board id) for the first job platform found in a URL or page."""
    for platform, pattern in ATS_PATTERNS:
        for m in re.finditer(pattern, text, re.IGNORECASE):
            board = m.group(1).strip("/")
            if board.lower() not in _BAD_IDS:
                return platform, board
    return "", ""


def board_url(platform: str, board: str) -> str:
    return {
        "Ashby": f"https://jobs.ashbyhq.com/{board}",
        "Greenhouse": f"https://job-boards.greenhouse.io/{board}",
        "Lever": f"https://jobs.lever.co/{board}",
        "Workable": f"https://apply.workable.com/{board}",
        "Teamtailor": f"https://{board}.teamtailor.com/jobs",
        "Recruitee": f"https://{board}.recruitee.com",
        "Breezy": f"https://{board}.breezy.hr",
        "Personio": f"https://{board}.jobs.personio.de",
        "Pinpoint": f"https://{board}.pinpointhq.com",
        "SmartRecruiters": f"https://jobs.smartrecruiters.com/{board}",
        "Wellfound": f"https://wellfound.com/company/{board}/jobs",
        "Notion": f"https://{board}",
    }.get(platform, board)


def career_links(page: Page) -> list[str]:
    soup = BeautifulSoup(page.text, "lxml")
    ats, own, other = [], [], []
    for a in soup.select("a[href]"):
        href = urljoin(page.url, a["href"].strip())
        if not href.startswith("http") or _SOCIAL.search(domain(href)):
            continue
        if detect_ats(href)[0]:
            ats.append(href)
        elif _CAREER_TEXT_RE.search(a.get_text(" ")) or _CAREER_HREF_RE.search(urlparse(href).path):
            (own if _same_site(href, page.url) else other).append(href)
    seen, out = set(), []
    for href in ats + own + other:
        if href not in seen:
            seen.add(href)
            out.append(href)
    return out


def _few_links(page: Page) -> bool:
    return len(re.findall(r"<a\s", page.text, re.IGNORECASE)) < 5


def read_method(platform: str, page: Page | None) -> str:
    if platform in API_PLATFORMS:
        return "API"
    if platform == "Getro":
        return "Getro data"
    if platform == "Teamtailor":
        return "RSS"
    if platform == "Notion":
        return "Playwright + Claude"
    if page is not None:
        soup = BeautifulSoup(page.text, "lxml")
        if w._jsonld_jobposting(soup):
            return "JSON in page"
        if soup.find("link", attrs={"type": re.compile("rss|atom")}):
            return "RSS"
        return "Playwright + Claude" if _few_links(page) else "page + Claude"
    return "Playwright + Claude"


def inspect_careers_page(url: str) -> tuple[str, str, str, Page | None]:
    """(careers URL, platform, board id, page) for a careers link."""
    platform, board = detect_ats(url)
    if platform:
        return board_url(platform, board), platform, board, None
    page = fetch(url)
    if page is not None and not page.blocked and page.status < 400 and _few_links(page):
        page = render(url) or page
    if page is None or page.status >= 400:
        return "", "", "", page
    if page.blocked:
        return page.url, "", "", page
    platform, board = detect_ats(page.url + " " + page.text)
    if platform:
        return board_url(platform, board), platform, board, page
    if "__NEXT_DATA__" in page.text and "getro" in page.text.lower():
        return page.url, "Getro", "", page
    return page.url, "Custom", "", page


# ---------------------------------------------------------------------------
# 3. Checking a job board really is the company's
# ---------------------------------------------------------------------------

def board_ads(platform: str, board: str) -> tuple[str, str, list[str]]:
    """(board's own name, board's own website, text of up to AD_SAMPLE ads)."""
    name = site = ""
    ads: list[str] = []
    if platform == "Greenhouse":
        info = _json(f"https://boards-api.greenhouse.io/v1/boards/{board}") or {}
        name = info.get("name", "") if isinstance(info, dict) else ""
        data = _json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true") or {}
        ads = [w._html_to_text(j.get("content", "")) for j in (data.get("jobs") or [])[:AD_SAMPLE]]
    elif platform == "Lever":
        data = _json(f"https://api.lever.co/v0/postings/{board}?mode=json") or []
        ads = [j.get("descriptionPlain", "") or "" for j in data[:AD_SAMPLE] if isinstance(j, dict)]
    elif platform == "Ashby":
        data = _json(f"https://api.ashbyhq.com/posting-api/job-board/{board}") or {}
        ads = [j.get("descriptionPlain", "") or "" for j in (data.get("jobs") or [])[:AD_SAMPLE]]
        page = fetch(f"https://jobs.ashbyhq.com/{board}")
        if page is not None:
            m = re.search(r'"publicWebsite"\s*:\s*"([^"]+)"', page.text)
            site = m.group(1) if m else ""
            m = re.search(r'"organization"\s*:\s*\{[^{}]*?"name"\s*:\s*"([^"]+)"', page.text)
            name = m.group(1) if m else ""
    elif platform == "Workable":
        data = _json(f"https://apply.workable.com/api/v1/widget/accounts/{board}") or {}
        name = data.get("name", "") if isinstance(data, dict) else ""
        ads = [j.get("title", "") for j in (data.get("jobs") or [])[:AD_SAMPLE]] if isinstance(data, dict) else []
    if not site and platform in ("Greenhouse", "Lever"):
        page = fetch(board_url(platform, board))
        if page is not None:
            for m in re.finditer(r'<a[^>]+href="(https?://[^"]+)"[^>]*>', page.text):
                tag, host = m.group(0).lower(), domain(m.group(1))
                if ("logo" in tag or "home" in tag) and not re.search(
                        r"greenhouse|lever\.co|ashbyhq|" + _SOCIAL.pattern, host):
                    site = m.group(1)
                    break
    return name, site, [a for a in ads if a]


def verify_board(company: str, website: str, platform: str, board: str) -> tuple[str, list[str]]:
    """Confidence (high, medium, uncertain) that a job board found by guessing
    its id belongs to the company, with the reasons."""
    name, site, ads = board_ads(platform, board)
    evidence = [f"{platform} board '{board}'"]
    if name:
        evidence.append(f"board calls itself '{name[:50]}'")
    if site:
        evidence.append(f"board's website is {domain(site)}")
        if website and _same_site(site, website):
            return "high", evidence + ["matches the company's website"]
        if website:
            return "uncertain", evidence + [f"but the company's website is {domain(website)}"]
    naming = sum(1 for a in ads if _mentions(a, company))
    crypto = sum(1 for a in ads if _crypto(a))
    evidence.append(f"{naming} of {len(ads)} ads name the company, {crypto} mention crypto")
    if naming >= 2 and crypto >= 1:
        return "medium", evidence
    return "uncertain", evidence


def probe_boards(company: str) -> list[tuple[str, str]]:
    """Job boards on the big platforms whose id looks like the company name."""
    found = []
    for slug in slug_candidates(company):
        checks = [
            ("Ashby", f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
             lambda d: isinstance(d, dict) and isinstance(d.get("jobs"), list)),
            ("Greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{slug}",
             lambda d: isinstance(d, dict) and bool(d.get("name"))),
            ("Lever", f"https://api.lever.co/v0/postings/{slug}?mode=json", lambda d: isinstance(d, list)),
        ]
        for platform, url, ok in checks:
            if ok(_json(url)) and (platform, slug) not in found:
                found.append((platform, slug))
    return found


# ---------------------------------------------------------------------------
# 4. The job boards the feed already reads (Jay, 15 and 16 Dec 2026)
# ---------------------------------------------------------------------------
# Rows the finder couldn't settle (no careers page, website not found,
# blocked, needs Jay) are looked up on jobs.solana.com and the VC and
# ecosystem boards. So are watched rows whose careers page waits for the
# Claude step, or whose ads on a board sit on another job platform.

# Evidence notes that mean a row was looked up on the boards, so it isn't
# looked up again. A monthly recheck rewrites Evidence, so it is looked up
# again then.
BOARDS_CHECKED = "not on the job boards the feed reads"
BOARDS_SEEN = "checked against the job boards"
SOLANA_BOARD = "jobs.solana.com"
GETRO_BOARD = "Getro board"
CLAUDE_READS = ("page + Claude", "Playwright + Claude")
# A website on a shared host says nothing about which company it is.
_SHARED_HOSTS = re.compile(r"github\.io|notion\.site|gitbook\.io|linktr\.ee|vercel\.app|netlify\.app|"
                           r"carrd\.co|substack\.com|medium\.com|webflow\.io|framer\.(?:app|website)")

# Groups in Jay's summary.
ON_A_BOARD = "found on a job board"
ON_A_BOARD_CHECK = "found on a job board by name only"
SITE_FROM_BOARD = "website taken from jobs.solana.com"
MOVED_TO_BOARD = "now read from a job board"


@dataclass
class BoardCompany:
    board: str        # the board's address, e.g. jobs.solana.com
    origin: str       # https://jobs.solana.com
    cid: str          # the board's id on Getro
    org_id: int       # the company's id on the board
    name: str
    domain: str
    jobs: int         # open roles listed


def _board_post(url: str, origin: str, body: dict) -> dict:
    if BOARD_DELAY:
        time.sleep(BOARD_DELAY)
    headers = dict(w.HEADERS, **{"Accept": "application/json", "Content-Type": "application/json",
                                 "Origin": origin, "Referer": origin + "/"})
    r = requests.post(url, json=body, headers=headers, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    return (data.get("results") or {}) if isinstance(data, dict) else {}


def board_page_url(c: BoardCompany) -> str:
    """The board's jobs page showing only this company's roles. Jay can open
    it in a browser, and the watcher reads it."""
    return f"{c.origin}/jobs?organization.id={c.org_id}"


def board_index(boards=None) -> tuple[list[BoardCompany], int]:
    """Every company on the Getro boards the feed reads, with its number of
    open roles. Returns (companies, number of boards that couldn't be read)."""
    out: list[BoardCompany] = []
    failed = 0
    for _, _, base_url in (boards if boards is not None else w.GETRO_BOARDS):
        origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
        page = fetch(base_url)
        data = w._next_data(page.text) if page is not None and page.status < 400 and not page.blocked else None
        cid = w._getro_collection_id(data) if data else None
        if not cid:
            failed += 1
            continue
        seen = 0
        try:
            for n in range(BOARD_PAGES):
                res = _board_post(w.GETRO_COMPANIES_API.format(cid=cid), origin,
                                  {"hitsPerPage": 12, "page": n, "filters": {}, "query": ""})
                batch = res.get("companies") or []
                seen += len(batch)
                for c in batch:
                    if str(c.get("id") or "").isdigit():
                        out.append(BoardCompany(domain(origin), origin, cid, int(c["id"]), str(c.get("name") or ""),
                                                domain(str(c.get("domain") or "")),
                                                int(c.get("active_jobs_count") or 0)))
                if not batch or seen >= (res.get("count") or 0):
                    break
        except (requests.RequestException, ValueError, RuntimeError, TypeError):
            failed += 1
    return out, failed


def _site(url: str) -> str:
    """The website's address, or "" for a shared host like github.io."""
    site = domain(url) if url else ""
    return "" if site and _SHARED_HOSTS.search(site) else site


def board_match(company: str, website: str, index: list[BoardCompany],
                by_name: bool = True) -> tuple[BoardCompany | None, str]:
    """The company's listing with open roles, and how sure we are. The same
    website is high. The same exact name, when one side has no website, is
    "check" for Jay to confirm, since names can clash. The same name with a
    different website is another company and is skipped. jobs.solana.com
    wins, then the listing with most roles."""
    site, key = _site(website), exact_company_key(company)
    best = None
    for c in index:
        if c.jobs <= 0:
            continue
        theirs = _site(c.domain)
        if site and theirs and _same_site(site, theirs):
            confidence = "high"
        elif by_name and key and exact_company_key(c.name) == key and not (site and theirs):
            confidence = CHECK
        else:
            continue
        rank = (confidence != "high", c.board != SOLANA_BOARD, -c.jobs)
        if best is None or rank < best[0]:
            best = (rank, c, confidence)
    return (best[1], best[2]) if best else (None, "")


def solana_website(company: str, index: list[BoardCompany]) -> str:
    """The website of the company with exactly the same name on
    jobs.solana.com, open roles or not (Jay, 16 Dec 2026)."""
    key = exact_company_key(company)
    same = sorted((c for c in index if c.board == SOLANA_BOARD and key
                   and exact_company_key(c.name) == key and _site(c.domain)), key=lambda c: -c.jobs)
    return f"https://{_site(same[0].domain)}" if same else ""


def board_jobs(c: BoardCompany) -> list[dict]:
    """The company's open roles on the board, from the board's own search."""
    jobs: list[dict] = []
    for n in range(BOARD_JOB_PAGES):
        res = _board_post(w.GETRO_API.format(cid=c.cid), c.origin,
                          {"hitsPerPage": 20, "page": n, "filters": {"organization.id": [c.org_id]}, "query": ""})
        batch = res.get("jobs") or []
        jobs += [j for j in batch if (j.get("organization") or {}).get("id") == c.org_id]
        if not batch or len(jobs) >= (res.get("count") or 0):
            break
    return jobs


def ad_boards(jobs: list[dict]) -> Counter:
    """How many of these ads link to each job platform board."""
    found = Counter(detect_ats(str(j.get("url") or "")) for j in jobs)
    found.pop(("", ""), None)
    return found


def board_source(c: BoardCompany, jobs: list[dict] | None = None) -> tuple[str, str, str, str]:
    """(careers URL, platform, how read, evidence) for a company's listing.
    When most of its ads link to one board with a public feed (Ashby,
    Greenhouse and so on) and none to another, that board is read directly.
    Otherwise the listing itself, which has every role in one place."""
    evidence = f"listed on {c.board} with {c.jobs} open role{'' if c.jobs == 1 else 's'}"
    if jobs is None:
        try:
            jobs = board_jobs(c)
        except (requests.RequestException, ValueError, RuntimeError, TypeError):
            jobs = []
    found = ad_boards(jobs)
    if len(found) == 1:
        (platform, board), n = found.most_common(1)[0]
        if n * 2 > len(jobs) and platform in API_PLATFORMS:
            return (board_url(platform, board), platform, read_method(platform, None),
                    f"{evidence}, and its ads there link to its {platform} board")
    if len(found) > 1:
        evidence += f", with ads on {len(found)} different job boards"
    return board_page_url(c), GETRO_BOARD, GETRO_BOARD, evidence


def _with_note(evidence: str, note: str) -> str:
    """Evidence with a note at the end, earlier text cut to fit 400 characters."""
    before = (evidence or "").strip().rstrip(".")[:400 - len(note) - 2]
    return f"{before}. {note}" if before else note


def _boards_checked(row: dict) -> bool:
    ev = (row.get("Evidence") or "").lower()
    return BOARDS_CHECKED in ev or BOARDS_SEEN in ev or "listed on " in ev


# --- Why a row needs Jay, so his list can be grouped (Jay, 16 Dec 2026) ---

NEEDS_YOU = "Needs you: "
_REASONS = (
    ("discovery failed", "the finder hit an error"),
    ("careers page you confirmed has gone", "the careers page you confirmed has gone"),
    ("but the company's website is", "the job board's own website is a different site"),
    ("ads name the company", "few of the job board's ads name the company"),
    ("doesn't mention solana", "website guessed from the name, and it doesn't mention Solana"),
    ("found at the monthly recheck", "found at the monthly recheck, after you checked there was none"),
)
OTHER_REASON = "other"


def needs_jay_reason(evidence: str) -> str:
    ev = (evidence or "").lower()
    if ev.startswith(NEEDS_YOU.lower()):
        ev = ev[len(NEEDS_YOU):].split(".", 1)[0]
        for _, reason in _REASONS:
            if ev == reason.lower():
                return reason
    return next((reason for clue, reason in _REASONS if clue in ev), OTHER_REASON)


def label_needs_jay(evidence: str) -> str:
    """Evidence that starts with the reason, so sorting the Evidence column
    groups Jay's list by reason. The Careers URL stays as the best guess."""
    ev = (evidence or "").strip()
    if ev.lower().startswith(NEEDS_YOU.lower()):
        return ev
    reason = needs_jay_reason(ev)
    return f"{NEEDS_YOU}{reason}. {ev}"[:400].rstrip(". ") if ev else f"{NEEDS_YOU}{reason}"


def _lookup(row: dict) -> str:
    """Which board lookup a row gets: its Status, or "" for none."""
    status = (row.get("Status") or "").strip().lower()
    if ((row.get("Confidence") or "").strip().lower() == CONFIRMED or not row.get("Company", "").strip()
            or _boards_checked(row)):
        return ""
    url = (row.get("Careers URL") or "").strip()
    if status in (NO_PAGE, NO_SITE):
        return status if not url else ""
    if status in (BLOCKED, NEEDS_JAY.lower()):
        return NEEDS_JAY if status == NEEDS_JAY.lower() else BLOCKED
    if status == WATCHING and url:
        how, platform = (row.get("How read") or "").strip(), (row.get("Platform") or "").strip()
        if how in CLAUDE_READS or platform in API_PLATFORMS:
            return WATCHING
    return ""


def _from_board(row: dict, c: BoardCompany, confidence: str, today: str, jobs=None, site_from_board="") -> dict:
    url, platform, how, evidence = board_source(c, jobs)
    status = (row.get("Status") or "").strip().lower()
    old = (row.get("Careers URL") or "").strip()
    if status == BLOCKED:
        lead = f"Its own careers page ({old}) has a bot check, never bypassed, so it's read from {c.board} instead"
    elif status == NEEDS_JAY.lower():
        lead = f"Earlier guess was {old or 'none'}" + (", but the listing below has its website"
                                                     if confidence == "high" else "")
    elif status == WATCHING:
        why = "needs the Claude step" if (row.get("How read") or "") in CLAUDE_READS else "misses roles"
        lead = f"Its own careers page ({old}) {why}, so it's read from {c.board}"
    elif site_from_board:
        lead = f"No website found. Website taken from {SOLANA_BOARD}, where a company has exactly the same name"
    elif status == NO_SITE:
        lead = "No website found"
    else:
        lead = "No careers page on its site"
    note = " Matched on name alone, please check it's the right company." if confidence == CHECK else ""
    return {"Careers URL": url, "Platform": platform, "How read": how, "Confidence": confidence,
            "Evidence": f"{lead}. {evidence[0].upper()}{evidence[1:]}.{note}"[:400],
            "Status": WATCHING, "Last checked": today}


NEWLY_WATCHED = "newly watched this run"
WATCHED_IN_ALL = "watched in all"
PATCH_NOT_JAY = "with a careers page but marked Hugo or check, so not watched"
# Counts that aren't news on their own, so they never send a summary.
NOT_NEWS = ("left for next run", "job boards unreadable", WATCHED_IN_ALL, PATCH_NOT_JAY)
LISTED_TWICE = "listed twice"
TWICE_NOTE = "Listed twice on this tab. The finder uses the first row, so please delete this one"


def first_of_each(records: list[dict]) -> tuple[list[dict], list[dict]]:
    """Rows with a company, keeping the first when the same name is listed
    twice. Returns (rows, later copies). Without this, the finder's results
    for the copy go into the first row on every run."""
    seen: set[str] = set()
    rows, twice = [], []
    for r in records:
        key = exact_company_key(r.get("Company", ""))
        if not key:
            continue
        (twice if key in seen else rows).append(r)
        seen.add(key)
    return rows, twice


def mixed_up(rows: list[dict]) -> set[int]:
    """Sheet rows to look at again because of a name mix-up. Until 16 Dec 2026
    the Sheet matched names loosely, so the finder's results for "Nova
    Foundation" went into the "Nova Labs" row and the Foundation's own row
    was never written (its Status is still blank). The first row of each such
    pair is looked at again. Once the later row has its own results, the
    pair no longer matches, so this happens once."""
    first: dict[str, dict] = {}
    out: set[int] = set()
    for r in rows:
        key = normalise_company(r.get("Company", ""))
        if not key:
            continue
        if key not in first:
            first[key] = r
        elif (exact_company_key(r["Company"]) != exact_company_key(first[key]["Company"])
              and not (r.get("Status") or "").strip()):
            out.add(first[key]["_row"])
    return out


def check_job_boards(sheet, today: str, index_fn=None) -> tuple[dict, dict, dict]:
    """Look rows up on the job boards. Returns (counts, {group: [companies]},
    {company: reason} for rows that still need Jay)."""
    rows = [(r, _lookup(r)) for r in first_of_each(sheet.targets().records())[0]]
    rows = [(r, kind) for r, kind in rows if kind]
    groups: dict[str, list[str]] = {}
    needs: dict[str, str] = {}
    if not rows:
        return {}, groups, needs
    index, failed = (index_fn or board_index)()
    for row, kind in rows:
        company = row["Company"].strip()
        website = (row.get("Website") or "").strip()
        changes: dict = {}
        try:
            if kind == WATCHING:
                changes = _watched_row(row, company, website, index, today)
                group = MOVED_TO_BOARD if changes.get("Careers URL") else ""
            else:
                group = ""
                site_from_board = ""
                if kind == NO_SITE and not website:
                    site_from_board = solana_website(company, index)
                c, confidence = board_match(company, site_from_board or website, index)
                if c is not None:
                    if site_from_board:
                        confidence = CHECK          # the website itself came from a name match
                    changes = _from_board(row, c, confidence, today, site_from_board=site_from_board)
                    group = ON_A_BOARD if confidence == "high" else ON_A_BOARD_CHECK
                elif site_from_board:
                    # Not listing roles: look for the careers page on that website.
                    f = discover(company, site_from_board, website_how=SITE_BY_NAME,
                                 rejected=rejected_pages(row))
                    changes = f.as_row(today)
                    changes["Evidence"] = _with_note(changes["Evidence"], BOARDS_SEEN.capitalize())
                    group = SITE_FROM_BOARD
                if site_from_board:
                    changes["Website"] = site_from_board
        except Exception as e:  # noqa: BLE001  one bad listing never stops the run
            print(f"  board lookup error ({type(e).__name__})", file=sys.stderr)
            changes, group = {}, ""
        if changes.get("Careers URL") and is_rejected(changes["Careers URL"], rejected_pages(row)):
            changes, group = {}, ""          # rejected before, never suggested again
        if changes:
            if changes.get("Status") == NEEDS_JAY:
                changes["Evidence"] = label_needs_jay(changes.get("Evidence", ""))
                needs[company] = needs_jay_reason(changes["Evidence"])
            sheet.update_target(company, changes)
            if group:
                groups.setdefault(group, []).append(company)
            continue
        # No match. Rows that need Jay are labelled with the reason either way,
        # and listed for Jay only on the run that labels them, not every run.
        ev = row.get("Evidence") or ""
        if kind == NEEDS_JAY and label_needs_jay(ev) != ev:
            ev = label_needs_jay(ev)
            needs[company] = needs_jay_reason(ev)
        if not failed:
            # Only when every board was read, so a missed board is tried again next run.
            ev = _with_note(ev, (BOARDS_CHECKED if kind != WATCHING else BOARDS_SEEN).capitalize())
        if ev != (row.get("Evidence") or ""):
            sheet.update_target(company, {"Evidence": ev})
    counts = {g: len(n) for g, n in groups.items()}
    if failed:
        counts["job boards unreadable"] = failed
    return counts, groups, needs


def _watched_row(row: dict, company: str, website: str, index: list[BoardCompany], today: str) -> dict:
    """A watched company, matched by website only. Read from the board when
    its own page waits for the Claude step, or when its ads on the board
    link to a job board other than the one watched (it moved, or has two)."""
    c, _ = board_match(company, website, index, by_name=False)
    if c is None:
        return {}
    url = row["Careers URL"].strip()
    if (row.get("How read") or "").strip() in CLAUDE_READS:
        return _from_board(row, c, "high", today)
    jobs = board_jobs(c)
    found = ad_boards(jobs)
    if not found or set(found) == {detect_ats(url)}:
        return {}
    changes = _from_board(row, c, "high", today, jobs)
    return changes if changes["Careers URL"].rstrip("/") != url.rstrip("/") else {}


# ---------------------------------------------------------------------------
# One company
# ---------------------------------------------------------------------------

def discover(company: str, known_website: str = "", website_how: str = "Sheet",
             rejected: set[str] | frozenset = frozenset()) -> Finding:
    f = Finding()
    # 1. Website
    if known_website:
        f.website, f.website_how = known_website, website_how
    elif site := website_from_github(company):
        # Another organisation can share the name: the site must be about crypto.
        page = fetch(site)
        if page is not None and page.status < 400 and not page.blocked and not _crypto(page.text):
            f.evidence.append(f"GitHub organisation's site {domain(site)} isn't about crypto, ignored")
        else:
            f.website, f.website_how = site, "GitHub"
    if not f.website:
        site, solana = website_by_guessing(company)
        if site:
            f.website, f.website_how, f.website_solana = site, "guessed", solana
    # A guessed address could be another company with the same name, so it
    # only counts when the site mentions Solana (all targets are Solana firms).
    # A website matched on name alone (from jobs.solana.com) is "check".
    site_confidence = (CHECK if f.website_how == SITE_BY_NAME
                       else "high" if f.website_how in ("Sheet", "GitHub")
                       else "medium" if f.website_solana else "uncertain")
    if f.website:
        f.evidence.append(f"website {domain(f.website)} (from {f.website_how})")

    # 2. Careers page linked from the company's own website
    blocked_home = ""
    if f.website:
        home = fetch(f.website)
        if home is not None and not home.blocked and home.status < 400 and _few_links(home):
            home = render(f.website) or home
        if home is not None and home.blocked:
            blocked_home = home.blocked
        elif home is not None and home.status < 400:
            links = career_links(home)
            if not links:
                for path in ("/careers", "/jobs"):
                    page = fetch(urljoin(f.website, path))
                    if page is not None and page.status < 400 and not page.blocked \
                            and _same_site(page.url, f.website) and _CAREER_TEXT_RE.search(page.text):
                        links = [page.url]
                        break
            skipped = [link for link in links if is_rejected(link, rejected)]
            links = [link for link in links if not is_rejected(link, rejected)]
            for link in links[:3]:
                url, platform, board, page = inspect_careers_page(link)
                if is_rejected(url, rejected):
                    skipped.append(url)
                    continue
                if page is not None and page.blocked:
                    f.careers_url, f.status = url, BLOCKED
                    f.evidence.append(f"careers page has a {page.blocked}")
                    break
                if not url:
                    continue
                f.careers_url, f.platform = url, platform
                f.how_read = read_method(platform, page)
                f.evidence.append(f"careers link on {domain(f.website)}")
                if f.website_how == "guessed" and not f.website_solana:
                    f.evidence.append("website guessed from the name and doesn't mention Solana")
                f.confidence = site_confidence
                if platform == "Wellfound":
                    f.status = BLOCKED
                    f.evidence.append("Wellfound blocks bots")
                break
            if skipped:
                f.evidence.append(f"skipped {len(set(skipped))} page(s) rejected before")
    if f.careers_url and f.status != BLOCKED:
        f.status = WATCHING if f.confidence in WATCHED_CONFIDENCE else NEEDS_JAY
        return f

    # Fallback: boards on the big platforms named like the company
    best = None
    for platform, slug in probe_boards(company):
        if is_rejected(board_url(platform, slug), rejected):
            continue
        confidence, evidence = verify_board(company, f.website, platform, slug)
        rank = {"high": 0, "medium": 1, "uncertain": 2}[confidence]
        if best is None or rank < best[0]:
            best = (rank, platform, slug, confidence, evidence)
    if best:
        # A verified board is also the other route when the careers page is blocked.
        _, platform, slug, confidence, evidence = best
        if confidence == "high" and f.website_how == SITE_BY_NAME:
            confidence = CHECK          # it matched a website that was itself matched by name
        f.careers_url, f.platform, f.how_read = board_url(platform, slug), platform, "API"
        f.confidence = confidence
        f.evidence += evidence
        f.status = WATCHING if confidence in WATCHED_CONFIDENCE else NEEDS_JAY
        return f

    if f.status == BLOCKED:
        f.evidence.append("never bypassed. Try: check by hand, or look for its roles on jobs.solana.com")
        return f
    if blocked_home:
        f.status = BLOCKED
        f.evidence.append(f"website has a {blocked_home}, never bypassed. Try: check by hand")
        return f
    f.status = NO_PAGE if f.website else NO_SITE
    return f


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def _days_since(day: str, today: str) -> int:
    try:
        return (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(day[:10], "%Y-%m-%d")).days
    except ValueError:
        return 10 ** 6


def _jays_page(row: dict) -> bool:
    """A careers page Jay put in himself: he confirmed the row, or he pasted
    a Careers URL into a row the finder left without one (or whose Status
    he cleared). The finder never replaces it, only works out how to read it."""
    status = (row.get("Status") or "").strip().lower()
    url = (row.get("Careers URL") or "").strip()
    confirmed = (row.get("Confidence") or "").strip().lower() == CONFIRMED
    return bool(url) and (confirmed or status in ("", NO_PAGE, NO_SITE))


def due(row: dict, today: str) -> bool:
    """Whether this run should look at the row. Jay's edits are picked up
    on the next run, not a month later."""
    status = (row.get("Status") or "").strip().lower()
    if status == OFF:
        return False
    if (row.get("Confidence") or "").strip().lower() == CONFIRMED:
        # Due until it is being read. Jay clears Status to have it checked again.
        return bool(row.get("Careers URL", "").strip()) and (
            not row.get("Platform", "").strip() or status not in (WATCHING, BLOCKED))
    if not status or _jays_page(row):
        return True
    if status == NO_SITE and (row.get("Website") or "").strip():
        return True                     # Jay added the website
    if status == WATCHING:
        return False
    return _days_since(row.get("Last checked", ""), today) >= RECHECK_DAYS


def confirmed_row(row: dict) -> dict:
    """Jay confirmed the careers page himself: only work out how to read it."""
    url = row["Careers URL"].strip()
    _, platform, _, page = inspect_careers_page(url)
    platform = platform or "Custom"
    status = BLOCKED if page is not None and page.blocked else WATCHING
    return {"Platform": platform, "How read": read_method(platform, page), "Status": status}


def run(sheet, today: str | None = None, per_run: int = PER_RUN) -> tuple[dict, dict]:
    """Discover every row that is due. Returns (counts, {status: [companies]})
    for this run's changes."""
    today = today or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows, twice = first_of_each(sheet.targets().records())
    remembered = remember_rejections(sheet.targets(), rows, today)
    again = mixed_up(rows)
    todo = [r for r in rows if due(r, today) or r["_row"] in again][:per_run]
    counts: dict[str, int] = {}
    named: dict[str, list[str]] = {}
    needs: dict[str, str] = {}          # company -> why it needs Jay
    for row in todo:
        company = row["Company"].strip()
        try:
            if (row.get("Confidence") or "").strip().lower() == CONFIRMED:
                changes = {**confirmed_row(row), "Last checked": today}
            elif _jays_page(row):
                changes = {**confirmed_row(row), "Confidence": "confirmed by Jay",
                           "Evidence": "careers page added by Jay", "Last checked": today}
            else:
                changes = discover(company, row.get("Website", "").strip(),
                                   rejected=rejected_pages(row)).as_row(today)
                if JAY_CHECKED_NO_PAGE in (row.get("Evidence") or ""):
                    if changes.get("Status") == WATCHING:
                        # Jay checked there was none, so a page found later is his call.
                        changes["Status"] = NEEDS_JAY
                        changes["Evidence"] = ("Found at the monthly recheck, after you checked there was no "
                                               "careers page. " + changes.get("Evidence", ""))[:400]
                    elif changes.get("Status") in (NO_PAGE, NO_SITE):
                        changes["Evidence"] = (f"{JAY_CHECKED_NO_PAGE}. " + changes.get("Evidence", ""))[:400]
        except Exception as e:  # one bad site never stops the run
            changes = {"Status": NEEDS_JAY, "Evidence": f"discovery failed ({type(e).__name__})",
                       "Last checked": today}
        if changes.get("Status") == NEEDS_JAY:
            changes["Evidence"] = label_needs_jay(changes.get("Evidence", ""))
            needs[company] = needs_jay_reason(changes["Evidence"])
        sheet.update_target(company, changes)
        status = changes.get("Status", "")
        counts[status] = counts.get(status, 0) + 1
        named.setdefault(status, []).append(company)
    left = max(0, len([r for r in rows if due(r, today)]) - len(todo))
    # Then the job boards the feed reads, for rows the finder couldn't settle.
    board_counts, groups, board_needs = check_job_boards(sheet, today)
    settled = {c for names in groups.values() for c in names}
    for status in (NO_PAGE, NO_SITE, BLOCKED, NEEDS_JAY):
        for company in [c for c in named.get(status, []) if c in settled]:
            named[status].remove(company)
            counts[status] -= 1
    earlier = [c for c in board_needs if c not in needs]
    needs = {c: r for c, r in needs.items() if c not in settled}
    needs.update(board_needs)
    if earlier:
        counts["earlier needs Jay rows sorted by reason"] = len(earlier)
    named.update(groups)
    named.pop(NEEDS_JAY, None)          # listed by reason instead
    for company, reason in needs.items():
        named.setdefault(f"{NEEDS_JAY}: {reason}", []).append(company)
    counts.update(board_counts)
    counts.update(remembered)
    # A company listed twice: the copy is labelled for Jay once, by row number,
    # because writing by name would reach the first row.
    tab = sheet.targets()
    for row in twice:
        if TWICE_NOTE not in (row.get("Evidence") or ""):
            tab.update_cells(row["_row"], {"Evidence": TWICE_NOTE})
            named.setdefault(LISTED_TWICE, []).append(row["Company"].strip())
    counts[f"rows {LISTED_TWICE}"] = len(named.get(LISTED_TWICE, []))
    counts["rows looked at again after a name mix-up"] = len([r for r in todo if r["_row"] in again])
    counts = {s: n for s, n in counts.items() if n}
    # Jay, 22 Dec 2026: "2 watching" read like the watcher only watched 2.
    # It is the rows this run newly set to watching, so say so, with the total.
    if WATCHING in counts:
        counts = {NEWLY_WATCHED: counts.pop(WATCHING), **counts}
    counts["left for next run"] = left
    # The watcher only reads rows whose Patch is Jay (or not filled in yet).
    watching = [r for r in first_of_each(sheet.targets().records())[0]
                if (r.get("Status") or "").strip().lower() == WATCHING]
    counts[WATCHED_IN_ALL] = sum(1 for r in watching if patches.normal(r.get(patches.COLUMN, "")) in (patches.JAY, ""))
    others = len(watching) - counts[WATCHED_IN_ALL]
    if others:
        counts[PATCH_NOT_JAY] = others
    return counts, named


def summary(counts: dict, named: dict, sheet_id: str) -> str:
    """Telegram message for Jay (private chat, so names are fine here)."""
    def names(key):
        return ", ".join(html.escape(n) for n in sorted(named[key]))

    lines = ["🔎 <b>BD watcher: careers pages checked</b>"]
    lines.append(", ".join(f"{n} {s}" for s, n in counts.items() if n))
    for key, label in (
            (ON_A_BOARD, "Matched by their website on a job board the feed reads, and now watched there "
                         "(their own careers page was missing, blocked or uncertain)"),
            (ON_A_BOARD_CHECK, "Found on a job board by name alone. Watched now, with \"check\" in Confidence. "
                               "Names can clash, so please check each is the right company, then set "
                               "Confidence to \"confirmed by Jay\" (or Status to \"off\")"),
            (SITE_FROM_BOARD, "Website taken from jobs.solana.com, where a company has exactly the same name. "
                              "Please check it's the right company"),
            (MOVED_TO_BOARD, "Watched companies now read from a job board, because their own page waits for "
                             "the Claude step or their ads are on another job board"),
            (LISTED_TWICE, "Listed twice on the Targets tab. The finder uses the first row. Please delete the "
                           "other one, which says \"Listed twice\" in Evidence")):
        if named.get(key):
            lines += ["", f"<b>{label}:</b>", names(key)]
    reasons = sorted(k for k in named if k.startswith(f"{NEEDS_JAY}: ") and named[k])
    if reasons:
        lines += ["", "<b>Need you.</b> The Careers URL in each row is my best guess. If it's right, set "
                      "Confidence to \"confirmed by Jay\". If not, paste the right page there first. Sort the "
                      "Evidence column to see them grouped like this:"]
        for key in reasons:
            reason = key[len(NEEDS_JAY) + 2:]
            lines.append(f"<i>{html.escape(reason[0].upper() + reason[1:])}:</i> {names(key)}")
    for status, label in ((BLOCKED, "Blocked by a bot check (never bypassed, check by hand)"),
                          (NO_PAGE, "No careers page found, on its site or the job boards the feed reads "
                                    "(paste one into Careers URL if you find it)"),
                          (NO_SITE, "Website not found (add it in the Website column, or paste the "
                                    "careers page into Careers URL)")):
        if named.get(status):
            lines += ["", f"<b>{label}:</b>", names(status)]
    if sheet_id:
        lines += ["", f"Sheet: https://docs.google.com/spreadsheets/d/{sheet_id}"]
    return "\n".join(lines)


def main() -> int:
    from sheet import open_sheet
    sheet = open_sheet()
    if sheet is None:
        print("GOOGLE_SERVICE_ACCOUNT_JSON or SHEET_ID not set, discovery skipped")
        return 0
    counts, named = run(sheet)
    print("Discovery: " + (", ".join(f"{n} {s}" for s, n in counts.items()) or "nothing due"))
    if os.environ.get("BD_WATCHER_DRY_RUN") == "1":
        # Jay sees what the summary would have said in the Sheet, not Telegram.
        sheet.write_test_run([summary(counts, named, os.environ.get("SHEET_ID", ""))], fresh=True)
        print("Dry run: summary written to the Sheet's Test run tab, nothing sent")
        return 0
    # Boards that couldn't be read are worth knowing about, but not worth a
    # message on their own: those rows are simply tried again next run.
    if any(n for s, n in counts.items() if s not in NOT_NEWS):
        from send_telegram import send_chunked
        token, chat = os.environ.get("TELEGRAM_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
        try:
            sent = send_chunked(token, chat, summary(counts, named, os.environ.get("SHEET_ID", ""))) \
                if token and chat else 0
            print(f"Summary sent to Telegram in {sent} message(s)")
        except Exception as e:  # noqa: BLE001
            print(f"Telegram send failed ({type(e).__name__})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
