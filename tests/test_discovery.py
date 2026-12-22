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


def _news(counts: dict) -> dict:
    """The run's counts without the total watched, which every run reports."""
    return {k: v for k, v in counts.items() if k != d.WATCHED_IN_ALL}


@pytest.fixture
def net(web, monkeypatch):
    monkeypatch.setattr(d, "HOST_DELAY", 0)
    monkeypatch.setattr(d, "GITHUB_SEARCH_DELAY", 0)
    monkeypatch.setattr(d, "render", lambda url: None)
    monkeypatch.setattr(d, "BOARD_DELAY", 0)
    monkeypatch.setattr(d, "board_index", lambda: ([], 0))     # no job boards unless a test adds some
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
    assert counts[d.NEWLY_WATCHED] == 3
    # A month later, the rechecks leave Jay's pages alone.
    assert _news(d.run(s, "2027-02-01")[0]) == {"left for next run": 0}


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
    # Jay, 22 Dec 2026: newly watched rows, plus how many are watched in all.
    assert counts == {d.NEWLY_WATCHED: 2, d.NO_SITE: 1, "left for next run": 0, d.WATCHED_IN_ALL: 2}
    assert d.summary(counts, {}, "").splitlines()[1] == "2 newly watched this run, 1 website not found, 2 watched in all"
    text = d.summary(counts, named, "SHEETID")
    assert "Nobody Here" in text and "docs.google.com/spreadsheets/d/SHEETID" in text
    assert "—" not in text and ";" not in text
    # Nothing is due on the next run the same day.
    assert _news(d.run(s, "2026-12-15")[0]) == {"left for next run": 0}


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
                                                 {d.WATCHING: ["Kite"], f"{d.NEEDS_JAY}: other": ["Nova & Co"]}))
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


# ---------------------------------------------------------------------------
# The job boards the feed reads (Jay, 15 and 16 Dec 2026)
# ---------------------------------------------------------------------------

SOL = "https://jobs.solana.com"
VC = "https://jobs.examplevc.com"
BOARD_INDEX = d.board_index         # the real one: the net fixture swaps in an empty one


def company(org, name, site, roles):
    return {"id": org, "name": name, "domain": site, "active_jobs_count": roles, "slug": name.lower()}


def ad(org, name, job_id, url, title="Rust Engineer"):
    return {"id": job_id, "title": title, "slug": "role", "url": url,
            "organization": {"id": org, "slug": name.lower(), "name": name}}


def listing(board, org, name, site, roles, origin=SOL):
    return d.BoardCompany(board, origin, "858", org, name, site, roles)


def test_board_index_reads_every_page_and_counts_unreadable_boards(net):
    companies = [company(100 + i, f"Co {i}", f"co{i}.xyz", i % 3) for i in range(15)]
    net.getro_board(SOL, "858", companies)
    index, failed = BOARD_INDEX([("solana", "SolanaJobs", f"{SOL}/jobs"),
                                 ("nobody", "Nobody", "https://jobs.nobody.xyz/jobs")])
    assert failed == 1                                          # the second board has no page
    assert len(index) == 15 and {c.board for c in index} == {"jobs.solana.com"}
    assert [b["page"] for u, b in net.posted if u.endswith("/companies")] == [0, 1]
    assert index[0].org_id == 100 and index[2].jobs == 2 and index[3].domain == "co3.xyz"


def test_board_match_rules():
    index = [listing("jobs.solana.com", 1, "Nova Labs", "nova.xyz", 3),
             listing("jobs.examplevc.com", 2, "Nova Labs", "", 9, VC),
             listing("jobs.solana.com", 3, "Pine", "", 1),
             listing("jobs.examplevc.com", 4, "Pine", "", 7, VC),
             listing("jobs.solana.com", 5, "Fern", "fern-other.com", 4),
             listing("jobs.solana.com", 6, "Moss", "moss.io", 0)]
    c, conf = d.board_match("Nova Labs", "https://www.nova.xyz", index)
    assert (c.org_id, conf) == (1, "high")                      # same website wins over a bigger name match
    c, conf = d.board_match("Pine", "", index)
    assert (c.org_id, conf) == (3, d.CHECK)                     # name alone, jobs.solana.com first
    assert d.board_match("Fern", "https://fern.xyz", index) == (None, "")     # same name, other website
    c, conf = d.board_match("Pine", "https://pine.github.io", index)
    assert conf == d.CHECK                                      # a shared host isn't a website
    assert d.board_match("Moss", "https://moss.io", index) == (None, "")      # no open roles
    assert d.board_match("Nova", "", index) == (None, "")       # "Nova" is not "Nova Labs"
    assert d.board_match("Pine", "", index, by_name=False) == (None, "")


