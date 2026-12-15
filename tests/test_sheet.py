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
    assert counts == {"added from target list": 2, "added from client list": 1, "already there": 2, "total": 3}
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
    assert [v["userEnteredValue"] for v in rule["condition"]["values"]] == ["current", "mine", "past", "lapsed"]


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
