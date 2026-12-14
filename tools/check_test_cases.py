#!/usr/bin/env python3
"""Check the dry-run report against the test cases in CLAUDE.md.

Reads dry_run/jay_report.txt (written by `web3_job_scraper.py --dry-run`)
and prints PASS / FAIL / NOT IN TODAY'S POOL for each case. Job ads come
and go, so a case can only be checked if the role is still advertised.

Usage:  python tools/check_test_cases.py [dry_run/jay_report.txt]
"""

import re
import sys
from pathlib import Path

MUST_GO = [
    ("Render (Ashby 'render')", lambda l: "jobs.ashbyhq.com/render/" in l),
    ("Zeta (Lever 'zeta')", lambda l: "jobs.lever.co/zeta/" in l),
    ("Sonic (Greenhouse 'sonic')", lambda l: "greenhouse.io/sonic/" in l),
    ("Anchor Co-Living, Live-In Care Coordinator", lambda l: "anchor co-living" in l.lower()),
]
MUST_STAY = [
    ("Helius Senior Rust Engineer, Privacy (shown once)", r"senior rust engineer,? privacy", "helius"),
    ("Helius Senior Backend Engineer, Data Platform", r"senior backend engineer,? data platform", "helius"),
    ("Helius Staff Backend Engineer, Data Platform", r"staff backend engineer,? data platform", "helius"),
    ("Blockchain Engineer, Solana listing", r"^blockchain engineer$", "solana"),
    ("Zama Solana Program Engineer (shown once)", r"solana program engineer", "zama"),
    ("Solana Developer, Within European timezone (company filled)", r"solana developer.*european", ""),
]
KEEP_IF = [
    ("Phantom Creative Operations Manager", r"creative operations manager", "phantom"),
    ("Phantom Junior Brand Designer", r"junior brand designer", "phantom"),
    ("Helius People Ops Generalist", r"people ops generalist", "helius"),
    ("Privy Infrastructure Engineer", r"infrastructure engineer", "privy"),
    ("Privy Social & Content Marketing", r"social .* content marketing", "privy"),
    ("Turnkey Account Executive", r"account executive", "turnkey"),
    ("Ondo Senior Backend Engineer", r"senior backend engineer", "ondo"),
    ("Solana Data Scientist", r"data scientist", "solana"),
]


def parse(path: Path):
    kept, decisions = [], []
    section = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("KEPT after merging"):
            section = "kept"
            continue
        if line.startswith("All decisions"):
            section = "all"
            continue
        parts = [p.strip() for p in line.split("|")]
        if section == "kept" and line.strip().startswith("KEEP") and len(parts) >= 5:
            kept.append({"title": parts[1], "company": parts[2], "extra": parts[3], "url": parts[4], "line": line})
        elif section == "all" and len(parts) >= 6:
            decisions.append({"decision": parts[0], "reason": parts[1], "title": parts[2],
                              "company": parts[3], "source": parts[4], "url": parts[5], "line": line})
    return kept, decisions


def find(rows, title_re, company):
    return [r for r in rows if re.search(title_re, r["title"], re.I)
            and (not company or company in r["company"].lower())]


def main() -> int:
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "dry_run/jay_report.txt")
    kept, decisions = parse(path)
    print(f"Test cases from CLAUDE.md, checked against today's pool ({len(decisions)} jobs looked at)\n")
    print("Must disappear:")
    for name, test in MUST_GO:
        hits = [k for k in kept if test(k["line"])]
        seen = [d for d in decisions if test(d["line"])]
        status = "FAIL" if hits else ("PASS" if seen else "NOT IN TODAY'S POOL (board removed or role gone)")
        print(f"  {status}: {name}")
    print("\nMust stay:")
    for name, title_re, company in MUST_STAY:
        hits = find(kept, title_re, company)
        seen = find(decisions, title_re, company)
        if hits:
            note = f"shown {len(hits)}x"
            extra = "; ".join(h["extra"] for h in hits if h["extra"])
            print(f"  {'PASS' if len(hits) == 1 else 'FAIL'}: {name} ({note}{', ' + extra if extra else ''}, company: {hits[0]['company']})")
        elif seen:
            print(f"  FAIL: {name} (dropped: {seen[0]['reason']})")
        else:
            print(f"  NOT IN TODAY'S POOL: {name}")
    print("\nKeep only if the full ad mentions Solana or Rust:")
    for name, title_re, company in KEEP_IF:
        seen = find(decisions, title_re, company)
        if not seen:
            print(f"  NOT IN TODAY'S POOL: {name}")
            continue
        d = seen[0]
        print(f"  {d['decision']}: {name} ({d['reason']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
