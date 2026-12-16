#!/usr/bin/env python3
"""Whether the daily job feed should run now (Jay, 16 Dec 2026).

GitHub starts scheduled runs hours late: the 08:00 UTC feed has started
anywhere from 16:00 that day to 04:00 the next morning. So a scheduled task
starts the feed at 06:43 UK time each morning, and the old daily schedule
stays only as a backup. Whichever comes first runs. The other is skipped
when the feed already finished successfully in the last 20 hours, so Jay
gets one digest a day and the Patch app's jobs_digest.txt isn't replaced
by a near-empty second one. A run started by hand with "force" ticked
always runs. If GitHub can't be asked, the feed runs.

Writes run=true or run=false to $GITHUB_OUTPUT. Prints one line, no names.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

WINDOW_HOURS = 20
WORKFLOW = "scraper.yml"


def ran_recently(runs: list[dict], this_run: str, now: datetime, hours: int = WINDOW_HOURS) -> bool:
    """True if another run of the workflow succeeded within `hours`."""
    since = now - timedelta(hours=hours)
    for r in runs:
        if str(r.get("id")) == str(this_run) or r.get("conclusion") != "success":
            continue
        try:
            started = datetime.fromisoformat(str(r.get("run_started_at") or r.get("created_at")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if started >= since:
            return True
    return False


def recent_runs(env=os.environ) -> list[dict]:
    url = (f"https://api.github.com/repos/{env['GITHUB_REPOSITORY']}/actions/workflows/{WORKFLOW}"
           f"/runs?status=success&per_page=10")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {env.get('GITHUB_TOKEN', '')}",
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp).get("workflow_runs", [])


def decide(env=os.environ, fetch=recent_runs, now: datetime | None = None) -> tuple[bool, str]:
    if env.get("FORCE", "").lower() == "true":
        return True, "started by hand with force, running"
    try:
        runs = fetch(env)
    except Exception as e:  # noqa: BLE001  better two digests than none
        return True, f"couldn't check earlier runs ({type(e).__name__}), running"
    if ran_recently(runs, env.get("GITHUB_RUN_ID", ""), now or datetime.now(timezone.utc)):
        return False, f"the feed already ran in the last {WINDOW_HOURS} hours, skipped"
    return True, "running"


def main() -> int:
    run, why = decide()
    print(f"Run guard: {why}")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"run={'true' if run else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
