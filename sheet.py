"""Jay's private Google Sheet: the client list, the target list, each
company's careers page, and the BD watcher's memory.

The Sheet is the master copy (Jay, 15 Dec 2026): Jay edits clients and
targets here. The PLEXUS_CLIENTS and PLEXUS_TARGETS secrets are only a
backup, copied in once to fill empty tabs and used for tags on days the
Sheet can't be read.

The repo and its Actions logs are public, so anything naming target
companies lives here instead. Nothing in this module prints company
names: callers log counts only.

Tabs (created on first use, columns found by their header, so Jay can
reorder or add columns):
  About           plain-English notes on how the Sheet works (rewritten
                  when this text changes)
  Clients         one row per client, with its Status
  Targets         one row per company to watch (targets and clients)
  Watcher memory  the watcher's notes to itself (don't edit)

Needs two GitHub secrets: GOOGLE_SERVICE_ACCOUNT_JSON (the service
account's key file) and SHEET_ID (from the Sheet's web address).
"""
from __future__ import annotations

import html
import json
import os
import re
from datetime import datetime, timezone

from company_names import exact_company_key, normalise_company

ABOUT_TAB = "About"
TARGETS_TAB = "Targets"
CLIENTS_TAB = "Clients"
MEMORY_TAB = "Watcher memory"

TARGET_COLUMNS = ["Company", "Source", "Website", "Careers URL", "Platform", "How read",
                  "Confidence", "Evidence", "Status", "Last checked", "Jay's notes"]
MEMORY_COLUMNS = ["Company", "Kind", "Key", "Value", "Updated"]
CLIENT_COLUMNS = ["Company", "Status", "Notes"]

# Client Status values, the same words as the suffixes in PLEXUS_CLIENTS.
# A blank or unrecognised Status counts as current, the cautious choice
# (the CLIENT tag says "check owner before contacting").
STATUS_CURRENT, STATUS_MINE, STATUS_PAST, STATUS_LAPSED = "current", "mine", "past", "lapsed"
CLIENT_STATUSES = [STATUS_CURRENT, STATUS_MINE, STATUS_PAST, STATUS_LAPSED]
# When one company has several lines in the backup list, the most specific wins.
_STATUS_PRIORITY = {STATUS_MINE: 0, STATUS_CURRENT: 1, STATUS_PAST: 2, STATUS_LAPSED: 3}
# Clients the BD watcher watches. Past clients join when they reach Jay's feed.
WATCHED_STATUSES = {STATUS_CURRENT, STATUS_MINE, STATUS_LAPSED}
_LINE_RE = re.compile(r"^(.*?),\s*(mine|past|lapsed)\s*$", re.IGNORECASE)
TEST_RUN_TAB = "Test run"
TEST_RUN_COLUMNS = ["Date", "Message"]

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
# On a row Jay has confirmed, the watcher only fills in how to read it.
CONFIRMED_ROW_COLUMNS = {"Platform", "How read", "Status", "Last checked"}

