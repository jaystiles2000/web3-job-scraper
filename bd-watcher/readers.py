"""Read the open roles on one company's careers page, cheapest way first.

Discovery has already saved each company's careers URL, its platform and
"How read" in the Sheet. This module turns one Targets row into a list of
jobs:

  1. API: the platform's public job feed (Ashby, Greenhouse, Lever,
     Workable, Recruitee, Breezy, Personio, Pinpoint, SmartRecruiters).
  2. Getro data, RSS and JSON in page: free, read from the page itself.
     "Getro board": a job board's page for a company with no careers page
     of its own (jobs.solana.com and the VC boards), read through the
     board's own search, filtered to that company.
  3. "page + Claude" and "Playwright + Claude": pages that list jobs only
     as text. Until Jay approves the Claude step, these are only counted
     (text size and whether it changed) so the monthly cost can be worked
     out. No alerts come from them yet.

Bot checks and CAPTCHAs are never bypassed (Jay's rule 5): the row comes
back as blocked.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import web3_job_scraper as w  # noqa: E402
import discovery as d  # noqa: E402

READ = "read"
FAILED = "failed"
BLOCKED = "blocked"
GONE = "gone"
NEEDS_CLAUDE = "needs Claude"
# The page isn't a list of jobs (Jay, 22 Dec 2026): its feed is the blog's.
# The watcher drops the page and the finder looks for another.
NOT_JOBS = "not a job page"

# Links to posts, not jobs: a careers page's feed that is really the blog's.
_POST_LINK_RE = re.compile(r"/(?:blog|news|press|research|insights|articles?|posts?|updates|events|"
                           r"announcements?|newsroom|media|stories|podcasts?)(?:/|$)", re.IGNORECASE)
# Sites that list many companies' roles. Their feeds hold every company's
# roles, so they never count as one company's list of jobs (Jay, 22 Dec 2026).
JOB_SITE_RE = re.compile(r"cryptojobslist|web3\.career|cryptocurrencyjobs|remote3|jobstash|cryptojobs\.|"
                         r"crypto\.jobs|wellfound|linkedin|indeed|getro|" +
                         "|".join(re.escape(urlparse(u).netloc) for _, _, u in w.GETRO_BOARDS), re.IGNORECASE)


def on_job_site(url: str) -> bool:
    return bool(JOB_SITE_RE.search(urlparse(url or "").netloc))


# Links that point to a job ad.
_JOB_LINK_RE = re.compile(r"/(?:careers?|jobs?|positions?|openings?|vacanc(?:y|ies)|roles?|join(?:-us)?|"
                          r"opportunities|apply|hiring|work-with-us|o)(?:/|$|\?)|[?&](?:gh_jid|job|jobid)=",
                          re.IGNORECASE)


@dataclass
class Result:
    status: str
    jobs: list[dict] = field(default_factory=list)
    note: str = ""
    chars: int = 0            # pages waiting for Claude: size of the job-list text
    fingerprint: str = ""     # and a short hash of it, to spot changes


def _job(title, url, posted="", location="", external_id="", employer="") -> dict | None:
    """One role. employer is the company the page says the role belongs to,
    when it says (a job board or the job's own data). The watcher compares
    it with the row's company (Jay, 22 Dec 2026)."""
    title = w.clean(str(title or ""))
    url = str(url or "").strip()
    if not title or not url:
        return None
    job = {"title": title, "url": url, "posted_at": w._to_iso_date(posted) if posted else "",
           "location": w.clean(str(location or "")), "external_id": str(external_id or "")}
    if employer and str(employer).strip():
        job["employer"] = w.clean(str(employer))
    return job


def is_post_link(url: str) -> bool:
    """A blog, news or press post rather than a job ad."""
    return bool(_POST_LINK_RE.search(urlparse(url or "").path))


def _not_a_job(job: dict) -> bool:
    title = job["title"].lower().strip()
    return (len(title) < 5 or title in w.JUNK_TITLES or title in w.JUNK_JOB_TITLES
            or is_post_link(job["url"]))


def _get(url: str, render: bool = False) -> tuple[d.Page | None, Result | None]:
    """Fetch a page. Returns (page, None) or (None, a failed/blocked/gone Result)."""
    page = d.render(url) if render else d.fetch(url)
    if page is None:
        return None, Result(FAILED, note="no answer")
    if page.blocked:
        return None, Result(BLOCKED, note=page.blocked)
    if page.status in (404, 410):
        return None, Result(GONE, note=f"page gone ({page.status})")
    if page.status >= 400:
        return None, Result(FAILED, note=f"error {page.status}")
    return page, None


def _get_json(url: str):
    page, bad = _get(url)
    if bad:
        return None, bad
    try:
        return json.loads(page.text), None
    except ValueError:
        return None, Result(FAILED, note="not a job feed")


def _clean_list(jobs) -> list[dict]:
    """Drop empty entries and anything that isn't a job: blog and news posts,
    and menu links like "See all jobs"."""
    return [j for j in jobs if j and not _not_a_job(j)]


# ---------------------------------------------------------------------------
# 1. Public job feeds
# ---------------------------------------------------------------------------

def _greenhouse(board: str):
    data, bad = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
    if bad:
        return bad
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return Result(FAILED, note="not a job feed")
    jobs = []
    for j in data["jobs"]:
        job = _job(j.get("title"), j.get("absolute_url"), j.get("first_published") or j.get("updated_at"),
                   (j.get("location") or {}).get("name", ""), j.get("id"))
        if job and j.get("id"):
            # Companies often host the ad on their own site. This copy lets
            # the Solana/Rust check read the full ad (as the daily feed does).
            job["apply_url"] = f"https://job-boards.greenhouse.io/{board}/jobs/{j['id']}"
        jobs.append(job)
    return Result(READ, _clean_list(jobs))


def _lever(board: str):
    eu = board.startswith("eu:")
    board = board.removeprefix("eu:")
    data, bad = _get_json(f"https://api.{'eu.' if eu else ''}lever.co/v0/postings/{board}?mode=json")
    if bad and bad.status == GONE and not eu:      # European Lever boards live elsewhere
        data, bad = _get_json(f"https://api.eu.lever.co/v0/postings/{board}?mode=json")
    if bad:
        return bad
    if not isinstance(data, list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("text"), j.get("hostedUrl"), j.get("createdAt"),
             (j.get("categories") or {}).get("location", ""), j.get("id")) for j in data))


