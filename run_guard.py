#!/usr/bin/env python3
"""Whether the daily job feed should run now (Jay, 16 and 17 Dec 2026).

GitHub starts scheduled runs hours late: the 08:00 UTC feed has started
anywhere from 16:00 that day to 04:00 the next morning. So a scheduled task
starts the feed at 06:43 UK time each morning, and the old daily schedule
stays only as a backup.

The feed runs once per "feed day", which starts at 06:00 UK time. A run is
skipped when the feed already finished successfully since the last 06:00 UK
time. So the 06:43 morning run always runs, and the late backup only runs
on a day the morning run didn't succeed. Jay gets one digest a day, and the
Patch app's jobs_digest.txt isn't replaced by a near-empty second one.

(Until 17 Dec the rule was "not in the last 20 hours". The late backup then
ran every evening and the morning run would have been skipped every day.)

A run started by hand with "force" ticked always runs. If GitHub can't be
asked, the feed runs.

Writes run=true or run=false to $GITHUB_OUTPUT. Prints one line, no names.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
DAY_STARTS = 6  # 06:00 UK time
WORKFLOW = "scraper.yml"


def day_start(now: datetime) -> datetime:
    """The most recent 06:00 UK time at or before `now`, in UTC."""
    local = now.astimezone(UK)
    if local.hour < DAY_STARTS:
        local -= timedelta(days=1)
    start = datetime(local.year, local.month, local.day, DAY_STARTS, tzinfo=UK)
    return start.astimezone(timezone.utc)


def ran_today(runs: list[dict], this_run: str, now: datetime) -> bool:
    """True if another run of the workflow succeeded since the last 06:00 UK time."""
    since = day_start(now)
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
    if ran_today(runs, env.get("GITHUB_RUN_ID", ""), now or datetime.now(timezone.utc)):
        return False, "the feed already ran today (since 06:00 UK time), skipped"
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
