"""Fill the Sheet's Targets tab with one list of companies to watch:
Jay's PLEXUS_TARGETS secret plus the old watcher list (companies.yaml).

Old watcher companies that are on the client list are left out, so a
client never becomes a target under a slightly different name. Rows
already on the tab are never changed, and Jay's own edits stay.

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
from sheet import merge_targets, open_sheet  # noqa: E402

_SUFFIX_RE = re.compile(r",\s*(mine|past|lapsed)\s*$", re.IGNORECASE)


def client_checker(clients_text: str):
    names = [_SUFFIX_RE.sub("", line.strip()) for line in (clients_text or "").splitlines()]
    loose = {normalise_company(n) for n in names if n}
    exact = {exact_company_key(n) for n in names if n}
    loose.discard("")
    exact.discard("")
    return lambda name: normalise_company(name) in loose or exact_company_key(name) in exact


def old_watcher_names(path: Path = HERE / "companies.yaml") -> list[str]:
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    return [m.group(1).strip().strip("'\"") for m in re.finditer(r"^\s*-?\s*name:\s*(.+?)\s*$", text, re.M)]


def sync(sheet, env=os.environ) -> dict:
    targets = [line for line in env.get("PLEXUS_TARGETS", "").splitlines() if line.strip()]
    return merge_targets(sheet, [
        ("target list", targets, False),
        ("old watcher list", old_watcher_names(), True),
    ], is_client=client_checker(env.get("PLEXUS_CLIENTS", "")))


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
