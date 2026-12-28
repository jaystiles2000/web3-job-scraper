"""Jay's holiday file (Jay, 28 Dec 2026).

Every role his own job feed sent him from 25 Dec 2026 to his first day back,
one line each: company, role, link, date first posted, Patch value and the
day it was sent. The market map is left out. Jay pastes it into another
Claude chat to work through the roles he hasn't contacted yet.

It is sent once, to Jay's Telegram as a file, by the first feed run on or
after 4 Jan 2027 that can read the Sheet (the Patch values live there).
The file is written to the runner's temp folder, never to the repo, and
the log prints counts only.

The roles come from the committed jobs_digest.txt of each day (the last
commit of the day) plus today's, which isn't committed yet. The date first
posted comes from each role's ad.

    python tools/holiday_file.py             # the feed run's step
    python tools/holiday_file.py --dry-run   # counts only, sends and saves nothing
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import web3_job_scraper as w  # noqa: E402

START = "2026-12-25"
FIRST_DAY = "2027-01-04"
STATE_KEY = "holiday_file_sent"
FILE_NAME = "jay_holiday_roles.txt"
DIGEST = "jobs_digest.txt"


def uk_today() -> str:
    return datetime.now(ZoneInfo("Europe/London")).strftime("%Y-%m-%d")


def digests_by_day(since: str = START, repo: Path = ROOT) -> list[tuple[str, str]]:
    """(day, digest text) for each day since `since`, the last commit of each day."""
    shallow = subprocess.run(["git", "rev-parse", "--is-shallow-repository"], cwd=repo,
                             capture_output=True, text=True).stdout.strip() == "true"
    if shallow:   # GitHub's checkout holds only the latest commit. Fetch from the day before.
        subprocess.run(["git", "fetch", "--quiet", "--shallow-since=2026-12-24T00:00:00Z", "origin", "main"],
                       cwd=repo, capture_output=True)
    log = subprocess.run(["git", "log", "--since", f"{since}T00:00:00Z", "--format=%H %cs", "--", DIGEST],
                         cwd=repo, capture_output=True, text=True).stdout
    last_of_day: dict[str, str] = {}
    for line in log.splitlines():
        sha, day = line.split()
        last_of_day.setdefault(day, sha)          # newest first, so this is the day's last commit
    out = []
    for day, sha in sorted(last_of_day.items()):
        text = subprocess.run(["git", "show", f"{sha}:{DIGEST}"], cwd=repo, capture_output=True, text=True).stdout
        out.append((day, text))
    return out


def parse_digest(text: str) -> list[dict]:
    """The roles in one of Jay's digests: title, company, link and the
    "open since" month when the digest shows one."""
    roles = []
    for block in re.split(r"\n\s*\n", text or ""):
        lines = [x.strip() for x in block.strip().splitlines() if x.strip()]
        link = next((x.removeprefix("🔗").strip() for x in lines if x.startswith("🔗")), "")
        if not link or not lines[0].startswith("<b>"):
            continue
        title = re.sub(r"<[^>]+>", "", lines[0]).strip()
        company = next((x.removeprefix("🏢").strip() for x in lines if x.startswith("🏢")), "")
        since = next((m.group(1) for x in lines if (m := re.search(r"open since (\w+ \d{4})", x))), "")
        roles.append({"title": title, "company": company, "link": link, "since": since})
    return roles


def posted_date(link: str) -> str:
    """The date the ad says it was first posted, or ""."""
    try:
        _, info = w._read_ats(link) if w._ats_match(link) else w._read_page(link)
    except Exception:  # noqa: BLE001  one ad never stops the file
        return ""
    return str(info.get("posted_at") or "")[:10]


def build(days: list[tuple[str, str]], patch_of, posted_of, today: str) -> tuple[str, int]:
    """The file's text and the number of roles in it."""
    roles: dict[str, dict] = {}
    for day, text in days:
        for role in parse_digest(text):
            if role["link"] not in roles:
                roles[role["link"]] = {**role, "sent": day}
    rows = sorted(roles.values(), key=lambda r: (r["sent"], r["company"].lower(), r["title"].lower()))
    end = datetime.strptime(today, "%Y-%m-%d").strftime("%-d %b %Y")
    lines = [f"Your job feed, 25 Dec 2026 to {end}: {len(rows)} roles, one per line.",
             "Company | Role | Link | Date first posted | Patch | Day sent",
             "The market map is left out. The 24 Dec backlog and catch-up files, and any catch-up file "
             "sent since, are in your Telegram only.", ""]
    for r in rows:
        posted = posted_of(r["link"]) or (f"open since {r['since']}" if r["since"] else "not shown on the ad")
        patch = patch_of(r["company"]) or "blank"
        lines.append(" | ".join([r["company"] or "company not shown", r["title"], r["link"],
                                 posted, patch, r["sent"]]))
    return "\n".join(lines) + "\n", len(rows)


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    state_path = ROOT / "feed_state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    today = uk_today()
    if not dry and (state.get(STATE_KEY) or today < FIRST_DAY):
        print("Holiday file: not due")
        return 0
    book = w._feed_sheet(None if not dry else {})
    w.PATCHES = w.load_patches(book)
    if w.PATCHES is None and not dry:
        print("Holiday file: the Sheet couldn't be read, so it waits for the next run")
        return 0
    days = digests_by_day()
    today_digest = ROOT / DIGEST
    if today_digest.exists() and today not in {d for d, _ in days}:
        days.append((today, today_digest.read_text(encoding="utf-8")))
    text, count = build(days, w.company_patch, posted_date, today)
    out = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / FILE_NAME
    out.write_text(text, encoding="utf-8")
    print(f"Holiday file: {count} roles from {len(days)} days")
    if dry:
        print("Holiday file: test run, nothing sent or saved")
        return 0
    token, chat = os.environ.get("TELEGRAM_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not (token and chat):
        print("Holiday file: TELEGRAM_TOKEN or TELEGRAM_CHAT_ID not set, nothing sent")
        return 0
    from send_telegram import send_chunked, send_document
    send_chunked(token, chat, f"📎 <b>Welcome back.</b> Every role your feed sent you since 25 Dec is in the "
                              f"file below, {count} roles, one per line with its Patch.")
    send_document(token, chat, FILE_NAME, text)
    state[STATE_KEY] = today
    w._save_json(state_path, state)
    print("Holiday file: sent")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
