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
  Clients         one row per client, with its Status and Sector
  Targets         one row per company to watch (targets and clients)
  Watcher memory  the watcher's notes to itself (don't edit)
  Test run        what the last test run would have sent
  Sectors         Jay's one-off import of Company_Sectors.csv. Used once
                  to fill the Sector columns, then renamed "Sectors (used)"
  Plan            Jay's pasted plan list (see patches.py). Used once, then
                  renamed "Plan (used)"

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

# Suggested page: the careers page the finder last put in Careers URL.
# Rejected pages: pages never to suggest again for that company, because Jay
# deleted or replaced them, or the watcher found they weren't the company's
# list of jobs (Jay, 16 and 22 Dec 2026).
SUGGESTED_COL = "Suggested page"
REJECTED_COL = "Rejected pages"
TARGET_COLUMNS = ["Company", "Source", "Website", "Careers URL", "Platform", "How read",
                  "Confidence", "Evidence", "Status", "Last checked", "Jay's notes", "Sector",
                  SUGGESTED_COL, REJECTED_COL, "Patch", "Patch evidence"]
MEMORY_COLUMNS = ["Company", "Kind", "Key", "Value", "Updated"]
CLIENT_COLUMNS = ["Company", "Status", "Notes", "Sector", "Patch", "Patch evidence"]
# Jay, 17 Dec 2026: "I keep Solana, Hugo gets non-Solana Rust" (see patches.py).
PATCH_VALUES = ["Jay", "Hugo", "check"]

# Client Status values, the same words as the suffixes in PLEXUS_CLIENTS.
# A blank or unrecognised Status counts as current, the cautious choice
# (the CLIENT tag says "check owner before contacting").
STATUS_CURRENT, STATUS_MINE, STATUS_PAST, STATUS_LAPSED = "current", "mine", "past", "lapsed"
# Jay, 15 Dec 2026: a client that has shut down. Tagged PAST CLIENT, never
# watched, never added back to the watch list, never used as a name-drop.
STATUS_CLOSED = "closed"
CLIENT_STATUSES = [STATUS_CURRENT, STATUS_MINE, STATUS_PAST, STATUS_LAPSED, STATUS_CLOSED]
# When one company has several lines in the backup list, the most specific wins.
_STATUS_PRIORITY = {STATUS_MINE: 0, STATUS_CURRENT: 1, STATUS_PAST: 2, STATUS_LAPSED: 3, STATUS_CLOSED: 4}
# Clients the BD watcher watches. Past clients join when they reach Jay's feed.
WATCHED_STATUSES = {STATUS_CURRENT, STATUS_MINE, STATUS_LAPSED}
_LINE_RE = re.compile(r"^(.*?),\s*(mine|past|lapsed|closed)\s*$", re.IGNORECASE)
OFF = "off"   # a Targets Status the watcher never watches (the same word as discovery's)

# Jay's one-off sector import: a tab with Company and Sector columns, made
# with File, Import in Google Sheets. Used once, then renamed.
SECTOR_IMPORT_TABS = {"sectors", "company_sectors", "company sectors"}
SECTOR_USED_TAB = "Sectors (used)"
# Jay, 22 Dec 2026: companies and titles never sent, in any feed or watcher
# alert. Jay adds rows himself, with no code change. Filled once, when the
# tab is first made. The same rows are the built-in list for a day the Sheet
# can't be read.
BLOCKED_TAB = "Blocked"
BLOCKED_COLUMNS = ["Company", "Title starts with", "Why"]
BLOCKED_SEED = [
    {"Company": "Plexus Resource Solutions", "Title starts with": "", "Why": "our own ads"},
    {"Company": "Gazelle Global", "Title starts with": "", "Why": "a recruitment agency"},
    {"Company": "", "Title starts with": "Language Lead", "Why": "annotation gigs, not real roles"},
]
TEST_RUN_TAB = "Test run"
TEST_RUN_COLUMNS = ["Date", "Message"]
# The watched companies the watcher couldn't read on its last run, and why
# (Jay, 16 and 23 Dec 2026). Names stay here, never in the public log.
NOT_READ_TAB = "Not read"
NOT_READ_COLUMNS = ["Company", "Why", "Careers URL", "Detail", "Date"]