def _ashby(board: str):
    data, bad = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{board}")
    if bad:
        return bad
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("title"), j.get("jobUrl"), j.get("publishedAt"), j.get("location") or j.get("locationName"),
             j.get("id")) for j in data["jobs"] if j.get("isListed", True)))


def _workable(board: str):
    data, bad = _get_json(f"https://apply.workable.com/api/v1/widget/accounts/{board}")
    if bad:
        return bad
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("title"), j.get("url") or (f"https://apply.workable.com/{board}/j/{j['shortcode']}"
                                              if j.get("shortcode") else ""),
             j.get("published_on") or j.get("created_at"),
             ", ".join(x for x in (j.get("city"), j.get("country")) if x), j.get("shortcode"))
        for j in data["jobs"]))


def _recruitee(board: str):
    data, bad = _get_json(f"https://{board}.recruitee.com/api/offers/")
    if bad:
        return bad
    if not isinstance(data, dict) or not isinstance(data.get("offers"), list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("title"), j.get("careers_url"), j.get("published_at") or j.get("created_at"),
             j.get("location"), j.get("id")) for j in data["offers"]))


def _breezy(board: str):
    data, bad = _get_json(f"https://{board}.breezy.hr/json")
    if bad:
        return bad
    if not isinstance(data, list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("name"), j.get("url"), j.get("published_date"),
             (j.get("location") or {}).get("name", "") if isinstance(j.get("location"), dict) else "",
             j.get("id")) for j in data))


def _pinpoint(board: str):
    data, bad = _get_json(f"https://{board}.pinpointhq.com/postings.json")
    if bad:
        return bad
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("title"), j.get("url"), "",
             (j.get("location") or {}).get("name", "") if isinstance(j.get("location"), dict) else "",
             j.get("id")) for j in data["data"]))


def _smartrecruiters(board: str):
    data, bad = _get_json(f"https://api.smartrecruiters.com/v1/companies/{board}/postings")
    if bad:
        return bad
    if not isinstance(data, dict) or not isinstance(data.get("content"), list):
        return Result(FAILED, note="not a job feed")
    return Result(READ, _clean_list(
        _job(j.get("name"), f"https://jobs.smartrecruiters.com/{board}/{j.get('id')}", j.get("releasedDate"),
             (j.get("location") or {}).get("city", ""), j.get("id")) for j in data["content"]))