ABOUT_TEXT = [
    ["How this Sheet works"],
    [""],
    ["This Sheet is the master copy. Edit clients and targets here."],
    ["The PLEXUS_CLIENTS and PLEXUS_TARGETS secrets are only a backup. They were copied in once, and they are used for tags only on a day the Sheet can't be read. Your Telegram digest says when that happens."],
    [""],
    ["Clients: one row per client. Change a client's Status cell to change its tag. The next feed and watcher run use it."],
    ["current: a colleague's current client. Tagged CLIENT (check owner before contacting) and watched."],
    ["mine: your own current client. Tagged MY CLIENT and watched."],
    ["past: worked with before. Tagged PAST CLIENT. Watched once one of its roles reaches your feed."],
    ["lapsed: treated as a normal target. Tagged TARGET and watched."],
    ["A blank or unrecognised Status counts as current, the cautious choice. Add a new client by typing its name and Status in a new row."],
    [""],
    ["Targets: one row per company the BD watcher looks after, targets and clients. Source says where it came from."],
    ["Add a target by typing its name in a new row. To remove a target, delete its row."],
    ["Current, mine and lapsed clients are added here by themselves. Past clients are added when one of their roles reaches your feed."],
    ["The watcher finds its website and careers page by itself on its next run, and fills in the other columns."],
    ["Confidence: high or medium rows are watched. Uncertain rows are not watched until you check them."],
    ["Found a careers page the watcher missed (Status 'no careers page' or 'website not found')? Paste it into Careers URL. The next run checks it and starts watching."],
    ["Status 'website not found': you can add the Website instead, and the next run looks for the careers page."],
    ["Status 'needs Jay': if the Careers URL is right, set Confidence to 'confirmed by Jay'. If it's wrong, paste the right one first, then set Confidence."],
    ["Any other change to a row (a new careers page for a company already watched or blocked): clear its Status cell too, so the next run checks it again."],
    ["On a row marked 'confirmed by Jay' the watcher never changes Website, Careers URL or Confidence."],
    ["To stop watching a company, set its Status here to 'off'. Deleting a current client's row doesn't stick, because current clients are always added back."],
    ["Status 'no careers page' is rechecked monthly. Status 'blocked' means a bot check, which is never bypassed."],
    ["Jay's notes is yours. The watcher never writes in it."],
    [""],
    ["Watcher memory: the watcher's own notes (jobs already seen, cooldowns). Please don't edit it."],
    ["Test run: what the last test run would have sent you on Telegram. Safe to ignore or clear."],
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
        """The About tab is the watcher's. It is rewritten when this text changes."""
        ws = self._worksheet(ABOUT_TAB, 1)
        have = [[(row[0] if row else "")] for row in ws.get_all_values()]
        while have and not have[-1][0]:
            have.pop()
        if have != ABOUT_TEXT:
            ws.clear()
            ws.update(range_name="A1", values=ABOUT_TEXT, value_input_option="RAW")

    def clients(self) -> Tab:
        return Tab(self._worksheet(CLIENTS_TAB, len(CLIENT_COLUMNS)), CLIENT_COLUMNS)

    def client_rows(self) -> list[tuple[str, str]]:
        """(company, status) for every row on the Clients tab."""
        out = []
        for rec in self.clients().records():
            name = rec.get("Company", "").strip()
            if name:
                status = rec.get("Status", "").strip().lower()
                out.append((name, status if status in CLIENT_STATUSES else STATUS_CURRENT))
        return out

    def client_lines(self) -> list[str]:
        """The Clients tab in the same format as the PLEXUS_CLIENTS secret,
        so the feed's Tagger reads both the same way."""
        return [name if status == STATUS_CURRENT else f"{name}, {status}"
                for name, status in self.client_rows()]

    def seed_clients(self, backup_text: str) -> int:
        """Fill an empty Clients tab from the PLEXUS_CLIENTS backup, once.
        After that the tab is Jay's and this never writes to it again.
        Returns the number of rows added."""
        sheet_tab = self.clients()
        if sheet_tab.records():
            return 0
        best: dict[str, tuple[str, str]] = {}
        for raw in (backup_text or "").splitlines():
            line = raw.strip()
            m = _LINE_RE.match(line)
            name, status = (m.group(1).strip(), m.group(2).lower()) if m else (line, STATUS_CURRENT)
            key = exact_company_key(name)
            if not key:
                continue
            if key not in best or _STATUS_PRIORITY[status] < _STATUS_PRIORITY[best[key][1]]:
                best[key] = (best.get(key, (name, ""))[0], status)
        sheet_tab.append([{"Company": n, "Status": st} for n, st in best.values()])
        self._status_dropdown(sheet_tab)
        return len(best)

    def _status_dropdown(self, tab: Tab) -> None:
        """A dropdown on the Status column, so a typo can't slip in. Best
        effort: the Sheet works the same without it."""
        try:
            col = CLIENT_COLUMNS.index("Status")
            self.book.batch_update({"requests": [{"setDataValidation": {
                "range": {"sheetId": tab.ws.id, "startRowIndex": 1,
                          "startColumnIndex": col, "endColumnIndex": col + 1},
                "rule": {"condition": {"type": "ONE_OF_LIST",
                                       "values": [{"userEnteredValue": v} for v in CLIENT_STATUSES]},
                         "showCustomUi": True, "strict": False}}}]})
        except Exception:  # noqa: BLE001
            pass

    def targets(self) -> Tab:
        return Tab(self._worksheet(TARGETS_TAB, len(TARGET_COLUMNS)), TARGET_COLUMNS)

    def memory(self) -> Tab:
        return Tab(self._worksheet(MEMORY_TAB, len(MEMORY_COLUMNS)), MEMORY_COLUMNS)

    def test_run(self) -> Tab:
        return Tab(self._worksheet(TEST_RUN_TAB, len(TEST_RUN_COLUMNS)), TEST_RUN_COLUMNS)

    def write_test_run(self, messages: list[str], fresh: bool) -> None:
        """What a test run would have sent Jay, as plain text (Telegram's
        formatting removed). Kept here, not in the public log. fresh=True
        clears what the last test run left."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        rows = [{"Date": now, "Message": html.unescape(re.sub(r"<[^>]+>", "", m))} for m in messages]
        tab = self.test_run()
        if fresh:
            tab.replace_all(rows)
        else:
            tab.append(rows)

    def target_names(self) -> list[str]:
        """Rows that are targets (not clients), for the daily feed's TARGET tag."""
        return [r["Company"].strip() for r in self.targets().records()
                if r.get("Company", "").strip() and r.get("Source", "").strip() not in CLIENT_SOURCES]

    def update_target(self, company: str, changes: dict) -> bool:
        """Write the watcher's findings for one company. Re-reads the tab
        first, so a row Jay moved or sorted is still found by name. Never
        touches Jay's columns, and on confirmed rows only how to read it."""
        tab = self.targets()
        key = normalise_company(company)
        for rec in tab.records():
            if normalise_company(rec.get("Company", "")) != key:
                continue
            allowed = {k: v for k, v in changes.items() if k not in JAY_ONLY_COLUMNS}
            if rec.get("Confidence", "").strip().lower() == CONFIRMED.lower():
                allowed = {k: v for k, v in allowed.items() if k in CONFIRMED_ROW_COLUMNS}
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