def test_solana_website_is_taken_by_exact_name_only():
    index = [listing("jobs.solana.com", 6, "Moss", "moss.io", 0),
             listing("jobs.examplevc.com", 7, "Wren", "wren.xyz", 3, VC),
             listing("jobs.solana.com", 8, "Pine Labs", "pinelabs.fi", 2)]
    assert d.solana_website("Moss", index) == "https://moss.io"        # no open roles is fine here
    assert d.solana_website("Wren", index) == ""                       # only jobs.solana.com
    assert d.solana_website("Pine", index) == ""                       # not the same name


def test_board_source_prefers_the_companys_own_feed_unless_it_has_two(net):
    nova = listing("jobs.solana.com", 1, "Nova", "nova.xyz", 3)
    one = [ad(1, "Nova", i, f"https://jobs.ashbyhq.com/nova/{i}") for i in range(3)]
    assert d.board_source(nova, one)[:3] == ("https://jobs.ashbyhq.com/nova", "Ashby", "API")
    two = one[:2] + [ad(1, "Nova", 9, "https://jobs.lever.co/nova-old/9")]
    url, platform, how, evidence = d.board_source(nova, two)
    assert (url, platform, how) == ("https://jobs.solana.com/jobs?organization.id=1", "Getro board", "Getro board")
    assert "2 different job boards" in evidence
    own_site = [ad(1, "Nova", i, f"https://nova.xyz/jobs/{i}") for i in range(3)]
    assert d.board_source(nova, own_site)[1] == "Getro board"


def test_slugs_try_the_full_name_first():
    assert d.slug_candidates("Nova Labs") == ["novalabs", "nova-labs", "nova"]
    assert d.slug_candidates("Kite Inc") == ["kite"]


@pytest.mark.parametrize("evidence, reason", [
    ("discovery failed (Timeout)", "the finder hit an error"),
    ("The careers page you confirmed has gone. Please check it.", "the careers page you confirmed has gone"),
    ("Lever board 'kite'. board's website is kiteapp.com. but the company's website is kite.xyz",
     "the job board's own website is a different site"),
    ("Ashby board 'moss'. 0 of 3 ads name the company, 1 mention crypto", "few of the job board's ads name the company"),
    ("website moss.io (from guessed). careers link on moss.io. website guessed from the name and doesn't "
     "mention Solana", "website guessed from the name, and it doesn't mention Solana"),
    ("something else", "other"),
])
def test_needs_jay_reasons(evidence, reason):
    assert d.needs_jay_reason(evidence) == reason
    labelled = d.label_needs_jay(evidence)
    assert labelled.startswith(f"Needs you: {reason}.") and d.label_needs_jay(labelled) == labelled
    assert d.needs_jay_reason(labelled) == reason
    assert len(d.label_needs_jay("x" * 500)) <= 400


def _sheet_with(today, **rows):
    """A Sheet whose Targets rows are as an earlier run left them."""
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    sh.merge_targets(s, [("target list", list(rows))])
    ws = book.tabs["Targets"]
    header = ws.cells[0]
    for name, cols in rows.items():
        cells = next(r for r in ws.cells if r[0] == name)
        for k, v in {"Last checked": today, **cols}.items():
            cells[header.index(k)] = v
    return s


def _board_sheet(today="2026-12-16"):
    return _sheet_with(today,
          **{"Nova Labs": {"Status": "no careers page", "Website": "https://nova.xyz"},
             "Pine": {"Status": "website not found"},
             "Moss": {"Status": "blocked", "Website": "https://moss.io", "Careers URL": "https://moss.io/careers",
                      "Evidence": "careers page has a bot check or CAPTCHA"},
             "Kite": {"Status": "needs Jay", "Website": "https://kite.xyz", "Careers URL": "https://jobs.lever.co/kite",
                      "Platform": "Lever", "How read": "API", "Confidence": "uncertain",
                      "Evidence": "Lever board 'kite'. board's website is kiteapp.com. but the company's website is kite.xyz"},
             "Quill": {"Status": "needs Jay", "Evidence": "discovery failed (Timeout)"},
             "Fern": {"Status": "no careers page", "Website": "https://fern.xyz"},
             "Wren": {"Status": "no careers page", "Website": "https://wren.xyz", "Confidence": "confirmed by Jay"}})