def _personio(board: str):
    page, bad = _get(f"https://{board}.jobs.personio.de/xml")
    if bad:
        return bad
    try:
        root = ET.fromstring(page.text.encode())
    except ET.ParseError:
        return Result(FAILED, note="not a job feed")
    jobs = []
    for pos in root.iter("position"):
        pid = (pos.findtext("id") or "").strip()
        jobs.append(_job(pos.findtext("name"), f"https://{board}.jobs.personio.de/job/{pid}" if pid else "",
                         pos.findtext("createdAt") or "", pos.findtext("office") or "", pid))
    return Result(READ, _clean_list(jobs))


FEEDS = {
    "Greenhouse": _greenhouse, "Lever": _lever, "Ashby": _ashby, "Workable": _workable,
    "Recruitee": _recruitee, "Breezy": _breezy, "Pinpoint": _pinpoint,
    "SmartRecruiters": _smartrecruiters, "Personio": _personio,
}


# ---------------------------------------------------------------------------
# 2. Free readers that use the page itself
# ---------------------------------------------------------------------------

def _rss_jobs(feed_text: str) -> list[dict]:
    import feedparser
    feed = feedparser.parse(feed_text)
    jobs = []
    for e in feed.entries:
        when = e.get("published_parsed") or e.get("updated_parsed")
        jobs.append(_job(e.get("title"), e.get("link"), time.strftime("%Y-%m-%d", when) if when else "", "",
                         e.get("id") or e.get("link")))
    return [j for j in jobs if j]


def _looks_like_jobs(jobs: list[dict]) -> bool:
    """A feed whose entries link to job ads. A blog's feed (Jay, 22 Dec
    2026: one careers page linked its blog's feed) links to posts."""
    if not jobs:
        return True                  # an empty feed: no roles open right now
    jobby = sum(1 for j in jobs if (_JOB_LINK_RE.search(j["url"]) or w._ats_match(j["url"]))
                and not is_post_link(j["url"]))
    return jobby * 2 >= len(jobs)


def _rss(url: str, platform: str, board: str):
    if platform == "Teamtailor" and board:
        feed_url = f"https://{board}.teamtailor.com/jobs.rss"
    elif on_job_site(url):
        # Its feed lists every company's roles, with no way to tell whose.
        return Result(NOT_JOBS, note="the careers page is on a job board, whose feed lists every company's roles")
    else:
        page, bad = _get(url)
        if bad:
            return bad
        link = BeautifulSoup(page.text, "lxml").find("link", attrs={"type": re.compile("rss|atom")})
        if not link or not link.get("href"):
            return Result(FAILED, note="feed link missing")
        feed_url = urljoin(page.url, link["href"])
    page, bad = _get(feed_url)
    if bad:
        return bad
    jobs = _rss_jobs(page.text)
    if platform != "Teamtailor" and not _looks_like_jobs(jobs):
        return Result(NOT_JOBS, note="the careers page's feed is a blog, not a list of jobs")
    return Result(READ, _clean_list(jobs))


def _in_order(obj):
    """Every dict inside a JSON value, in the order it appears on the page."""
    queue = deque([obj])
    while queue:
        cur = queue.popleft()
        if isinstance(cur, dict):
            yield cur
            queue.extend(cur.values())
        elif isinstance(cur, list):
            queue.extend(cur)


def _jsonld(url: str):
    page, bad = _get(url)
    if bad:
        return bad
    jobs = []
    for tag in BeautifulSoup(page.text, "lxml").find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (ValueError, TypeError):
            continue
        for node in _in_order(data):
            kind = node.get("@type")
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                org = node.get("hiringOrganization")
                employer = org.get("name", "") if isinstance(org, dict) else org if isinstance(org, str) else ""
                jobs.append(_job(node.get("title"), node.get("url") or page.url, node.get("datePosted"),
                                 "", node.get("identifier") if isinstance(node.get("identifier"), str) else "",
                                 employer=employer))
    return Result(READ, _clean_list(jobs))


