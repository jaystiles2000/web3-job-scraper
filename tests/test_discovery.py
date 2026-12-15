"""Discovery of careers pages (step 2). Fake internet, made-up companies."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bd-watcher"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import discovery as d  # noqa: E402
import sheet as sh  # noqa: E402
from conftest import FakeResponse  # noqa: E402
from fake_sheet import FakeSpreadsheet  # noqa: E402

GH_SEARCH = "https://api.github.com/search/users"


@pytest.fixture
def net(web, monkeypatch):
    monkeypatch.setattr(d, "HOST_DELAY", 0)
    monkeypatch.setattr(d, "GITHUB_SEARCH_DELAY", 0)
    monkeypatch.setattr(d, "render", lambda url: None)
    web.add_json(GH_SEARCH, {"items": []})
    return web


def github_org(web, login, name, blog):
    web.add_json(GH_SEARCH, {"items": [{"login": login}]})
    web.add_json(f"https://api.github.com/orgs/{login}", {"name": name, "blog": blog})


def home(web, url, links, body="Solana DeFi protocol", title="Nova"):
    anchors = "".join(f'<a href="{h}">{t}</a>' for h, t in links)
    filler = "".join(f'<a href="/p{i}">p{i}</a>' for i in range(6))
    web.add_html(url, f"<html><head><title>{title}</title></head><body>{body}{anchors}{filler}</body></html>")


def ashby_board(web, slug, ads, website=""):
    web.add_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                 {"jobs": [{"id": str(i), "title": "x", "descriptionPlain": a} for i, a in enumerate(ads)]})
    web.add_html(f"https://jobs.ashbyhq.com/{slug}",
                 f'<script>{{"organization":{{"name":"{slug}"}},"publicWebsite":"{website}"}}</script>')


def lever_board(web, slug, ads):
    web.add_json(f"https://api.lever.co/v0/postings/{slug}?mode=json",
                 [{"descriptionPlain": a} for a in ads])


def test_careers_link_on_github_website_is_high(net):
    github_org(net, "nova-labs", "Nova Labs", "nova.xyz")
    home(net, "https://nova.xyz", [("https://jobs.ashbyhq.com/nova", "Careers")])
    f = d.discover("Nova Labs")
    assert (f.website, f.website_how) == ("https://nova.xyz", "GitHub")
    assert (f.careers_url, f.platform, f.how_read) == ("https://jobs.ashbyhq.com/nova", "Ashby", "API")
    assert (f.confidence, f.status) == ("high", d.WATCHING)


def test_embedded_greenhouse_on_own_careers_page(net):
    home(net, "https://kite.fi", [("/careers", "Join us")])
    net.add_html("https://kite.fi/careers",
                 '<iframe src="https://boards.greenhouse.io/embed/job_board?for=kitefi"></iframe>' + "<a>x</a>" * 6)
    f = d.discover("Kite", known_website="https://kite.fi")
    assert (f.careers_url, f.platform, f.confidence) == ("https://job-boards.greenhouse.io/kitefi", "Greenhouse", "high")


def test_board_found_by_name_and_ads_is_medium(net):
    lever_board(net, "quill", ["Quill is building on Solana.", "At Quill we ship DeFi.", "Office admin."])
    f = d.discover("Quill")
    assert f.website == "" and (f.platform, f.confidence, f.status) == ("Lever", "medium", d.WATCHING)
    assert "2 of 3 ads name the company, 2 mention crypto" in ". ".join(f.evidence)


def test_same_name_board_without_crypto_is_flagged_not_guessed(net):
    # Like a cloud host with the same name: ads name the company but nothing crypto.
    ashby_board(net, "glint", ["Glint is the cloud for apps.", "Join Glint's infra team."])
    f = d.discover("Glint Network")
    assert (f.confidence, f.status) == ("uncertain", d.NEEDS_JAY)
    assert f.careers_url == "https://jobs.ashbyhq.com/glint"       # shown for Jay to check


def test_board_with_another_companys_website_is_uncertain(net):
    github_org(net, "vexo", "Vexo", "https://vexo.markets")
    home(net, "https://vexo.markets", [])
    ashby_board(net, "vexo", ["Vexo crypto perps on Solana."] * 3, website="https://vexo.tech")
    f = d.discover("Vexo")
    assert f.confidence == "uncertain" and "vexo.tech" in ". ".join(f.evidence)


def test_bot_check_is_never_bypassed(net):
    github_org(net, "wall", "Wall", "https://wall.xyz")
    net.pages["https://wall.xyz"] = FakeResponse("https://wall.xyz", text="<title>Just a moment...</title>", status=403)
    f = d.discover("Wall")
    assert f.status == d.BLOCKED and "never bypassed" in ". ".join(f.evidence)


def test_blocked_careers_page_falls_back_to_verified_board(net):
    github_org(net, "tide", "Tide", "https://tide.so")
    home(net, "https://tide.so", [("/careers", "Careers")])
    net.pages["https://tide.so/careers"] = FakeResponse("https://tide.so/careers", text="captcha", status=403)
    ashby_board(net, "tide", ["Tide builds Solana apps."] * 2, website="https://tide.so")
    f = d.discover("Tide")
    assert (f.platform, f.confidence, f.status) == ("Ashby", "high", d.WATCHING)
    assert any("captcha" in e or "bot check" in e for e in f.evidence)


def test_wellfound_is_blocked(net):
    github_org(net, "reef", "Reef", "https://reef.fi")
    home(net, "https://reef.fi", [("https://wellfound.com/company/reef/jobs", "Jobs")])
    f = d.discover("Reef")
    assert (f.platform, f.status) == ("Wellfound", d.BLOCKED)


def test_no_careers_page_and_no_website(net):
    github_org(net, "calm", "Calm", "https://calm.fi")
    home(net, "https://calm.fi", [])
    assert d.discover("Calm").status == d.NO_PAGE
    assert d.discover("Nobody Here").status == d.NO_SITE


def test_guessed_website_needs_solana(net):
    home(net, "https://orbit.xyz", [("https://jobs.lever.co/orbit", "Careers")],
         body="Orbit, the crypto wallet", title="Orbit")
    f = d.discover("Orbit")
    assert f.website_how == "guessed" and (f.confidence, f.status) == ("uncertain", d.NEEDS_JAY)


def test_parked_domain_is_not_a_website(net):
    net.add_html("https://fern.com", "<title>Fern</title> This domain is for sale. crypto")
    site, _ = d.website_by_guessing("Fern")
    assert site == ""


@pytest.mark.parametrize("text,expected", [
    ('src="https://boards.greenhouse.io/embed/job_board/js?for=acme"', ("Greenhouse", "acme")),
    ("https://jobs.eu.lever.co/acme-labs/123", ("Lever", "acme-labs")),
    ("https://acme.teamtailor.com/jobs", ("Teamtailor", "acme")),
    ("https://acme.notion.site/Careers-abc123", ("Notion", "acme.notion.site/Careers-abc123")),
    ("https://apply.workable.com/acme/", ("Workable", "acme")),
    ("https://jobs.ashbyhq.com/embed", ("", "")),
])
def test_detect_ats(text, expected):
    assert d.detect_ats(text) == expected


def test_due_rules():
    t = "2026-12-15"
    assert d.due({"Status": ""}, t)
    assert not d.due({"Status": "off"}, t)
    assert not d.due({"Status": "watching"}, t)
    assert not d.due({"Status": "no careers page", "Last checked": "2026-12-01"}, t)
    assert d.due({"Status": "no careers page", "Last checked": "2026-11-10"}, t)
    assert d.due({"Status": "blocked", "Last checked": ""}, t)
    assert d.due({"Confidence": "Confirmed by Jay", "Careers URL": "https://x"}, t)
    assert not d.due({"Confidence": "Confirmed by Jay", "Careers URL": "https://x", "Platform": "Lever",
                      "Status": "watching"}, t)
    # Jay's edits count on the next run, not a month later.
    recent = {"Last checked": "2026-12-14"}
    assert d.due({**recent, "Status": "needs Jay", "Confidence": "confirmed by Jay",
                  "Careers URL": "https://x", "Platform": "Lever"}, t)            # he confirmed it
    assert d.due({**recent, "Status": "no careers page", "Careers URL": "https://x"}, t)   # he pasted a page
    assert d.due({**recent, "Status": "website not found", "Website": "https://nova.xyz"}, t)  # he added the site
    assert d.due({**recent, "Status": "", "Confidence": "confirmed by Jay", "Careers URL": "https://x",
                  "Platform": "Lever"}, t)                                         # he cleared Status
    assert not d.due({**recent, "Status": "no careers page", "Website": "https://nova.xyz"}, t)


def test_jays_hand_checks_are_picked_up_and_never_overwritten(net):
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    sh.merge_targets(s, [("target list", ["Wren", "Moss", "Fern"])])
    ws = book.tabs["Targets"]
    header = ws.cells[0]
    def set_row(name, **cols):
        row = next(r for r in ws.cells if r[0] == name)
        for k, v in cols.items():
            row[header.index(k.replace("_", " "))] = v
    # As the finder left them yesterday.
    set_row("Wren", Status="no careers page", Website="https://wren.xyz", Last_checked="2026-12-14")
    set_row("Moss", Status="needs Jay", Careers_URL="https://jobs.lever.co/moss", Platform="Lever",
            Confidence="uncertain", Last_checked="2026-12-14")
    set_row("Fern", Status="website not found", Last_checked="2026-12-14")
    # Jay's checks: a page for Wren, Moss confirmed, a website for Fern.
    set_row("Wren", Careers_URL="https://jobs.lever.co/wren")
    set_row("Moss", Confidence="confirmed by Jay")
    set_row("Fern", Website="https://fern.xyz")
    home(net, "https://fern.xyz", [("https://jobs.lever.co/fern", "Careers")])
    counts, named = d.run(s, "2026-12-15", per_run=10)
    rows = {r["Company"]: r for r in s.targets().records()}
    assert rows["Wren"]["Careers URL"] == "https://jobs.lever.co/wren"
    assert (rows["Wren"]["Status"], rows["Wren"]["Confidence"]) == (d.WATCHING, "confirmed by Jay")
    assert (rows["Moss"]["Status"], rows["Moss"]["Careers URL"]) == (d.WATCHING, "https://jobs.lever.co/moss")
    assert (rows["Fern"]["Status"], rows["Fern"]["Careers URL"]) == (d.WATCHING, "https://jobs.lever.co/fern")
    assert counts[d.WATCHING] == 3
    # A month later, the rechecks leave Jay's pages alone.
    assert d.run(s, "2027-02-01")[0] == {"left for next run": 0}


def test_summary_names_companies_with_no_careers_page():
    text = d.summary({d.NO_PAGE: 2}, {d.NO_PAGE: ["Wren", "Pine & Co"]}, "")
    assert "No careers page found" in text and "Pine &amp; Co, Wren" in text


def test_run_updates_sheet_and_respects_jay(net):
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    sh.merge_targets(s, [("target list", ["Quill", "Kite & Co", "Nobody Here", "Paused"])])
    ws = book.tabs["Targets"]
    header = ws.cells[0]
    kite = next(r for r in ws.cells if r[0] == "Kite & Co")
    kite[header.index("Careers URL")] = "https://jobs.lever.co/kite"
    kite[header.index("Confidence")] = "confirmed by Jay"
    paused = next(r for r in ws.cells if r[0] == "Paused")
    paused[header.index("Status")] = "off"
    lever_board(net, "quill", ["Quill on Solana.", "Quill DeFi."])
    counts, named = d.run(s, "2026-12-15", per_run=10)
    rows = {r["Company"]: r for r in s.targets().records()}
    assert rows["Quill"]["Status"] == d.WATCHING and rows["Quill"]["Confidence"] == "medium"
    assert rows["Kite & Co"]["Careers URL"] == "https://jobs.lever.co/kite"
    assert (rows["Kite & Co"]["Platform"], rows["Kite & Co"]["Status"]) == ("Lever", d.WATCHING)
    assert rows["Kite & Co"]["Confidence"] == "confirmed by Jay"
    assert rows["Nobody Here"]["Status"] == d.NO_SITE
    assert rows["Paused"]["Status"] == "off"
    assert counts == {d.WATCHING: 2, d.NO_SITE: 1, "left for next run": 0}
    text = d.summary(counts, named, "SHEETID")
    assert "Nobody Here" in text and "docs.google.com/spreadsheets/d/SHEETID" in text
    assert "—" not in text and ";" not in text
    # Nothing is due on the next run the same day.
    assert d.run(s, "2026-12-15")[0] == {"left for next run": 0}


def test_run_caps_companies_per_run(net):
    s = sh.Sheet(FakeSpreadsheet())
    sh.merge_targets(s, [("target list", [f"Co {i}" for i in range(5)])])
    counts, _ = d.run(s, "2026-12-15", per_run=2)
    assert counts["left for next run"] == 3


def test_main_logs_counts_only(net, monkeypatch, capsys):
    s = sh.Sheet(FakeSpreadsheet())
    sh.merge_targets(s, [("target list", ["Secret Target Co"])])
    monkeypatch.setattr(sh, "open_sheet", lambda: s)
    monkeypatch.setenv("BD_WATCHER_DRY_RUN", "1")
    d.main()
    out = capsys.readouterr()
    assert "Secret Target Co" not in out.out + out.err


def test_github_org_with_non_crypto_site_is_ignored(net):
    github_org(net, "tolva", "Tolva", "https://tolva.dev")
    home(net, "https://tolva.dev", [("https://jobs.lever.co/tolva", "Careers")],
         body="A web framework for Elixir", title="Tolva")
    f = d.discover("Tolva")
    assert f.website_how != "GitHub" and "isn't about crypto" in ". ".join(f.evidence)
    assert f.careers_url != "https://jobs.lever.co/tolva"


def test_test_run_writes_the_summary_to_the_sheet_and_sends_nothing(monkeypatch, capsys):
    s = sh.Sheet(FakeSpreadsheet())
    monkeypatch.setattr(sh, "open_sheet", lambda: s)
    monkeypatch.setenv("BD_WATCHER_DRY_RUN", "1")
    monkeypatch.setenv("SHEET_ID", "abc")
    monkeypatch.setattr(d, "run", lambda sheet: ({d.WATCHING: 1, d.NEEDS_JAY: 1, "left for next run": 3},
                                                 {d.WATCHING: ["Kite"], d.NEEDS_JAY: ["Nova & Co"]}))
    import send_telegram
    monkeypatch.setattr(send_telegram, "send_chunked", lambda *a: pytest.fail("a test run must not send"))
    s.write_test_run(["old message"], fresh=True)
    d.main()
    rows = s.test_run().records()
    assert len(rows) == 1                                   # the last test run is cleared first
    message = rows[0]["Message"]
    assert "Need you" in message and "Nova & Co" in message and "<b>" not in message
    out = capsys.readouterr().out
    assert "Test run tab" in out and "Nova" not in out
