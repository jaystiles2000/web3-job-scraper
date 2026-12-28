#!/usr/bin/env python3
"""Check every company job board mapping in web3_job_scraper.py.

For each Greenhouse / Lever / Ashby board we read the job list, then the
full text of up to 5 ads. A board is FLAGGED when none of those ads
mention anything crypto (blockchain, web3, crypto, DeFi, Solana and so
on). That usually means the board slug belongs to a different company
with the same name, like Render the cloud host.

Nothing is removed automatically. The report lists each flagged board
with two sample job titles, and the board's own company name and website
where the board page shows them, so it is easy to see whose board it is.

Boards with no jobs are checked again (Jay, 28 Dec 2026): is the board
there at all, or has the company moved? For each missing one it suggests
the board the company's apply links point to on the Getro job boards the
feed reads, then tries a few spellings of the name. Only public names from
the lists in web3_job_scraper.py are printed.

Usage:  python tools/audit_boards.py > board_audit.txt
"""

import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import company_names as cn  # noqa: E402
import web3_job_scraper as w  # noqa: E402

SAMPLE_ADS = 5


BOARD_PAGE = {"greenhouse": "https://job-boards.greenhouse.io/{slug}",
              "lever": "https://jobs.lever.co/{slug}",
              "ashby": "https://jobs.ashbyhq.com/{slug}"}


def board_owner(kind: str, slug: str) -> str:
    """Best effort: the company name and website the board itself shows."""
    name, site = owner_parts(kind, slug)
    parts = [f"name '{name[:60]}'" if name else "", f"website {urlparse(site).netloc or site}" if site else ""]
    return ", ".join(p for p in parts if p) or "board shows no name or website"


def owner_parts(kind: str, slug: str) -> tuple[str, str]:
    name = site = ""
    if kind == "greenhouse":
        r = w.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
        try:
            name = (r.json() or {}).get("name", "") if r is not None else ""
        except ValueError:
            pass
    r = w.get(BOARD_PAGE[kind].format(slug=slug))
    page = r.text if r is not None else ""
    if kind == "ashby":
        m = re.search(r'"publicWebsite"\s*:\s*("(?:[^"\\]|\\.)*")', page)
        if m:
            site = json.loads(m.group(1))
        m = re.search(r'"organization"\s*:\s*\{[^{}]*?"name"\s*:\s*("(?:[^"\\]|\\.)*")', page)
        if m and not name:
            name = json.loads(m.group(1))
    if not site:
        # A logo or "home" link in the board header usually points at the company site.
        for m in re.finditer(r'<a[^>]+href="(https?://[^"]+)"[^>]*>', page):
            tag, host = m.group(0).lower(), urlparse(m.group(1)).netloc.lower()
            if ("logo" in tag or "home" in tag) and not re.search(
                    r"greenhouse|lever\.co|ashbyhq|linkedin|twitter|x\.com|facebook|instagram|youtube|glassdoor", host):
                site = m.group(1)
                break
    if not name:
        m = re.search(r"<title[^>]*>(.*?)</title>", page, re.S | re.I)
        name = w.clean(m.group(1)) if m else ""
    return name, site


# ---------------------------------------------------------------------------
# Boards with no jobs: still there, or moved? (Jay, 28 Dec 2026)
# ---------------------------------------------------------------------------

STATUS_URL = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
    "lever": "https://api.lever.co/v0/postings/{slug}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{slug}",
}
KINDS = ("ashby", "greenhouse", "lever")
FOUND, MISSING, UNKNOWN = "found", "missing", "unknown"
# Words dropped when guessing a board name ("Ondo Finance" -> "ondo").
VARIANT_DROP = {"labs", "lab", "foundation", "network", "protocol", "finance", "capital", "ventures",
                "fund", "vc", "markets", "technology", "technologies", "systems", "association",
                "dao", "xyz", "inc", "hq", "io", "the"}
MAX_VARIANTS = 7

_status_cache: dict[tuple[str, str], tuple[str, int]] = {}


def board_status(kind: str, slug: str) -> tuple[str, int]:
    """(found, open jobs), (missing, 0) when the job board says there is no
    such board, or (unknown, 0) when it couldn't be asked."""
    key = (kind, slug.lower())
    if key in _status_cache:
        return _status_cache[key]
    try:
        r = requests.get(STATUS_URL[kind].format(slug=slug), headers=w.HEADERS, timeout=15)
    except requests.RequestException:
        return UNKNOWN, 0
    finally:
        time.sleep(0.2)
    if r.status_code == 404:
        out = (MISSING, 0)
    elif r.status_code != 200:
        out = (UNKNOWN, 0)
    else:
        try:
            data = r.json()
        except ValueError:
            data = None
        if kind == "lever":
            jobs = data if isinstance(data, list) else None
        elif isinstance(data, dict):
            jobs = [j for j in data.get("jobs") or [] if not isinstance(j, dict) or j.get("isListed", True)]
        else:
            jobs = None
        out = (FOUND, len(jobs)) if jobs is not None else (UNKNOWN, 0)
    _status_cache[key] = out
    return out


