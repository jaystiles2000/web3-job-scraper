"""Jay's private Google Sheet: the target list, each company's careers
page, and the BD watcher's memory.

The repo and its Actions logs are public, so anything naming target
companies lives here instead. Nothing in this module prints company
names: callers log counts only.

Tabs (created on first use, columns found by their header, so Jay can
reorder or add columns):
  About           plain-English notes on how the Sheet works
  Targets         one row per company to watch (targets and clients)
  Watcher memory  the watcher's notes to itself (don't edit)

Needs two GitHub secrets: GOOGLE_SERVICE_ACCOUNT_JSON (the service
account's key file) and SHEET_ID (from the Sheet's web address).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from company_names import normalise_company

ABOUT_TAB = "About"
TARGETS_TAB = "Targets"
MEMORY_TAB = "Watcher memory"

TARGET_COLUMNS = ["Company", "Source", "Website", "Careers URL", "Platform", "How read",
                  "Confidence", "Evidence", "Status", "Last checked", "Jay's notes"]
MEMORY_COLUMNS = ["Company", "Kind", "Key", "Value", "Updated"]

# Where a row came from (the Source column). Client rows are watched like
# targets but never count as targets when the daily feed adds its tags.
SOURCE_TARGETS = "target list"
SOURCE_CLIENTS = "client list"
SOURCE_OLD_WATCHER_CLIENTS = "client (old watcher list)"
SOURCE_FEED_PAST_CLIENT = "past client in your feed"
CLIENT_SOURCES = {SOURCE_CLIENTS, SOURCE_OLD_WATCHER_CLIENTS, SOURCE_FEED_PAST_CLIENT}

# Columns only Jay writes. The watcher never changes them.
JAY_ONLY_COLUMNS = {"Company", "Jay's notes"}
CONFIRMED = "confirmed by Jay"

ABOUT_TEXT = [
    ["How this Sheet works"],
    [""],
    ["Targets: one row per company the BD watcher looks after, targets and clients. Source says where it came from."],
    ["Add a company by typing its name in a new row. Past clients are added when one of their roles reaches your feed."],
    ["The watcher finds its website and careers page by itself on its next run, and fills in the other columns."],
    ["Confidence: high or medium rows are watched. Uncertain rows are not watched until you check them."],
    ["To fix a row: correct the Careers URL (and Website if needed), then set Confidence to 'confirmed by Jay'."],
    ["The watcher never changes a row marked 'confirmed by Jay', apart from Last checked."],
    ["To stop watching a company without deleting it, set Status to 'off'."],
    ["Status 'no careers page' is rechecked monthly. Status 'blocked' means a bot check, which is never bypassed."],
    ["Jay's notes is yours. The watcher never writes in it."],
    [""],
    ["Watcher memory: the watcher's own notes (jobs already seen, cooldowns). Please don't edit it."],
]


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Tab:
    """One worksheet, addressed by column names. Wraps a gspread Worksheet
    (or a fake one in tests) using only get_all_values, update, append_rows,
    clear and resize."""

    def __init__(self, ws, columns: list[str]):
        self.ws = ws
        self.columns = columns
        self._header: list[str] = []

    def _ensure_header(self, values: list[list[str]]) -> list[str]:
        header = list(values[0]) if values else []
        missing = [c for c in self.columns if c not in header]
        if missing or not values:
            header = header + missing
            self.ws.update(range_name="A1", values=[header], value_input_option="RAW")
        self._header = header
        return header

    def records(self) -> list[dict]:
        """Every row as {column: value}, with its sheet row number in "_row"."""
        values = self.ws.get_all_values()
        header = self._ensure_header(values)
        out = []
        for i, row in enumerate(values[1:], start=2):
            rec = {h: (row[j] if j < len(row) else "") for j, h in enumerate(header) if h}
            if any(v.strip() for v in rec.values()):
                rec["_row"] = i
                out.append(rec)
        return out

    def append(self, records: list[dict]) -> None:
        if not records:
            return
        header = self._header or self._ensure_header(self.ws.get_all_values())
        self.ws.append_rows([[str(r.get(h, "")) for h in header] for r in records],
                            value_input_option="RAW")

    def replace_all(self, records: list[dict]) -> None:
        """Rewrite the whole tab (the watcher's memory only)."""
        self.ws.clear()
        rows = [self.columns] + [[str(r.get(h, "")) for h in self.columns] for r in records]
        # A new tab has 200 rows, and Google refuses writes past the last row.
        self.ws.resize(rows=len(rows) + 1, cols=len(self.columns))
        self.ws.update(range_name="A1", values=rows, value_input_option="RAW")

    def update_cells(self, row: int, changes: dict) -> None:
        header = self._header or self._ensure_header(self.ws.get_all_values())
        for col, value in changes.items():
            if col in header:
                self.ws.update(range_name=_a1(row, header.index(col) + 1), values=[[str(value)]],
                               value_input_option="RAW")


def _a1(row: int, col: int) -> str:
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row}"


