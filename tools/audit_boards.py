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

Usage:  python tools/audit_boards.py > board_audit.txt
"""

import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import web3_job_scraper as w  # noqa: E402

SAMPLE_ADS = 5


BOARD_PAGE = {"greenhouse": "https://job-boards.greenhouse.io/{slug}",
              "lever": "https://jobs.lever.co/{slug}",
              "ashby": "https://jobs.ashbyhq.com/{slug}"}


def board_owner(kind: str, slug: str) -> str:
    """Best effort: the company name and website the board itself shows."""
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
    parts = [f"name '{name[:60]}'" if name else "", f"website {urlparse(site).netloc or site}" if site else ""]
    return ", ".join(p for p in parts if p) or "board shows no name or website"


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
    print(f"\nNo jobs listed right now, possibly a dead or wrong slug ({len(empty)}):")
    print("\n".join(f"  {r['company']} ({r['kind']} '{r['slug']}')" for r in empty) or "  none")
    print(f"\nLook fine ({len(ok)}):")
    print("\n".join(f"  {r['company']} ({r['kind']} '{r['slug']}'), "
                    f"{r['crypto_ads']}/{r['read']} ads mention crypto" for r in ok) or "  none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