BOARD_COMPANIES = [company(1, "Nova Labs", "nova.xyz", 3), company(2, "Pine", "pine.fi", 2),
                   company(3, "Moss", "moss.io", 1), company(4, "Kite", "kite.xyz", 2),
                   company(5, "Wren", "wren.xyz", 4)]
BOARD_ADS = {1: [ad(1, "Nova Labs", i, f"https://jobs.ashbyhq.com/nova/{i}") for i in range(3)],
             2: [ad(2, "Pine", 20, "https://jobs.lever.co/pine/20"), ad(2, "Pine", 21, "https://jobs.ashbyhq.com/pine/21")],
             3: [ad(3, "Moss", 30, "https://moss.io/careers/30")],
             4: [ad(4, "Kite", 40, "https://kite.xyz/jobs/40"), ad(4, "Kite", 41, "https://kite.xyz/jobs/41")],
             5: [ad(5, "Wren", 50, "https://jobs.ashbyhq.com/wren/50")]}


def _with_boards(net, monkeypatch, failed=0):
    net.getro_board(SOL, "858", BOARD_COMPANIES, BOARD_ADS)
    calls = []

    def index():
        calls.append(1)
        found, bad = BOARD_INDEX([("solana", "SolanaJobs", f"{SOL}/jobs")])
        return found, bad + failed
    monkeypatch.setattr(d, "board_index", index)
    return calls


def test_rows_the_finder_couldnt_settle_are_looked_up_on_the_boards(net, monkeypatch):
    s = _board_sheet()
    calls = _with_boards(net, monkeypatch)
    counts, named = d.run(s, "2026-12-16")
    rows = {r["Company"]: r for r in s.targets().records()}
    nova, pine, moss, kite = rows["Nova Labs"], rows["Pine"], rows["Moss"], rows["Kite"]
    assert (nova["Status"], nova["Careers URL"], nova["How read"], nova["Confidence"]) == \
        (d.WATCHING, "https://jobs.ashbyhq.com/nova", "API", "high")
    assert "Listed on jobs.solana.com with 3 open roles" in nova["Evidence"]
    # No website: taken from jobs.solana.com by exact name, so it's "check".
    assert (pine["Website"], pine["Status"], pine["Confidence"]) == ("https://pine.fi", d.WATCHING, d.CHECK)
    assert (pine["Careers URL"], pine["How read"]) == ("https://jobs.solana.com/jobs?organization.id=2", "Getro board")
    assert "name alone" in pine["Evidence"] and "2 different job boards" in pine["Evidence"]
    # A bot check: read from the board instead, its own page kept in Evidence.
    assert (moss["Status"], moss["Careers URL"]) == (d.WATCHING, "https://jobs.solana.com/jobs?organization.id=3")
    assert "https://moss.io/careers" in moss["Evidence"] and "bot check" in moss["Evidence"]
    # Needed Jay, but the board's listing has the same website: settled.
    assert (kite["Status"], kite["Confidence"]) == (d.WATCHING, "high")
    assert "Earlier guess was https://jobs.lever.co/kite" in kite["Evidence"]
    # Still needs Jay, now with the reason first. Not on a board.
    assert rows["Quill"]["Status"] == d.NEEDS_JAY
    assert rows["Quill"]["Evidence"].startswith("Needs you: the finder hit an error.")
    assert rows["Fern"]["Evidence"].endswith("Not on the job boards the feed reads")
    # A row Jay confirmed is never looked up.
    assert (rows["Wren"]["Status"], rows["Wren"]["Careers URL"]) == ("no careers page", "")
    assert named[d.ON_A_BOARD] == ["Nova Labs", "Moss", "Kite"] and named[d.ON_A_BOARD_CHECK] == ["Pine"]
    assert named[f"{d.NEEDS_JAY}: the finder hit an error"] == ["Quill"]
    assert _news(counts) == {"found on a job board": 3, "found on a job board by name only": 1,
                             "earlier needs Jay rows sorted by reason": 1, "left for next run": 0}
    text = d.summary(counts, named, "")
    assert "Found on a job board by name alone" in text and "<i>The finder hit an error:</i> Quill" in text
    assert "—" not in text and ";" not in text
    # Every row has been looked up, so the next run doesn't read the boards again.
    assert _news(d.run(s, "2026-12-16")[0]) == {"left for next run": 0} and len(calls) == 1


