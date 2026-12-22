"""Keep the Sheet's watch list (Targets tab) up to date.

The Sheet is the master copy (Jay, 15 Dec 2026). The PLEXUS_CLIENTS and
PLEXUS_TARGETS secrets are only a backup, used here just once each:

  1. An empty Clients tab is filled from PLEXUS_CLIENTS, with each
     client's Status (current, mine, past or lapsed).
  2. An empty Targets tab is filled from PLEXUS_TARGETS.

After that, Jay's edits in the Sheet stand. A target he deletes stays
deleted. Every run, current, mine and lapsed clients from the Clients tab
are added to the Targets tab, so they are watched. Past clients join
later, one at a time, when one of their roles reaches Jay's Solana/Rust
feed (see send_telegram.py). The clients from the old watcher list were
added once, on 15 Dec, and stay.

Closed clients (companies that have shut down) are never added, and their
Targets rows are set to 'off'. That is the only change made to rows
already on the Targets tab.

Once only: if Jay has imported his Company_Sectors file as a tab, the
Sector column on the Clients and Targets tabs is filled from it.

Once per list: if Jay has pasted a list into a tab named Plan (Jay, 17 Dec
2026), each company's Patch is set from it, and the companies on neither
tab are added to the Targets tab (see patches.py).

Prints counts only: the repo and its logs are public.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import patches  # noqa: E402
from sheet import SOURCE_CLIENTS, SOURCE_TARGETS, WATCHED_STATUSES, merge_targets, open_sheet  # noqa: E402


def sync(sheet, env=os.environ) -> dict:
    counts = {"Clients tab rows added from the backup list": sheet.seed_clients(env.get("PLEXUS_CLIENTS", ""))}
    sheet.status_dropdown()
    sources = []
    if not sheet.targets().records():
        targets = [line for line in env.get("PLEXUS_TARGETS", "").splitlines() if line.strip()]
        sources.append((SOURCE_TARGETS, targets))
    watched = [name for name, status in sheet.client_rows() if status in WATCHED_STATUSES]
    sources.append((SOURCE_CLIENTS, watched))
    counts.update(merge_targets(sheet, sources))
    counts["Targets rows switched off (closed clients)"] = sheet.switch_off_closed()
    try:
        sectors = sheet.fill_sectors()
    except Exception as e:  # noqa: BLE001  never stop the watcher over the sector import
        sectors = {f"sector import failed ({type(e).__name__}), tried again next run": 1}
    counts.update(sectors or {})
    try:
        plan = patches.import_plan(sheet)
    except Exception as e:  # noqa: BLE001  never stop the watcher over the plan
        plan = {f"Plan tab import failed ({type(e).__name__}), tried again next run": 1}
    counts.update({f"{k} (Plan tab)": v for k, v in (plan or {}).items()})
    sheet.patch_dropdowns()
    return counts


def main() -> int:
    sheet = open_sheet()
    if sheet is None:
        print("GOOGLE_SERVICE_ACCOUNT_JSON or SHEET_ID not set, nothing synced")
        return 0
    counts = sync(sheet)
    print("Sheet: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
