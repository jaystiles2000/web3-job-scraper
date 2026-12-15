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


def test_sync_adds_targets_current_clients_and_old_watcher_clients(monkeypatch):
    s = _sheet()
    monkeypatch.setattr(sync_targets, "old_watcher_names", lambda: ["Nova", "Quill", "Fern"])
    counts = sync_targets.sync(s, {
        "PLEXUS_TARGETS": "Nova\nKite\n",
        "PLEXUS_CLIENTS": "Bolt\nMoss Labs, mine\nQuill, past\nWren, past\nFern, lapsed\n",
    })
    rows = {r["Company"]: r["Source"] for r in s.targets().records()}
    assert rows == {"Nova": "target list", "Kite": "target list", "Bolt": "client list",
                    "Moss Labs": "client list", "Fern": "client list",
                    "Quill": "client (old watcher list)"}           # Wren: past, never in the feed
    assert counts["total"] == 6
    # Only target rows give the daily feed a TARGET tag.
    assert s.target_names() == ["Nova", "Kite"]


def test_current_clients_drops_suffixes_and_past():
    text = "Bolt\nMoss Labs, mine\nQuill, PAST\n\nFern, lapsed"
    assert sync_targets.current_clients(text) == ["Bolt", "Moss Labs", "Fern"]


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
    assert rows["Kite"]["Careers URL"] == "https://kite.example/careers"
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


def test_old_watcher_names_parsed(tmp_path):
    p = tmp_path / "companies.yaml"
    p.write_text("companies:\n  - name: Nova\n    ats: null\n  - name: 'Kite Labs'\n")
    assert sync_targets.old_watcher_names(p) == ["Nova", "Kite Labs"]


def test_feed_still_sends_when_sheet_unreachable(monkeypatch, capsys):
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", "not json")
    monkeypatch.setenv("SHEET_ID", "abc")
    assert st.sheet_target_names() == []
    out = capsys.readouterr().out
    assert "Sheet not reachable" in out and "abc" not in out
