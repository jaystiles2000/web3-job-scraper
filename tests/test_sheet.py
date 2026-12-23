"""The private Google Sheet. In-memory fake, made-up company names."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bd-watcher"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import send_telegram as st  # noqa: E402
import sheet as sh  # noqa: E402
import sync_targets  # noqa: E402
from fake_sheet import FakeSpreadsheet  # noqa: E402


def _sheet():
    return sh.Sheet(FakeSpreadsheet())


def test_open_sheet_needs_both_secrets():
    assert sh.open_sheet({}) is None
    assert sh.open_sheet({"SHEET_ID": "x"}) is None
    assert sh.open_sheet({"GOOGLE_SERVICE_ACCOUNT_JSON": "{}"}) is None


def test_merge_adds_once_and_counts_per_source():
    s = _sheet()
    counts = sh.merge_targets(s, [
        ("target list", ["Nova", "Kite Trading"]),
        ("client list", ["Nova Labs", "Bolt", "Bolt"]),
    ])
    assert counts == {"added from target list": 2, "added from client list": 1, "already there": 2,
                      "skipped as closed": 0, "total": 3}
    assert [r["Source"] for r in s.targets().records()] == ["target list", "target list", "client list"]
    # Second run adds nothing and changes nothing.
    again = sh.merge_targets(s, [("target list", ["Nova", "Kite Trading"])])
    assert again["added from target list"] == 0 and len(s.targets().records()) == 3


BACKUP = {
    "PLEXUS_TARGETS": "Nova\nKite\n",
    "PLEXUS_CLIENTS": "Bolt\nMoss Labs, mine\nQuill, past\nWren, past\nFern, lapsed\nWren, mine\n",
}


def test_first_sync_fills_empty_tabs_from_the_backup():
    s = _sheet()
    counts = sync_targets.sync(s, BACKUP)
    # Wren is on two lines: the most specific Status wins, one row each.
    assert s.client_rows() == [("Bolt", "current"), ("Moss Labs", "mine"), ("Quill", "past"),
                               ("Wren", "mine"), ("Fern", "lapsed")]
    rows = {r["Company"]: r["Source"] for r in s.targets().records()}
    assert rows == {"Nova": "target list", "Kite": "target list", "Bolt": "client list",
                    "Moss Labs": "client list", "Wren": "client list", "Fern": "client list"}
    assert counts["Clients tab rows added from the backup list"] == 5 and counts["total"] == 6
    # Only target rows give the daily feed a TARGET tag.
    assert s.target_names() == ["Nova", "Kite"]
    # A dropdown on the Status column, so a typo can't slip in.
    rule = s.book.batch_updates[0]["requests"][0]["setDataValidation"]["rule"]
    assert [v["userEnteredValue"] for v in rule["condition"]["values"]] == ["current", "mine", "past", "lapsed",
                                                                         "closed"]


def test_after_that_the_sheet_wins_over_the_backup():
    s = _sheet()
    sync_targets.sync(s, BACKUP)
    # Jay deletes the target Kite and adds a new client by hand.
    targets = s.targets()
    kite = next(r for r in targets.records() if r["Company"] == "Kite")
    targets.ws.cells[kite["_row"] - 1] = [""] * len(targets.ws.cells[0])
    s.clients().append([{"Company": "Pine", "Status": ""}])
    counts = sync_targets.sync(s, BACKUP)
    names = [r["Company"] for r in s.targets().records()]
    assert "Kite" not in names                      # a deleted target stays deleted
    assert "Pine" in names                          # a new current client is watched
    assert counts["Clients tab rows added from the backup list"] == 0
    assert len(s.client_rows()) == 6                # the backup never writes to the tab again


def test_client_lines_use_the_backup_format_and_blank_means_current():
    s = _sheet()
    s.clients().append([{"Company": "Bolt", "Status": "current"}, {"Company": "Moss", "Status": "Mine"},
                        {"Company": "Quill", "Status": "past"}, {"Company": "Fern", "Status": "lapsed"},
                        {"Company": "Pine", "Status": ""}, {"Company": "Ash", "Status": "lapsd"}])
    assert s.client_lines() == ["Bolt", "Moss, mine", "Quill, past", "Fern, lapsed", "Pine", "Ash"]


def test_about_tab_is_rewritten_when_the_text_changes():
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    s.about()
    book.tabs["About"].cells = [["How this Sheet works"], ["an old line"]]
    s.about()
    assert [r[0] for r in book.tabs["About"].cells] == [r[0] for r in sh.ABOUT_TEXT]
    calls = len(book.tabs["About"].calls)
    s.about()                                       # unchanged text is left alone
    assert len(book.tabs["About"].calls) == calls


def test_about_tab_and_headers_created():
    book = FakeSpreadsheet()
    sh.merge_targets(sh.Sheet(book), [("target list", ["Nova"])])
    assert book.tabs["About"].cells[0] == ["How this Sheet works"]
    assert book.tabs["Targets"].cells[0] == sh.TARGET_COLUMNS
    about = " ".join(r[0] for r in sh.ABOUT_TEXT)
    assert "—" not in about and ";" not in about


def test_update_target_finds_row_by_name_and_respects_jay():
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    sh.merge_targets(s, [("target list", ["Nova", "Kite"])])
    ws = book.tabs["Targets"]
    # Jay sorts the rows, adds a note, and confirms Kite himself.
    ws.cells[1], ws.cells[2] = ws.cells[2], ws.cells[1]
    header = ws.cells[0]
    ws.cells[1][header.index("Confidence")] = "Confirmed by Jay"
    ws.cells[1][header.index("Careers URL")] = "https://kite.example/careers"
    ws.cells[2][header.index("Jay's notes")] = "met CEO"
    assert s.update_target("Nova Labs", {"Careers URL": "https://nova.example/jobs", "Status": "watching",
                                         "Jay's notes": "x", "Company": "y"})
    assert s.update_target("Kite", {"Careers URL": "https://wrong.example", "Last checked": "2026-12-15"})
    rows = {r["Company"]: r for r in s.targets().records()}
    assert rows["Nova"]["Careers URL"] == "https://nova.example/jobs" and rows["Nova"]["Status"] == "watching"
    assert rows["Nova"]["Jay's notes"] == "met CEO"
    assert rows["Kite"]["Careers URL"] == "https://kite.example/careers"  # confirmed: kept
    assert rows["Kite"]["Last checked"] == "2026-12-15"
    assert not s.update_target("Unknown Co", {"Status": "x"})


def test_update_target_uses_the_exact_name_before_the_loose_one():
    book = FakeSpreadsheet()
    ws = book.add_worksheet("Targets", 10, 10)
    ws.cells = [["Company", "Status"], ["Nova Labs", ""], ["Nova Foundation", ""]]
    s = sh.Sheet(book)
    s.update_target("Nova Foundation", {"Status": "watching"})
    s.update_target("Nova Labs", {"Status": "no careers page"})
    rows = {r["Company"]: r["Status"] for r in s.targets().records()}
    assert rows == {"Nova Labs": "no careers page", "Nova Foundation": "watching"}
    # A looser spelling still finds its row when there's no exact one.
    s.update_target("Nova Foundation Inc", {"Status": "off"})
    s.update_target("nova", {"Status": "blocked"})
    rows = {r["Company"]: r["Status"] for r in s.targets().records()}
    assert rows == {"Nova Labs": "blocked", "Nova Foundation": "off"}


def test_columns_found_by_header_when_jay_reorders():
    book = FakeSpreadsheet()
    ws = book.add_worksheet("Targets", 10, 10)
    ws.cells = [["Jay's notes", "Company", "Extra"], ["hi", "Nova", "keep"]]
    s = sh.Sheet(book)
    s.update_target("Nova", {"Status": "watching"})
    rows = s.targets().records()
    assert rows[0]["Company"] == "Nova" and rows[0]["Extra"] == "keep" and rows[0]["Status"] == "watching"
    assert ws.cells[0][:3] == ["Jay's notes", "Company", "Extra"]


def test_memory_tab_round_trip():
    s = _sheet()
    tab = s.memory()
    tab.replace_all([{"Company": "Nova", "Kind": "job", "Key": "abc", "Value": "", "Updated": "2026-12-15"}])
    assert [r["Key"] for r in s.memory().records()] == ["abc"]


def test_memory_tab_grows_before_a_big_write():
    s = _sheet()
    tab = s.memory()
    tab.replace_all([{"Company": "Nova", "Kind": "job", "Key": str(i)} for i in range(500)])
    calls = tab.ws.calls
    assert ("resize", 502) in calls
    assert calls.index(("resize", 502)) < len(calls) - 1     # resized before the write
    assert len(s.memory().records()) == 500


def test_sheet_names_never_beat_a_client():
    t = st.Tagger("Nova Labs\nBolt, past", "Kite", sheet_targets=["Nova", "Bolt Protocol", "Quill"])
    assert t.tag_for("Nova") == st.TAG_CLIENT            # Sheet name, client wins
    assert t.tag_for("Bolt Protocol") == st.TAG_PAST_CLIENT
    assert t.tag_for("Quill") == st.TAG_TARGET
    assert t.tag_for("Kite") == st.TAG_TARGET
    # The same name in the reviewed secret keeps the exact-name rule.
    assert st.Tagger("Nova Labs", "Nova").tag_for("Nova") == st.TAG_TARGET


def test_feed_uses_the_backup_when_sheet_unreachable(monkeypatch, capsys):
    env = {"GOOGLE_SERVICE_ACCOUNT_JSON": "not json", "SHEET_ID": "abc",
           "PLEXUS_CLIENTS": "Bolt, past", "PLEXUS_TARGETS": "Nova"}
    tagger, note = st.build_tagger(env)
    assert tagger.tag_for("Bolt") == st.TAG_PAST_CLIENT and tagger.tag_for("Nova") == st.TAG_TARGET
    assert note == st.BACKUP_NOTE
    out = capsys.readouterr().out
    assert "Sheet not reachable" in out and "abc" not in out and "Bolt" not in out


def test_the_sheet_wins_when_it_disagrees_with_the_backup(monkeypatch, capsys):
    s = _sheet()
    sync_targets.sync(s, BACKUP)
    # Jay marks Bolt lapsed, Quill current, and deletes the target Kite.
    clients = s.clients()
    for rec in clients.records():
        if rec["Company"] in ("Bolt", "Quill"):
            clients.update_cells(rec["_row"], {"Status": "lapsed" if rec["Company"] == "Bolt" else "current"})
    targets = s.targets()
    kite = next(r for r in targets.records() if r["Company"] == "Kite")
    targets.ws.cells[kite["_row"] - 1] = [""] * len(targets.ws.cells[0])
    monkeypatch.setattr(sh, "open_sheet", lambda env=None: s)
    tagger, note = st.build_tagger({**BACKUP, "GOOGLE_SERVICE_ACCOUNT_JSON": "{}", "SHEET_ID": "x"})
    assert note == ""
    assert tagger.tag_for("Bolt") == st.TAG_TARGET           # lapsed in the Sheet
    assert tagger.tag_for("Quill") == st.TAG_CLIENT          # current in the Sheet, past in the backup
    assert tagger.tag_for("Moss Labs") == st.TAG_MY_CLIENT
    assert tagger.tag_for("Kite") == st.TAG_NEW              # deleted in the Sheet
    assert tagger.tag_for("Nova") == st.TAG_TARGET
    out = capsys.readouterr().out
    assert "from the Sheet" in out and "Bolt" not in out and "Kite" not in out


def _set(book, tab, company, column, value):
    ws = book.tabs[tab]
    header = ws.cells[0]
    for row in ws.cells[1:]:
        if row[header.index("Company")] == company:
            row.extend([""] * (len(header) - len(row)))
            row[header.index(column)] = value
            return
    raise KeyError(company)


def _rows(s, tab="Targets"):
    return {r["Company"]: r for r in (s.targets() if tab == "Targets" else s.clients()).records()}


def test_closed_client_is_tagged_past_never_watched_and_never_added_back():
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    env = {"PLEXUS_TARGETS": "Kite\n", "PLEXUS_CLIENTS": "Bolt\nNova\nNova Labs\n"}
    sync_targets.sync(s, env)
    assert set(_rows(s)) == {"Kite", "Bolt", "Nova"}
    # Jay marks two clients closed in the Clients tab.
    _set(book, "Clients", "Bolt", "Status", "closed")
    _set(book, "Clients", "Nova Labs", "Status", "Closed")
    counts = sync_targets.sync(s, env)
    rows = _rows(s)
    assert rows["Bolt"]["Status"] == "off"
    # "Nova" has its own Clients row (current), so the closed "Nova Labs" doesn't switch it off.
    assert rows["Nova"]["Status"] == "" and rows["Kite"]["Status"] == ""
    assert counts["Targets rows switched off (closed clients)"] == 1
    # The dropdown offers closed.
    offered = [[v["userEnteredValue"] for v in u["requests"][0]["setDataValidation"]["rule"]["condition"]["values"]]
               for u in book.batch_updates if "setDataValidation" in u["requests"][0]]
    assert any("closed" in values for values in offered)
    assert ["Jay", "Hugo", "check"] in offered        # and the Patch column has its own
    # Tagged PAST CLIENT in the feed, from the Sheet or from a backup line.
    assert "Bolt, closed" in s.client_lines()
    tagger = st.Tagger("\n".join(s.client_lines()), "Kite")
    assert tagger.tag_for("Bolt") == st.TAG_PAST_CLIENT
    assert st.Tagger("Bolt, closed").tag_for("Bolt Labs") == st.TAG_PAST_CLIENT
    # Jay deletes Bolt's Targets row: it stays deleted.
    ws = book.tabs["Targets"]
    ws.cells = [r for r in ws.cells if r[0] != "Bolt"]
    sync_targets.sync(s, env)
    assert "Bolt" not in _rows(s)
    # A Bolt role reaching the feed never puts it back on the watch list.
    counts = sh.merge_targets(s, [(sh.SOURCE_FEED_PAST_CLIENT, ["Bolt Labs", "Quill"])])
    assert counts["skipped as closed"] == 1 and "Bolt Labs" not in _rows(s) and "Quill" in _rows(s)
    # A second run changes nothing more.
    assert sync_targets.sync(s, env)["Targets rows switched off (closed clients)"] == 0


def _import_tab(book, title, rows):
    ws = book.add_worksheet(title, 200, 5)
    ws.cells = [list(r) for r in rows]
    return ws


def test_sector_column_filled_once_from_the_import_tab():
    book = FakeSpreadsheet()
    # Tabs made before the Sector column existed, with no spare columns,
    # like the real Targets tab.
    old_targets = [c for c in sh.TARGET_COLUMNS if c != "Sector"]
    t = book.add_worksheet("Targets", 200, len(old_targets))
    t.cells = [old_targets, ["Kite", "target list"] + [""] * (len(old_targets) - 2),
               ["Moss", "target list"] + [""] * (len(old_targets) - 2)]
    c = book.add_worksheet("Clients", 200, 3)
    c.cells = [["Company", "Status", "Notes"], ["Bolt", "", ""], ["Nova Labs", "past", ""],
               ["Fern", "lapsed", ""]]
    s = sh.Sheet(book)
    # No import tab yet: the column appears, empty, and nothing is renamed.
    counts = sync_targets.sync(s, {})
    assert not any("sector" in k for k in counts)
    assert _rows(s, "Clients")["Bolt"]["Sector"] == ""
    assert book.tabs["Targets"].cells[0][-1] == "Sector" and t.col_count == len(sh.TARGET_COLUMNS)
    # Jay fills one himself, then imports his file (File, Import, Insert new sheet).
    _set(book, "Clients", "Fern", "Sector", "Jay's own")
    _import_tab(book, "Company_Sectors", [["Company", "Sector"], ["BOLT", "DeFi"], ["Nova", "AI"],
                                          ["Kite Inc", "Data & Analytics"], ["Fern", "Oracles"]])
    counts = sync_targets.sync(s, {})
    clients, targets = _rows(s, "Clients"), _rows(s)
    assert clients["Bolt"]["Sector"] == "DeFi"          # capitals ignored
    assert clients["Nova Labs"]["Sector"] == ""          # only a loose match: left for Jay
    assert clients["Fern"]["Sector"] == "Jay's own"      # never overwritten
    assert targets["Kite"]["Sector"] == "Data & Analytics" and targets["Bolt"]["Sector"] == "DeFi"
    assert targets["Moss"]["Sector"] == "" and targets["Fern"]["Sector"] == "Oracles"
    assert counts["Clients tab sectors filled"] == 1 and counts["Clients tab left blank"] == 1
    assert counts["Targets tab sectors filled"] == 3 and counts["Targets tab left blank"] == 1
    # Renamed, so it is used once: a cell Jay clears later stays clear.
    assert "Company_Sectors" not in book.tabs and "Sectors (used)" in book.tabs
    _set(book, "Clients", "Bolt", "Sector", "")
    assert not any("sector" in k for k in sync_targets.sync(s, {}))
    assert _rows(s, "Clients")["Bolt"]["Sector"] == ""
    # The watcher never writes a Sector.
    s.update_target("Kite", {"Sector": "x", "Status": "watching"})
    assert _rows(s)["Kite"]["Sector"] == "Data & Analytics"


def test_a_second_import_or_a_bad_one():
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    sync_targets.sync(s, {"PLEXUS_CLIENTS": "Bolt\n"})
    _import_tab(book, "Sectors (used)", [["Company", "Sector"]])
    # No header row: nothing filled, nothing renamed, the log says why.
    bad = _import_tab(book, "Sectors", [["Bolt", "DeFi"]])
    counts = sync_targets.sync(s, {})
    assert counts["import tab has no Company and Sector columns"] == 1 and bad.title == "Sectors"
    # Fixed, with a "Sectors (used)" tab already there: renamed with the date.
    bad.cells.insert(0, ["company", "SECTOR"])
    sync_targets.sync(s, {})
    assert _rows(s, "Clients")["Bolt"]["Sector"] == "DeFi"
    assert bad.title.startswith("Sectors (used) ") and "Sectors" not in book.tabs


def test_sync_log_line_has_counts_only(capsys, monkeypatch):
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    monkeypatch.setattr(sync_targets, "open_sheet", lambda: s)
    monkeypatch.setenv("PLEXUS_CLIENTS", "Bolt\nQuill, closed\n")
    _import_tab(book, "Sectors", [["Company", "Sector"], ["Bolt", "DeFi"]])
    sync_targets.main()
    out = capsys.readouterr().out
    assert "Bolt" not in out and "Quill" not in out and "DeFi" not in out
    assert "1 Clients tab sectors filled" in out


def test_a_row_is_written_in_one_request():
    """Google allows 60 writes a minute. One request per cell went past that
    on a big run (16 Dec 2026), so a row's changes go in one request."""
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    sh.merge_targets(s, [("target list", ["Nova", "Kite"])])
    ws = book.tabs["Targets"]
    ws.calls.clear()
    s.update_target("Nova", {"Careers URL": "https://jobs.ashbyhq.com/nova", "Platform": "Ashby",
                             "How read": "API", "Confidence": "high", "Status": "watching"})
    # 5 cells plus the Suggested page the finder remembers, in one request.
    assert [c for c in ws.calls if c[0] == "batch_update"] == [("batch_update", 6)]
    row = next(r for r in s.targets().records() if r["Company"] == "Nova")
    assert (row["Platform"], row["Status"]) == ("Ashby", "watching")
    assert row[sh.SUGGESTED_COL] == "https://jobs.ashbyhq.com/nova"
    ws.calls.clear()
    s.update_target("Nova", {"Platform": "Ashby"})               # nothing changed, nothing written
    assert not [c for c in ws.calls if c[0] == "batch_update"]


def test_the_sheet_is_opened_with_a_client_that_waits_and_retries(monkeypatch):
    import types
    seen = {}
    http = types.ModuleType("gspread.http_client")
    http.BackOffHTTPClient = type("BackOffHTTPClient", (), {})
    gs = types.ModuleType("gspread")
    gs.http_client = http

    def from_dict(info, http_client=None):
        seen["client"] = http_client
        return types.SimpleNamespace(open_by_key=lambda key: FakeSpreadsheet())
    gs.service_account_from_dict = from_dict
    monkeypatch.setitem(sys.modules, "gspread", gs)
    monkeypatch.setitem(sys.modules, "gspread.http_client", http)
    assert sh.open_sheet({"GOOGLE_SERVICE_ACCOUNT_JSON": "{}", "SHEET_ID": "abc"}) is not None
    assert seen["client"] is http.BackOffHTTPClient
