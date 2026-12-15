"""Fill the Sheet's Targets tab with one list of companies to watch
(Jay, 15 Dec 2026):

  1. every company in the PLEXUS_TARGETS secret
  2. every current client in PLEXUS_CLIENTS (his own and colleagues'),
     but not past clients (lines ending ", past")
  3. the clients that were on the old watcher list (companies.yaml)

Past clients join later, one at a time, when one of their roles reaches
Jay's Solana/Rust feed (see send_telegram.py).

Rows already on the tab are never changed, and Jay's own edits stay.
Prints counts only: the repo and its logs are public.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from company_names import exact_company_key, normalise_company  # noqa: E402
from sheet import (SOURCE_CLIENTS, SOURCE_OLD_WATCHER_CLIENTS, SOURCE_TARGETS,  # noqa: E402
                   merge_targets, open_sheet)

_SUFFIX_RE = re.compile(r",\s*(mine|past|lapsed)\s*$", re.IGNORECASE)
_PAST_RE = re.compile(r",\s*past\s*$", re.IGNORECASE)


def client_checker(clients_text: str):
    names = [_SUFFIX_RE.sub("", line.strip()) for line in (clients_text or "").splitlines()]
    loose = {normalise_company(n) for n in names if n}
    exact = {exact_company_key(n) for n in names if n}
    loose.discard("")
    exact.discard("")
    return lambda name: normalise_company(name) in loose or exact_company_key(name) in exact


def current_clients(clients_text: str) -> list[str]:
    """Client names without their suffix, leaving out past clients."""
    return [_SUFFIX_RE.sub("", line.strip()).strip()
            for line in (clients_text or "").splitlines()
            if line.strip() and not _PAST_RE.search(line)]


def old_watcher_names(path: Path = HERE / "companies.yaml") -> list[str]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    return [m.group(1).strip().strip("'\"") for m in re.finditer(r"^\s*-?\s*name:\s*(.+?)\s*$", text, re.M)]


def sync(sheet, env=os.environ) -> dict:
    clients_text = env.get("PLEXUS_CLIENTS", "")
    targets = [line for line in env.get("PLEXUS_TARGETS", "").splitlines() if line.strip()]
    is_client = client_checker(clients_text)
    # The old watcher's other companies are all on the target list already.
    old_clients = [n for n in old_watcher_names() if is_client(n)]
    return merge_targets(sheet, [
        (SOURCE_TARGETS, targets),
        (SOURCE_CLIENTS, current_clients(clients_text)),
        (SOURCE_OLD_WATCHER_CLIENTS, old_clients),
    ])


def main() -> int:
    sheet = open_sheet()
    if sheet is None:
        print("GOOGLE_SERVICE_ACCOUNT_JSON or SHEET_ID not set, nothing synced")
        return 0
    counts = sync(sheet)
    print("Targets tab: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
