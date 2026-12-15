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
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import web3_job_scraper as w  # noqa: E402
from company_names import normalise_company  # noqa: E402

TIMEOUT = 20
HOST_DELAY = 0.4
RECHECK_DAYS = 30
PER_RUN = int(os.environ.get("DISCOVERY_PER_RUN", "50"))
AD_SAMPLE = 5
GITHUB_SEARCH_DELAY = 2.1        # GitHub allows 30 searches a minute

WATCHING = "watching"
NEEDS_JAY = "needs Jay"
NO_PAGE = "no careers page"
NO_SITE = "website not found"
BLOCKED = "blocked"
OFF = "off"
CONFIRMED = "confirmed by jay"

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
    words = _name_tokens(company)
    out = []
    for s in ("".join(words), "-".join(words), words[0] if words else ""):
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
# One company
# ---------------------------------------------------------------------------

def discover(company: str, known_website: str = "") -> Finding:
    f = Finding()
    # 1. Website
    if known_website:
        f.website, f.website_how = known_website, "Sheet"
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
    site_confidence = ("high" if f.website_how in ("Sheet", "GitHub")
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
            for link in links[:3]:
                url, platform, board, page = inspect_careers_page(link)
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
    if f.careers_url and f.status != BLOCKED:
        f.status = WATCHING if f.confidence in ("high", "medium") else NEEDS_JAY
        return f

    # Fallback: boards on the big platforms named like the company
    best = None
    for platform, slug in probe_boards(company):
        confidence, evidence = verify_board(company, f.website, platform, slug)
        rank = {"high": 0, "medium": 1, "uncertain": 2}[confidence]
        if best is None or rank < best[0]:
            best = (rank, platform, slug, confidence, evidence)
    if best:
        # A verified board is also the other route when the careers page is blocked.
        _, platform, slug, confidence, evidence = best
        f.careers_url, f.platform, f.how_read = board_url(platform, slug), platform, "API"
        f.confidence = confidence
        f.evidence += evidence
        f.status = WATCHING if confidence in ("high", "medium") else NEEDS_JAY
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
    rows = [r for r in sheet.targets().records() if r.get("Company", "").strip()]
    todo = [r for r in rows if due(r, today)][:per_run]
    counts: dict[str, int] = {}
    named: dict[str, list[str]] = {}
    for row in todo:
        company = row["Company"].strip()
        try:
            if (row.get("Confidence") or "").strip().lower() == CONFIRMED:
                changes = {**confirmed_row(row), "Last checked": today}
            elif _jays_page(row):
                changes = {**confirmed_row(row), "Confidence": "confirmed by Jay",
                           "Evidence": "careers page added by Jay", "Last checked": today}
            else:
                changes = discover(company, row.get("Website", "").strip()).as_row(today)
        except Exception as e:  # one bad site never stops the run
            changes = {"Status": NEEDS_JAY, "Evidence": f"discovery failed ({type(e).__name__})",
                       "Last checked": today}
        sheet.update_target(company, changes)
        status = changes.get("Status", "")
        counts[status] = counts.get(status, 0) + 1
        named.setdefault(status, []).append(company)
    counts["left for next run"] = max(0, len([r for r in rows if due(r, today)]) - len(todo))
    return counts, named


def summary(counts: dict, named: dict, sheet_id: str) -> str:
    """Telegram message for Jay (private chat, so names are fine here)."""
    lines = ["🔎 <b>BD watcher: careers pages checked</b>"]
    lines.append(", ".join(f"{n} {s}" for s, n in counts.items() if n))
    for status, label in ((NEEDS_JAY, "Need you (uncertain, please check in the Sheet)"),
                          (BLOCKED, "Blocked by a bot check (never bypassed, check by hand)"),
                          (NO_PAGE, "No careers page found (paste one into Careers URL if you find it)"),
                          (NO_SITE, "Website not found (add it in the Website column, or paste the "
                                    "careers page into Careers URL)")):
        if named.get(status):
            lines += ["", f"<b>{label}:</b>", ", ".join(html.escape(n) for n in sorted(named[status]))]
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
    if any(n for s, n in counts.items() if s != "left for next run"):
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