@contextlib.contextmanager
def quiet():
    """Swallow anything the scraper's own readers print. They log web
    addresses on errors, and a careers page address names the company. The
    Actions log is public, so the watcher logs counts only."""
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def _getro(url: str):
    """A Getro job board used as a careers page. Each role keeps the company
    the board files it under, so a whole job board (every company's roles)
    is spotted by the watcher instead of sent under one company's name."""
    with quiet():
        jobs = w._getro("", "a careers page", url)
    return Result(READ, _clean_list(_job(j.get("title"), j.get("url"), j.get("posted_at"), j.get("location"),
                                         employer=j.get("company", ""))
                                    for j in jobs))


def _getro_board(url: str):
    """A job board's page showing one company's roles, such as
    jobs.solana.com/jobs?organization.id=123, for a company with no careers
    page of its own. Read through the board's own search, filtered to the
    company, so other companies' roles never get in. Each role links to the
    original ad where the board has one."""
    org = (parse_qs(urlparse(url).query).get("organization.id") or [""])[0]
    if not org.isdigit():
        return Result(FAILED, note="no company id in the job board link")
    page, bad = _get(url)
    if bad:
        return bad
    data = w._next_data(page.text)
    cid = w._getro_collection_id(data) if data else None
    if not cid:
        return Result(FAILED, note="not a job board page")
    origin = "{0.scheme}://{0.netloc}".format(urlparse(url))
    records = d.board_jobs(d.BoardCompany(d.domain(origin), origin, cid, int(org), "", "", 0))
    pairs = [(job, item) for job, item in ((w._getro_record_to_job(item, "a job board", origin + "/jobs"), item)
                                           for item in records) if job]
    # A board entry can hold several companies' roles (one called "Solana"
    # does). Each role then takes the employer in its apply link.
    w.fix_getro_employers([job for job, _ in pairs], urlparse(origin).netloc)
    jobs = []
    for job, item in pairs:
        original = job.get("apply_url") or job["url"]
        # The listing is the row's company by how the finder matched it, so a
        # role names another employer only when its apply link says so.
        one = _job(job["title"], original, job.get("posted_at"), job.get("location"), external_id=item.get("id"),
                   employer=job.get("company", "") if job.get("_board_company") is not None else "")
        if one and original != job["url"] and not w._ats_match(original):
            # The company's own page often can't be read, but the board
            # usually keeps a copy of the ad. The Solana/Rust check reads
            # that copy first, as the daily feed does. Ads on Ashby,
            # Greenhouse or Lever are read there directly.
            one["board_copy"] = job["url"]
        jobs.append(one)
    return Result(READ, _clean_list(jobs))


# ---------------------------------------------------------------------------
# 3. Pages that need Claude (counted only until Jay approves)
# ---------------------------------------------------------------------------

def page_text(page_html: str) -> str:
    """The words a visitor sees, without menus, scripts and footers."""
    soup = BeautifulSoup(page_html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "header", "footer", "form"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def _needs_claude(url: str, use_browser: bool):
    page, bad = _get(url, render=use_browser)
    if bad:
        return bad
    text = page_text(page.text)
    return Result(NEEDS_CLAUDE, chars=len(text),
                  fingerprint=hashlib.sha256(text.encode()).hexdigest()[:16])


# ---------------------------------------------------------------------------

def read_row(row: dict) -> Result:
    """Read one Targets row. Never raises."""
    url = (row.get("Careers URL") or "").strip()
    how = (row.get("How read") or "").strip()
    platform = (row.get("Platform") or "").strip()
    if not url:
        return Result(FAILED, note="no careers URL")
    found, board = d.detect_ats(url)
    platform = platform or found
    if platform == "Lever" and "jobs.eu.lever.co" in url:
        board = f"eu:{board}"
    try:
        if how == "API" and platform in FEEDS and board:
            return FEEDS[platform](board)
        if how == "Getro data":
            return _getro(url)
        if how == "Getro board":
            return _getro_board(url)
        if how == "RSS":
            return _rss(url, platform, board)
        if how == "JSON in page":
            return _jsonld(url)
        if how in ("page + Claude", "Playwright + Claude"):
            return _needs_claude(url, use_browser=how.startswith("Playwright"))
        return Result(FAILED, note=f"unknown way to read ({how or 'blank'})")
    except Exception as e:  # noqa: BLE001  one bad page never stops the run
        return Result(FAILED, note=f"reader error ({type(e).__name__})")