# Where a row came from (the Source column). Client rows are watched like
# targets but never count as targets when the daily feed adds its tags.
SOURCE_TARGETS = "target list"
SOURCE_CLIENTS = "client list"
SOURCE_OLD_WATCHER_CLIENTS = "client (old watcher list)"
SOURCE_FEED_PAST_CLIENT = "past client in your feed"
CLIENT_SOURCES = {SOURCE_CLIENTS, SOURCE_OLD_WATCHER_CLIENTS, SOURCE_FEED_PAST_CLIENT}

# Columns only Jay writes. The watcher never changes them.
JAY_ONLY_COLUMNS = {"Company", "Jay's notes", "Sector"}
CONFIRMED = "confirmed by Jay"
# On a row Jay has confirmed, the watcher only fills in how to read it.
CONFIRMED_ROW_COLUMNS = {"Platform", "How read", "Status", "Evidence", "Last checked"}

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
    ["closed: the company has shut down. Tagged PAST CLIENT, never watched (its Targets row is set to 'off' on the next run), never added back to the watch list, and never used as a name-drop."],
    ["A blank or unrecognised Status counts as current, the cautious choice. Add a new client by typing its name and Status in a new row."],
    [""],
    ["Targets: one row per company the BD watcher looks after, targets and clients. Source says where it came from."],
    ["Add a target by typing its name in a new row. To remove a target, delete its row."],
    ["Current, mine and lapsed clients are added here by themselves. Past clients are added when one of their roles reaches your feed."],
    ["The watcher finds its website and careers page by itself on its next run, and fills in the other columns."],
    ["Confidence: high, medium and check rows are watched, unless their Patch is Hugo. Uncertain rows are not watched until you check them."],
    ["Confidence 'check': matched on name alone, and names can clash. Its alerts say so. If it's the right company, set Confidence to 'confirmed by Jay'. If not, set Status to 'off' or paste the right careers page and clear Status."],
    ["Found a careers page the watcher missed (Status 'no careers page' or 'website not found')? Paste it into Careers URL. The next run checks it and starts watching."],
    ["Status 'website not found': you can add the Website instead, and the next run looks for the careers page."],
    ["Status 'needs Jay': Evidence starts with the reason, so sorting the Evidence column groups them. The Careers URL is the best guess. If it's right, set Confidence to 'confirmed by Jay'. If it's wrong, paste the right one first, then set Confidence."],
    ["Any other change to a row (a new careers page for a company already watched or blocked): clear its Status cell too, so the next run checks it again."],
    ["On a row marked 'confirmed by Jay' the watcher never changes Website, Careers URL or Confidence."],
    ["To stop watching a company, set its Status here to 'off'. Deleting a current client's row doesn't stick, because current clients are always added back."],
    ["Status 'no careers page' is rechecked monthly. Status 'blocked' means a bot check, which is never bypassed."],
    ["Rows with no careers page, no website, a bot check or needing you are also looked up on jobs.solana.com and the VC job boards the feed reads. If one lists roles there, it's watched there. A missing website is filled in from jobs.solana.com when a company has exactly the same name there (marked 'check')."],
    ["Suggested page: the careers page the finder last put in Careers URL. If you delete or replace that page, it goes into Rejected pages and is never suggested again for that company. If you delete it from a 'needs Jay' row, the row becomes 'no careers page' (job boards are still checked, and the website again monthly)."],
    ["Rejected pages: pages never suggested again for that company. The watcher adds a page here too when it lists other companies' roles (a job board) or its feed is a blog. You can add or remove pages, separated by spaces."],
    ["Jay's notes is yours. The watcher never writes in it."],
    [""],
    ["Sector (Clients and Targets tabs) is yours too. It was filled once from your Company_Sectors file where the name matched exactly. Blank means no match. Fill or change it by hand. The watcher never writes in it again."],
    ["Sectors (used): the file that filled it. Safe to delete."],
    [""],
    ["Blocked: companies and titles that never reach you, in any feed or watcher alert. One per row: a Company (it also blocks names that start with the same words, like 'Nova' blocks 'Nova Labs'), or a 'Title starts with' (like 'Language Lead'). Why is for your notes. Add or delete rows any time. The next run uses them."],
    [""],
    ["Patch (Clients and Targets tabs): Jay, Hugo or check. Jay keeps Solana, Hugo gets non-Solana Rust."],
    ["Jay: every role at the company comes to your feed, and the watcher alerts on all its new roles. Hugo: its Rust roles go to Hugo, and the watcher doesn't watch it. A role that mentions Solana, SVM or Anchor still comes to you. check: not sure yet, please choose. Until you do, the watcher only alerts on its roles that mention Solana, SVM or Anchor."],
    ["The watcher fills a blank Patch by itself. Jay if the company is on jobs.solana.com or at least 2 of its recent ads (and a third of them) mention Solana, SVM or Anchor. check for a weaker sign (one ad, its website, its GitHub) or when nothing could be read. Hugo if its ads show no sign at all."],
    ["Patch evidence says why. A Patch you type yourself always wins: the watcher never changes it again and marks it 'set by Jay'. Clear the cell to let the watcher fill it again. An automatic 'check' is looked at again each week."],
    ["Plan: paste a list into a tab named Plan, with the columns Company, Also known as, Website and Patch. The next run sets the Patch on those companies' Clients and Targets rows (exact name or one of the other names), adds the rest to the Targets tab, then renames the tab 'Plan (used)', which is safe to delete."],
    [""],
    ["Watcher memory: the watcher's own notes (jobs already seen, cooldowns). Please don't edit it."],
    ["Test run: what the last test run would have sent you on Telegram. Safe to ignore or clear."],
    ["Not read: the watched companies the watcher couldn't read on its last run, and why. It is rewritten on every run. Sort by Why to see each group. A test run writes the same list to the Test run tab instead."],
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
            _ensure_cols(self.ws, len(header))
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
        """A row's changes in one request. Google allows 60 writes a minute,
        and one request per cell went past that (16 Dec 2026)."""
        header = self._header or self._ensure_header(self.ws.get_all_values())
        data = [{"range": _a1(row, header.index(col) + 1), "values": [[str(value)]]}
                for col, value in changes.items() if col in header]
        if data:
            self.ws.batch_update(data, raw=True)