class Sheet:
    def __init__(self, spreadsheet):
        self.book = spreadsheet

    def _worksheet(self, title: str, cols: int):
        try:
            return self.book.worksheet(title)
        except Exception:  # gspread.WorksheetNotFound
            return self.book.add_worksheet(title=title, rows=200, cols=max(cols, 5))

    def about(self) -> None:
        ws = self._worksheet(ABOUT_TAB, 1)
        if not ws.get_all_values():
            ws.update(range_name="A1", values=ABOUT_TEXT, value_input_option="RAW")

    def targets(self) -> Tab:
        return Tab(self._worksheet(TARGETS_TAB, len(TARGET_COLUMNS)), TARGET_COLUMNS)

    def memory(self) -> Tab:
        return Tab(self._worksheet(MEMORY_TAB, len(MEMORY_COLUMNS)), MEMORY_COLUMNS)

    def target_names(self) -> list[str]:
        """Rows that are targets (not clients), for the daily feed's TARGET tag."""
        return [r["Company"].strip() for r in self.targets().records()
                if r.get("Company", "").strip() and r.get("Source", "").strip() not in CLIENT_SOURCES]

    def update_target(self, company: str, changes: dict) -> bool:
        """Write the watcher's findings for one company. Re-reads the tab
        first, so a row Jay moved or sorted is still found by name. Never
        touches Jay's columns, and only Last checked on confirmed rows."""
        tab = self.targets()
        key = normalise_company(company)
        for rec in tab.records():
            if normalise_company(rec.get("Company", "")) != key:
                continue
            allowed = {k: v for k, v in changes.items() if k not in JAY_ONLY_COLUMNS}
            if rec.get("Confidence", "").strip().lower() == CONFIRMED.lower():
                allowed = {k: v for k, v in allowed.items() if k == "Last checked"}
            changed = {k: v for k, v in allowed.items() if str(rec.get(k, "")) != str(v)}
            tab.update_cells(rec["_row"], changed)
            return True
        return False


def open_sheet(env=os.environ) -> Sheet | None:
    """The Sheet, or None if the two secrets aren't set. Raises if they are
    set but the Sheet can't be opened (wrong key, not shared, and so on)."""
    key_json, sheet_id = env.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""), env.get("SHEET_ID", "").strip()
    if not key_json.strip() or not sheet_id:
        return None
    import gspread
    client = gspread.service_account_from_dict(json.loads(key_json))
    return Sheet(client.open_by_key(sheet_id))


def merge_targets(sheet: Sheet, sources: list[tuple[str, list[str]]]) -> dict:
    """Add every company not already on the Targets tab. sources is a list
    of (source label, names), added in that order. A company already there
    (under the same or a very similar name) is skipped, and existing rows
    are never changed. Returns counts only."""
    sheet.about()
    tab = sheet.targets()
    have = {normalise_company(r.get("Company", "")) for r in tab.records()}
    have.discard("")
    new, dupes = [], 0
    added: dict[str, int] = {}
    for label, names in sources:
        added.setdefault(label, 0)
        for raw in names:
            name = raw.strip()
            key = normalise_company(name)
            if not key:
                continue
            if key in have:
                dupes += 1
                continue
            have.add(key)
            new.append({"Company": name, "Source": label})
            added[label] += 1
    tab.append(new)
    counts = {f"added from {label}": n for label, n in added.items()}
    counts.update({"already there": dupes, "total": len(have)})
    return counts
