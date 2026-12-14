#!/usr/bin/env python3
"""Check every company job board mapping in web3_job_scraper.py.

For each Greenhouse / Lever / Ashby board we read the job list, then the
full text of up to 5 ads. A board is FLAGGED when none of those ads
mention anything crypto (blockchain, web3, crypto, DeFi, Solana and so
on). That usually means the board slug belongs to a different company
with the same name, like Render the cloud host.

Nothing is removed automatically. The report lists each flagged board
with two sample job titles so Jay can decide.

Usage:  python tools/audit_boards.py > board_audit.txt
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import web3_job_scraper as w  # noqa: E402

SAMPLE_ADS = 5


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
            flagged.append(r)
        else:
            ok.append(r)
        time.sleep(0.3)

    def line(r):
        titles = " / ".join(r["samples"]) or "-"
        return f"  {r['company']} ({r['kind']} '{r['slug']}'), {r['jobs']} jobs. Sample: {titles}"

    print(f"Board audit: {len(boards)} boards checked\n")
    print(f"FLAGGED, none of the first {SAMPLE_ADS} ads mention crypto ({len(flagged)}):")
    print("\n".join(line(r) for r in flagged) or "  none")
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