def _ensure_cols(ws, needed: int) -> None:
    """Google refuses a write past the tab's last column, so add columns first."""
    have = getattr(ws, "col_count", None)
    if have is not None and have < needed:
        ws.add_cols(needed - have)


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

    def closed_check(self):
        """A function telling whether a company name is a closed client.
        Exact name first, so "Nova" isn't caught by a closed "Nova Labs"
        when "Nova" has its own Clients row. Then the loose name, closed
        only if every client row with that loose name is closed."""
        exact: dict[str, str] = {}
        loose: dict[str, set[str]] = {}
        for name, status in self.client_rows():
            ek, lk = exact_company_key(name), normalise_company(name)
            if ek and (ek not in exact or _STATUS_PRIORITY[status] < _STATUS_PRIORITY[exact[ek]]):
                exact[ek] = status
            if lk:
                loose.setdefault(lk, set()).add(status)

        def is_closed(company: str) -> bool:
            ek = exact_company_key(company)
            if ek in exact:
                return exact[ek] == STATUS_CLOSED
            return loose.get(normalise_company(company)) == {STATUS_CLOSED}
        return is_closed

    def switch_off_closed(self) -> int:
        """Set Status 'off' on every Targets row whose company is a closed
        client, so it is never watched. Returns how many rows changed."""
        is_closed = self.closed_check()
        tab = self.targets()
        changed = 0
        for rec in tab.records():
            if is_closed(rec.get("Company", "")) and rec.get("Status", "").strip().lower() != OFF:
                tab.update_cells(rec["_row"], {"Status": OFF})
                changed += 1
        return changed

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
        self.status_dropdown()
        return len(best)

    def status_dropdown(self) -> None:
        """A dropdown on the Clients tab's Status column, so a typo can't
        slip in. Set on every run, so a new Status (like closed) appears.
        Best effort: the Sheet works the same without it."""
        self._dropdown(self.clients(), "Status", CLIENT_STATUSES)

    def patch_dropdowns(self) -> None:
        """A Jay / Hugo / check dropdown on the Patch column of both tabs."""
        for tab in (self.targets(), self.clients()):
            self._dropdown(tab, "Patch", PATCH_VALUES)

    def _dropdown(self, tab: "Tab", column: str, values: list[str]) -> None:
        try:
            tab.records()
            col = tab._header.index(column)
            self.book.batch_update({"requests": [{"setDataValidation": {
                "range": {"sheetId": tab.ws.id, "startRowIndex": 1,
                          "startColumnIndex": col, "endColumnIndex": col + 1},
                "rule": {"condition": {"type": "ONE_OF_LIST",
                                       "values": [{"userEnteredValue": v} for v in values]},
                         "showCustomUi": True, "strict": False}}}]})
        except Exception:  # noqa: BLE001
            pass

    def targets(self) -> Tab:
        return Tab(self._worksheet(TARGETS_TAB, len(TARGET_COLUMNS)), TARGET_COLUMNS)

    def blocked(self) -> list[dict]:
        """The Blocked tab's rows. Made and filled with BLOCKED_SEED the first
        time, then it is Jay's: a row he deletes stays deleted."""
        try:
            ws, fresh = self.book.worksheet(BLOCKED_TAB), False
        except Exception:  # gspread.WorksheetNotFound
            ws, fresh = self.book.add_worksheet(title=BLOCKED_TAB, rows=100, cols=len(BLOCKED_COLUMNS)), True
        tab = Tab(ws, BLOCKED_COLUMNS)
        if fresh:
            tab.records()                 # writes the header
            tab.append(BLOCKED_SEED)
        return [{c: (rec.get(c) or "").strip() for c in BLOCKED_COLUMNS} for rec in tab.records()]

    def memory(self) -> Tab:
        return Tab(self._worksheet(MEMORY_TAB, len(MEMORY_COLUMNS)), MEMORY_COLUMNS)

    def test_run(self) -> Tab:
        return Tab(self._worksheet(TEST_RUN_TAB, len(TEST_RUN_COLUMNS)), TEST_RUN_COLUMNS)

    def not_read(self) -> Tab:
        return Tab(self._worksheet(NOT_READ_TAB, len(NOT_READ_COLUMNS)), NOT_READ_COLUMNS)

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
        records = tab.records()
        # The exact name first, so "Nova Labs" and "Nova Foundation" never
        # write over each other's rows. The looser match (which drops words
        # like Labs and Foundation) is only the fallback.
        exact, key = exact_company_key(company), normalise_company(company)
        rec = next((r for r in records if exact and exact_company_key(r.get("Company", "")) == exact), None)
        if rec is None:
            rec = next((r for r in records if key and normalise_company(r.get("Company", "")) == key), None)
        if rec is None:
            return False
        allowed = {k: v for k, v in changes.items() if k not in JAY_ONLY_COLUMNS}
        if rec.get("Confidence", "").strip().lower() == CONFIRMED.lower():
            allowed = {k: v for k, v in allowed.items() if k in CONFIRMED_ROW_COLUMNS}
        if "Careers URL" in allowed:
            # Remember what the finder suggested, so a page Jay deletes or
            # replaces is never suggested again.
            allowed[SUGGESTED_COL] = allowed["Careers URL"]
        changed = {k: v for k, v in allowed.items() if str(rec.get(k, "")) != str(v)}
        tab.update_cells(rec["_row"], changed)
        return True


    def fill_sectors(self) -> dict | None:
        """Jay, 15 Dec 2026: fill the Sector column on the Clients and Targets
        tabs once, from his imported Company_Sectors tab. Exact names only
        (capitals, spaces, punctuation and Inc or Ltd ignored). No match
        stays blank for Jay to fill. A cell that already has a Sector is
        never changed. Afterwards the import tab is renamed, so this runs
        once. Returns counts, or None when there is no import tab."""
        source = next((ws for ws in self.book.worksheets()
                       if ws.title.strip().lower() in SECTOR_IMPORT_TABS), None)
        if source is None:
            return None
        values = source.get_all_values()
        head = [h.strip().lower() for h in (values[0] if values else [])]
        if "company" not in head or "sector" not in head:
            return {"import tab has no Company and Sector columns": 1}
        ci, si = head.index("company"), head.index("sector")
        sectors: dict[str, str] = {}
        for row in values[1:]:
            name = row[ci].strip() if ci < len(row) else ""
            sector = row[si].strip() if si < len(row) else ""
            if exact_company_key(name) and sector:
                sectors.setdefault(exact_company_key(name), sector)
        counts = {}
        for label, tab in (("Clients", self.clients()), ("Targets", self.targets())):
            filled, blank = _fill_column(tab, "Sector", sectors)
            counts[f"{label} tab sectors filled"] = filled
            counts[f"{label} tab left blank"] = blank
        try:
            source.update_title(SECTOR_USED_TAB)
        except Exception:  # noqa: BLE001  (a tab with that name already exists)
            source.update_title(f"{SECTOR_USED_TAB} {datetime.now(timezone.utc):%Y-%m-%d %H%M}")
        return counts