def test_unreadable_boards_leave_rows_to_try_again(net, monkeypatch):
    s = _board_sheet()
    calls = _with_boards(net, monkeypatch, failed=1)
    counts, _ = d.run(s, "2026-12-16")
    rows = {r["Company"]: r for r in s.targets().records()}
    assert counts["job boards unreadable"] == 1 and counts["found on a job board"] == 3
    assert rows["Fern"]["Evidence"] == ""                      # not marked, so tried again
    assert rows["Quill"]["Evidence"].startswith("Needs you: ")  # the reason goes on either way
    counts, named = d.run(s, "2026-12-16")
    assert len(calls) == 2
    # Tried again, but nothing changed, so Jay isn't sent the same list again.
    assert _news(counts) == {"job boards unreadable": 1, "left for next run": 0}
    assert not any(k.startswith(d.NEEDS_JAY) for k in named)


def test_a_company_listed_twice_is_looked_at_once_and_the_copy_labelled_once(net, monkeypatch):
    s = _sheet_with("2026-12-16", Fern={"Status": "no careers page", "Website": "https://fern.xyz",
                                        "Evidence": "Not on the job boards the feed reads"})
    tab = s.targets()
    tab.append([{"Company": "fern", "Source": "Jay"}, {"Company": "Fernwood", "Source": "Jay"}])
    looked_at = []
    monkeypatch.setattr(d, "discover", lambda company, *a, **k: looked_at.append(company) or d.Finding())
    counts, named = d.run(s, "2026-12-16")
    rows = s.targets().records()
    assert [r["Company"] for r in rows] == ["Fern", "fern", "Fernwood"]
    assert looked_at == ["Fernwood"]                   # a different company, so looked at
    assert rows[0]["Status"] == "no careers page"     # the first row isn't overwritten by the copy
    assert rows[1]["Evidence"].startswith("Listed twice") and rows[2]["Evidence"] != rows[1]["Evidence"]
    assert named[d.LISTED_TWICE] == ["fern"] and counts["rows listed twice"] == 1
    assert "Listed twice on the Targets tab" in d.summary(counts, named, "")
    # Next run: already labelled, so not listed again.
    counts, named = d.run(s, "2026-12-16")
    assert d.LISTED_TWICE not in named and "rows listed twice" not in counts


def test_rows_mixed_up_by_similar_names_are_looked_at_again_once(net, monkeypatch):
    # Before the fix, Nova Foundation's results went into the Nova Labs row.
    s = _sheet_with("2026-12-16", **{"Nova Labs": {"Status": "watching", "Confidence": "high",
                                                   "Careers URL": "https://jobs.lever.co/nova"}})
    s.targets().append([{"Company": "Nova Foundation", "Source": "Jay"}])
    found = {"Nova Labs": "https://jobs.ashbyhq.com/nova-labs", "Nova Foundation": "https://jobs.lever.co/nova"}

    def discover(company, *a, **k):
        f = d.Finding()
        f.careers_url, f.platform, f.how_read, f.confidence, f.status = found[company], "x", "API", "high", d.WATCHING
        return f
    monkeypatch.setattr(d, "discover", discover)
    counts, _ = d.run(s, "2026-12-16")
    rows = {r["Company"]: r["Careers URL"] for r in s.targets().records()}
    assert rows == found and counts["rows looked at again after a name mix-up"] == 1
    counts, _ = d.run(s, "2026-12-16")
    assert _news(counts) == {"left for next run": 0}