def apply_link_boards(getro_boards=None) -> tuple[dict, dict]:
    """For each company on the Getro job boards the feed reads: which
    Ashby, Greenhouse or Lever boards its apply links point to, and which
    other sites they point to. Keys are normalised company names."""
    boards: dict[str, Counter] = defaultdict(Counter)
    hosts: dict[str, Counter] = defaultdict(Counter)
    for slug, display, url in (getro_boards if getro_boards is not None else w.GETRO_BOARDS):
        try:
            jobs = w._getro(slug, display, url)
        except Exception as e:  # noqa: BLE001  one board never stops the audit
            print(f"  [WARN] {display}: {type(e).__name__}", file=sys.stderr)
            continue
        for job in jobs:
            link = job.get("apply_url", "")
            keys = {cn.normalise_company(n) for n in (job.get("company", ""), job.get("org_name", ""))} - {""}
            m = w._ats_match(link)
            for key in keys:
                if m:
                    boards[key][(m[0], m[1].replace("%20", "-").lower())] += 1
                elif link.startswith("http"):
                    hosts[key][urlparse(link).netloc.lower().removeprefix("www.")] += 1
    return boards, hosts


def name_variants(company: str, old_slug: str) -> list[str]:
    words = re.sub(r"[^a-z0-9]+", " ", company.lower()).split()
    core = [x for x in words if x not in VARIANT_DROP] or words
    joined, short = "".join(words), "".join(core)
    out = [joined, "-".join(words), short, "-".join(core), core[0], f"{short}labs", f"{short}-labs",
           f"{short}xyz", f"{short}hq", old_slug.replace("-", "").replace("%20", "")]
    seen, keep = {old_slug.lower()}, []
    for v in out:
        if v and v not in seen:
            seen.add(v)
            keep.append(v)
    return keep[:MAX_VARIANTS]


def names_match(company: str, board_name: str, site: str) -> bool:
    want = cn.normalise_company(company)
    got = cn.normalise_company(board_name)
    host = re.sub(r"[^a-z0-9]", "", urlparse(site).netloc.lower().removeprefix("www.").split(".")[0]) if site else ""
    if not want:
        return False
    return bool(got and (want in got or got in want)) or bool(host and (want in host or host in want))


def ads_mention_crypto(kind: str, company: str, slug: str, sample: int = 3) -> bool:
    """A guessed board must be a crypto company's: another company can have
    the same name (a teen banking app called Step, a hotel data firm called
    Lighthouse)."""
    try:
        jobs = {"greenhouse": w.scrape_company_greenhouse, "lever": w.scrape_company_lever,
                "ashby": w.scrape_company_ashby}[kind](company, slug)
    except Exception:  # noqa: BLE001
        return False
    for job in jobs[:sample]:
        if w.JAY_CRYPTO_CONTEXT_RE.search(job["title"]):
            return True
        text, _ = w._read_ats(job.get("apply_url") or job["url"])
        if text and w.JAY_CRYPTO_CONTEXT_RE.search(text):
            return True
    return False


def diagnose(kind: str, company: str, slug: str, boards: dict, hosts: dict) -> dict:
    """What happened to a board with no jobs, and where the company went."""
    state, count = board_status(kind, slug)
    out = {"kind": kind, "company": company, "slug": slug, "state": state, "count": count}
    if state == FOUND:
        return out          # there, with no openings (or the feed's reader can't see them)
    key = cn.normalise_company(company)
    for (k, b), n in (boards.get(key) or Counter()).most_common():
        st, c = board_status(k, b)
        if st == FOUND and c:
            out["suggest"] = (k, b, c, f"the apply links on the Getro job boards ({n})")
            return out
    for v in name_variants(company, slug):
        for k in KINDS:
            st, c = board_status(k, v)
            if st != FOUND or not c:
                continue
            name, site = owner_parts(k, v)
            if names_match(company, name, site) and ads_mention_crypto(k, company, v):
                out["suggest"] = (k, v, c, f"a guess at the name, and the board says '{name[:40] or site}'")
                return out
            why = [] if names_match(company, name, site) else ["another name"]
            if not ads_mention_crypto(k, company, v):
                why.append("its ads don't mention crypto")
            out.setdefault("maybe", (k, v, c, f"'{name[:40] or urlparse(site).netloc}'"
                                     + (f" ({', '.join(why)})" if why else "")))
    if hosts.get(key):
        out["elsewhere"] = ", ".join(h for h, _ in hosts[key].most_common(2))
    return out