def _fill_column(tab: Tab, column: str, by_key: dict[str, str]) -> tuple[int, int]:
    """Fill the blank cells of one column from by_key (exact company key to
    value), in one request that touches only those cells. Returns (filled,
    left blank)."""
    tab.records()                     # makes sure the column exists
    values = tab.ws.get_all_values()
    header = tab._header
    name_i, col_i = header.index("Company"), header.index(column)
    writes, blank = [], 0
    for i, row in enumerate(values[1:], start=2):
        name = row[name_i].strip() if name_i < len(row) else ""
        have = row[col_i].strip() if col_i < len(row) else ""
        if not name or have:
            continue
        value = by_key.get(exact_company_key(name), "")
        if value:
            writes.append({"range": _a1(i, col_i + 1), "values": [[value]]})
        else:
            blank += 1
    if writes:
        tab.ws.batch_update(writes, raw=True)
    return len(writes), blank


def open_sheet(env=os.environ) -> Sheet | None:
    """The Sheet, or None if the two secrets aren't set. Raises if they are
    set but the Sheet can't be opened (wrong key, not shared, and so on)."""
    key_json, sheet_id = env.get("GOOGLE_SERVICE_ACCOUNT_JSON", ""), env.get("SHEET_ID", "").strip()
    if not key_json.strip() or not sheet_id:
        return None
    import gspread
    from gspread.http_client import BackOffHTTPClient
    # Google allows 60 reads and 60 writes a minute. Past that it answers
    # "too many requests", and this client waits (2, 4, 8 seconds and so on,
    # up to about 4 minutes in all) and tries again, instead of stopping.
    client = gspread.service_account_from_dict(json.loads(key_json), http_client=BackOffHTTPClient)
    return Sheet(client.open_by_key(sheet_id))


def merge_targets(sheet: Sheet, sources: list[tuple[str, list[str]]]) -> dict:
    """Add every company not already on the Targets tab. sources is a list
    of (source label, names), added in that order. A company already there
    (under the same or a very similar name) is skipped, and so is a closed
    client. Existing rows are never changed here. Returns counts only."""
    sheet.about()
    tab = sheet.targets()
    have = {normalise_company(r.get("Company", "")) for r in tab.records()}
    have.discard("")
    is_closed = sheet.closed_check()
    new, dupes, closed = [], 0, 0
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
            if is_closed(name):        # Jay: a closed client is never added back
                closed += 1
                continue
            have.add(key)
            new.append({"Company": name, "Source": label})
            added[label] += 1
    tab.append(new)
    counts = {f"added from {label}": n for label, n in added.items()}
    counts.update({"already there": dupes, "skipped as closed": closed, "total": len(have)})
    return counts