def test_unreadable_boards_alone_send_no_message(monkeypatch):
    s = _board_sheet()
    monkeypatch.setattr(d, "run", lambda sheet: ({"job boards unreadable": 7, "left for next run": 0}, {}))
    monkeypatch.setattr(sh, "open_sheet", lambda: s)
    monkeypatch.delenv("BD_WATCHER_DRY_RUN", raising=False)
    monkeypatch.setenv("TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "c")
    import send_telegram
    monkeypatch.setattr(send_telegram, "send_chunked", lambda *a: pytest.fail("nothing new, so nothing sent"))
    assert d.main() == 0


def test_website_from_jobs_solana_com_without_roles_is_checked(net, monkeypatch):
    s = _sheet_with("2026-12-16", Glow={"Status": "website not found"})
    net.getro_board(SOL, "858", [company(9, "Glow", "glow.xyz", 0)])
    monkeypatch.setattr(d, "board_index", lambda: BOARD_INDEX([("solana", "SolanaJobs", f"{SOL}/jobs")]))
    home(net, "https://glow.xyz", [("https://jobs.lever.co/glow", "Careers")])
    counts, named = d.run(s, "2026-12-16")
    glow = s.targets().records()[0]
    assert (glow["Website"], glow["Careers URL"]) == ("https://glow.xyz", "https://jobs.lever.co/glow")
    assert (glow["Status"], glow["Confidence"]) == (d.WATCHING, d.CHECK)
    assert "jobs.solana.com, same name" in glow["Evidence"]
    assert named[d.SITE_FROM_BOARD] == ["Glow"]


def _watched(today, **rows):
    return _sheet_with(today, **{n: {"Status": "watching", "Confidence": "high", **c} for n, c in rows.items()})


def test_watched_companies_move_to_a_board_only_when_it_has_more(net, monkeypatch):
    s = _watched("2026-12-16",
             **{"Nova Labs": {"Website": "https://nova.xyz", "Careers URL": "https://jobs.ashbyhq.com/nova",
                              "Platform": "Ashby", "How read": "API"},
                "Pine": {"Website": "https://pine.fi", "Careers URL": "https://jobs.lever.co/pine",
                         "Platform": "Lever", "How read": "API"},
                "Kite": {"Website": "https://kite.xyz", "Careers URL": "https://kite.xyz/jobs",
                         "Platform": "Custom", "How read": "page + Claude"},
                "Wren": {"Website": "https://wren.xyz", "Careers URL": "https://jobs.lever.co/wren-old",
                         "Platform": "Lever", "How read": "API", "Confidence": "confirmed by Jay"}})
    _with_boards(net, monkeypatch)
    counts, named = d.run(s, "2026-12-16")
    rows = {r["Company"]: r for r in s.targets().records()}
    # Ads only on the board already watched: unchanged, just marked as checked.
    assert rows["Nova Labs"]["Careers URL"] == "https://jobs.ashbyhq.com/nova"
    assert rows["Nova Labs"]["Evidence"].endswith("Checked against the job boards")
    # Ads on two boards: the board's listing has them all.
    assert rows["Pine"]["Careers URL"] == "https://jobs.solana.com/jobs?organization.id=2"
    assert "misses roles" in rows["Pine"]["Evidence"]
    # Waiting for the Claude step: read from the board now, for free.
    assert (rows["Kite"]["Careers URL"], rows["Kite"]["How read"]) == \
        ("https://jobs.solana.com/jobs?organization.id=4", "Getro board")
    assert "needs the Claude step" in rows["Kite"]["Evidence"] and "https://kite.xyz/jobs" in rows["Kite"]["Evidence"]
    # Jay's confirmed page is never moved.
    assert rows["Wren"]["Careers URL"] == "https://jobs.lever.co/wren-old"
    assert named[d.MOVED_TO_BOARD] == ["Pine", "Kite"] and counts["now read from a job board"] == 2


def test_lookup_kinds():
    base = {"Company": "Nova", "Careers URL": "", "Evidence": ""}
    assert d._lookup({**base, "Status": "no careers page"}) == d.NO_PAGE
    assert d._lookup({**base, "Status": "no careers page", "Careers URL": "https://x"}) == ""   # Jay's own page
    assert d._lookup({**base, "Status": "needs Jay"}) == d.NEEDS_JAY
    assert d._lookup({**base, "Status": "blocked", "Careers URL": "https://x"}) == d.BLOCKED
    assert d._lookup({**base, "Status": "watching", "Careers URL": "https://x", "How read": "RSS",
                      "Platform": "Teamtailor"}) == ""
    assert d._lookup({**base, "Status": "watching", "Careers URL": "https://x", "Platform": "Ashby"}) == d.WATCHING
    assert d._lookup({**base, "Status": "off"}) == ""
    assert d._lookup({**base, "Status": "needs Jay", "Confidence": "Confirmed by Jay"}) == ""
    assert d._lookup({**base, "Status": "no careers page", "Evidence": "x. Not on the job boards the feed reads"}) == ""


def test_getro_boards_list_matches_the_feeds_boards():
    import re as _re
    src = (ROOT / "web3_job_scraper.py").read_text()
    calls = set(_re.findall(r'return _getro\("([^"]+)",\s*"([^"]+)",\s*"([^"]+)"\)', src))
    assert calls and set(d.w.GETRO_BOARDS) == calls
    assert d.w.GETRO_BOARDS[0][2] == "https://jobs.solana.com/jobs"