def dead_line(r: dict) -> str:
    head = f"  {r['company']} ({r['kind']} '{r['slug']}')"
    if r["state"] == FOUND:
        if r["count"]:
            return f"{head}: the board has {r['count']} jobs but the feed's reader got none"
        return f"{head}: the board is there, no openings right now. Keep."
    what = "no such board" if r["state"] == MISSING else "the job board didn't answer"
    if "suggest" in r:
        k, b, c, why = r["suggest"]
        return f"{head}: {what}. Use {k} '{b}' ({c} jobs), found from {why}."
    if "maybe" in r:
        k, b, c, name = r["maybe"]
        return f"{head}: {what}. Maybe {k} '{b}' ({c} jobs), but the board says {name}. Check by hand."
    if "elsewhere" in r:
        return f"{head}: {what}. Its apply links go to {r['elsewhere']}, not a board the feed reads."
    return f"{head}: {what}. No board found anywhere."


def audit_board(kind: str, company: str, slug: str) -> dict:
    reader = {"greenhouse": w.scrape_company_greenhouse,
              "lever": w.scrape_company_lever,
              "ashby": w.scrape_company_ashby}[kind]
    jobs = reader(company, slug)
    result = {"kind": kind, "company": company, "slug": slug, "jobs": len(jobs),
              "samples": [j["title"] for j in jobs[:2]], "crypto_ads": 0, "read": 0}
    for job in jobs[:SAMPLE_ADS]:
        # Same readers as Jay's feed (Hugo's older reader can't read Ashby).
        text, _ = w._read_ats(job.get("apply_url") or job["url"])
        if not text:
            continue
        result["read"] += 1
        if w.JAY_CRYPTO_CONTEXT_RE.search(text) or w.JAY_CRYPTO_CONTEXT_RE.search(job["title"]):
            result["crypto_ads"] += 1
    return result


def main() -> int:
    boards = ([("greenhouse", c, s) for c, s in w.CRYPTO_COMPANIES_GREENHOUSE]
              + [("ashby", c, s) for c, s in w.CRYPTO_COMPANIES_ASHBY]
              + [("lever", c, s) for c, s in w.CRYPTO_COMPANIES_LEVER])
    flagged, empty, unreadable, ok = [], [], [], []
    for kind, company, slug in boards:
        try:
            r = audit_board(kind, company, slug)
        except Exception as e:
            print(f"  [WARN] {company} ({kind} {slug}): {e}", file=sys.stderr)
            continue
        if r["jobs"] == 0:
            empty.append(r)
        elif r["read"] == 0:
            unreadable.append(r)
        elif r["crypto_ads"] == 0:
            r["owner"] = board_owner(kind, slug)
            flagged.append(r)
        else:
            ok.append(r)
        time.sleep(0.3)

    def line(r):
        titles = " / ".join(r["samples"]) or "-"
        return f"  {r['company']} ({r['kind']} '{r['slug']}'), {r['jobs']} jobs. Sample: {titles}"

    print(f"Board audit: {len(boards)} boards checked\n")
    print(f"FLAGGED, none of the first {SAMPLE_ADS} ads mention crypto ({len(flagged)}):")
    print("\n".join(f"{line(r)}\n      board says: {r['owner']}" for r in flagged) or "  none")
    print(f"\nCould not read any ads ({len(unreadable)}):")
    print("\n".join(line(r) for r in unreadable) or "  none")
    print(f"\nNo jobs listed right now ({len(empty)}). Is the board still there, or did it move?")
    if empty:
        boards, hosts = apply_link_boards()
        dead = [diagnose(r["kind"], r["company"], r["slug"], boards, hosts) for r in empty]
        groups = [("Moved, with a suggested board", lambda d: "suggest" in d),
                  ("Gone, maybe found, check by hand", lambda d: "maybe" in d and "suggest" not in d),
                  ("Gone, no board found", lambda d: d["state"] != FOUND and "suggest" not in d and "maybe" not in d),
                  ("Still there", lambda d: d["state"] == FOUND)]
        for title, test in groups:
            rows = [d for d in dead if test(d)]
            print(f"\n  {title} ({len(rows)}):")
            print("\n".join(dead_line(d) for d in rows) or "    none")
    else:
        print("  none")
    print(f"\nLook fine ({len(ok)}):")
    print("\n".join(f"  {r['company']} ({r['kind']} '{r['slug']}'), "
                    f"{r['crypto_ads']}/{r['read']} ads mention crypto" for r in ok) or "  none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
