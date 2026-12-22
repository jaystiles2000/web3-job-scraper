"""Jay's fixes of 22 Dec 2026: the company comes from the job itself, pages
that aren't jobs are skipped, the Blocked tab, and one copy per role.
Fake internet, fake Sheet, made-up companies."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bd-watcher"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import discovery as d  # noqa: E402
import readers as r  # noqa: E402
import sheet as sh  # noqa: E402
import watch  # noqa: E402
import web3_job_scraper as w  # noqa: E402
from conftest import job  # noqa: E402
from fake_sheet import FakeSpreadsheet  # noqa: E402

TODAY = "2026-12-22"
BOARD = "jobs.someboard.test"
OTHER_BOARD = "https://jobs.otherboard.test"
CONFIG = {"cooldown_days": 7, "max_ats_failure_ratio": 0.9,
          "lanes": {"engineering": ["rust", "engineer"]}, "instant_lanes": ["engineering"],
          "digest_lanes": ["other"], "angles": {}, "prefix_instant": "BD TRIGGER",
          "prefix_digest": "BD DIGEST", "prefix_warning": "BD watcher warning"}


# ---------------------------------------------------------------------------
# 1. The company comes from the job
# ---------------------------------------------------------------------------

def _getro(company, title, apply_url):
    return {"title": title, "company": company, "url": f"https://{BOARD}/companies/x/jobs/1",
            "apply_url": apply_url, "org_name": company, "source": "Some Board"}


def test_a_board_entry_holding_several_companies_takes_each_apply_links_company():
    jobs = [_getro("Orbit", "Streaming Engineering Lead", f"{OTHER_BOARD}/companies/nova-labs/jobs/77-lead"),
            _getro("Orbit", "Junior Data Engineer", "https://jobs.ashbyhq.com/kite-dao/0b6a7c1e-1111-4a2b-9c3d-000000000001"),
            _getro("Orbit", "Language Lead", "https://apply.quill.ai/jobs/5")]
    assert w.fix_getro_employers(jobs, BOARD) == 3
    assert [j["company"] for j in jobs] == ["Nova Labs", "Kite DAO", "Quill"]
    assert jobs[0]["_board_company"] == "Orbit" and jobs[0]["org_name"] == "Nova Labs"


def test_a_companys_own_entry_keeps_its_name():
    jobs = [_getro("Nova", "Rust Engineer", "https://jobs.ashbyhq.com/nova-labs/0b6a7c1e-1111-4a2b-9c3d-000000000002"),
            _getro("Kite", "Solana Engineer", "https://kite.xyz/careers/4")]
    assert w.fix_getro_employers(jobs, BOARD) == 0
    assert [j["company"] for j in jobs] == ["Nova", "Kite"]


def test_spellings_of_one_company_count_as_one():
    assert w.same_company("Kite DAO", "kite-dao") and w.same_company("Nova", "Nova Foundation")
    assert not w.same_company("Nova", "Kite")
    assert w.employer_from_link("https://jobs.lever.co/wren/0b6a7c1e-1111-4a2b-9c3d-000000000004") == "Wren"
    assert w.employer_from_link(f"https://{BOARD}/companies/wren/jobs/1", BOARD) == ""   # the same board


def test_the_title_glued_to_the_company_comes_off():
    assert w.company_from_slug("nova-senior-rust-engineer", "Senior Rust Engineer") == "Nova"
    assert w.company_from_slug("senior-rust-engineer-kite-labs", "Senior Rust Engineer") == "Kite Labs"
    assert w.company_from_slug("backend-engineer", "Backend Engineer") == ""
    one = {"title": "Senior Rust Engineer", "company": "Nova Senior Rust Engineer"}
    w.untangle_company(one)
    assert one["company"] == "Nova"


def test_old_seen_ids_with_the_wrong_name_still_count(web, tmp_path, monkeypatch):
    """A role sent under the board's wrong name is not sent again."""
    role = _getro("Orbit", "Rust Engineer", "https://jobs.ashbyhq.com/nova/0b6a7c1e-1111-4a2b-9c3d-000000000003")
    role["_board_company"], role["company"] = "Orbit", "Nova"
    role["_jid"] = w.make_seen_id(role["title"], "Nova", "")
    role["_alt_jids"] = [w.make_seen_id(role["title"], "Orbit", "")]
    seen = {w.make_seen_id("Rust Engineer", "Orbit", ""): "2026-12-19"}
    assert w.jay_select([role], seen, {}, {}, TODAY) == []


def test_renamed_board_keeps_roles_sent_under_its_old_name():
    assert w.FORMER_NAMES  # at least one board renamed after roles were sent
    new, old = next(iter(w.FORMER_NAMES.items()))
    assert old and new not in old


# ---------------------------------------------------------------------------
# The watcher: other companies' roles, job boards and blog feeds
# ---------------------------------------------------------------------------

def _row(company, url, how="API", platform="Ashby", confidence="high"):
    return {"Company": company, "Careers URL": url, "How read": how, "Platform": platform,
            "Confidence": confidence, "Status": "watching"}


def _sheet(rows):
    s = sh.Sheet(FakeSpreadsheet())
    s.targets().append(rows)
    return s


def _reader(monkeypatch, pages):
    monkeypatch.setattr(watch, "matches_jay", lambda company, j: "rust" in j["title"].lower())
    monkeypatch.setattr(watch, "feed_sent", lambda: set())
    monkeypatch.setattr(r, "read_row", lambda rw: pages[rw["Company"]]())


def _jobs(*specs):
    return [{"title": t, "url": f"https://x/{i}", "posted_at": "", "location": "", "external_id": str(i),
             **({"employer": e} if e else {})} for i, (t, e) in enumerate(specs)]


def test_a_page_of_other_companies_roles_is_dropped_and_never_suggested_again(monkeypatch):
    s = _sheet([_row("Wren", "https://wren.xyz/careers", how="JSON in page", platform="Custom")])
    roles = _jobs(("Rust Engineer", "Nova"), ("Rust Developer", "Kite"), ("Senior Rust Engineer", "Quill"),
                  ("Rust Lead", "Wren"))
    _reader(monkeypatch, {"Wren": lambda: r.Result(r.READ, roles)})
    counts, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    assert counts["careers pages dropped (other companies' roles)"] == 1
    # No alert for the other companies' roles, just one note naming the page's company.
    assert len(msgs) == 1 and "careers pages dropped" in msgs[0] and "Wren: it lists other companies" in msgs[0]
    assert "Rust Developer" not in msgs[0]
    row = s.targets().records()[0]
    assert (row["Careers URL"], row["Status"]) == ("", "")
    assert row[sh.REJECTED_COL] == "https://wren.xyz/careers"
    assert "other companies' roles" in row["Evidence"]
    assert d.is_rejected("https://www.wren.xyz/careers/", d.rejected_pages(row))


def test_a_few_other_companies_roles_are_skipped_not_alerted(monkeypatch):
    s = _sheet([_row("Wren", "https://jobs.ashbyhq.com/wren")])
    pages = {"Wren": lambda: r.Result(r.READ, _jobs(("Rust Engineer", "Wren"), ("Office Manager", "")))}
    _reader(monkeypatch, pages)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)          # first read is silent
    pages["Wren"] = lambda: r.Result(r.READ, _jobs(("Rust Engineer", "Wren"), ("Office Manager", ""),
                                                    ("Rust Developer", "Nova"), ("Senior Rust Engineer", "Wren")))
    counts, msgs = watch.run(s, CONFIG, "2026-12-23", weekend=False, dry=False)
    assert counts["roles at other companies skipped"] == 1
    assert len(msgs) == 1 and "Senior Rust Engineer" in msgs[0] and "Rust Developer" not in msgs[0]


def test_a_page_naming_one_other_employer_on_every_role_is_still_the_companys():
    """Its own careers page, perhaps under another name, is kept."""
    own, other = watch.split_by_employer("Wren", "https://wren.xyz/careers",
                                         _jobs(("Rust Engineer", "Wren Labs Inc"), ("Designer", "Wren Labs Inc")))
    assert len(own) == 2 and other == []
    own, other = watch.split_by_employer("Wren", "https://cryptojobslist.com/companies/wren",
                                         _jobs(("Rust Engineer", "Nova"), ("Designer", "Nova")))
    assert own == [] and len(other) == 2


def test_a_blog_feed_is_not_read_as_jobs(net_rss):
    posts = "".join(f"<item><title>Research note {i}</title><link>https://wren.xyz/blog/note-{i}</link></item>"
                    for i in range(4))
    net_rss.add_html("https://wren.xyz/careers", '<html><head><link type="application/rss+xml" '
                                                 'href="/feed.xml"></head></html>')
    net_rss.add_html("https://wren.xyz/feed.xml", f"<rss><channel>{posts}</channel></rss>")
    res = r.read_row(_row("Wren", "https://wren.xyz/careers", how="RSS", platform="Custom"))
    assert res.status == r.NOT_JOBS and "blog" in res.note


def test_a_job_feed_is_read(net_rss):
    items = "".join(f"<item><title>Rust Engineer {i}</title><link>https://wren.xyz/careers/{i}</link></item>"
                    for i in range(3))
    net_rss.add_html("https://wren.xyz/careers", '<html><head><link type="application/rss+xml" '
                                                 'href="/jobs.rss"></head></html>')
    net_rss.add_html("https://wren.xyz/jobs.rss", f"<rss><channel>{items}</channel></rss>")
    res = r.read_row(_row("Wren", "https://wren.xyz/careers", how="RSS", platform="Custom"))
    assert res.status == r.READ and len(res.jobs) == 3


def test_a_job_boards_feed_is_never_one_companys_jobs():
    res = r.read_row(_row("Wren", "https://cryptojobslist.com/companies/wren", how="RSS", platform="Custom"))
    assert res.status == r.NOT_JOBS


def test_posts_and_menu_links_are_not_jobs():
    jobs = [r._job("Rust Engineer", "https://wren.xyz/careers/1"),
            r._job("Our research on MEV", "https://wren.xyz/research/mev"),
            r._job("Press release", "https://wren.xyz/news/funding")]
    assert [j["title"] for j in r._clean_list(jobs)] == ["Rust Engineer"]


def test_a_dropped_blog_feed_is_reported_once_per_page(monkeypatch):
    s = _sheet([_row("Wren", "https://wren.xyz/careers", how="RSS", platform="Custom")])
    _reader(monkeypatch, {"Wren": lambda: r.Result(r.NOT_JOBS, note="the careers page's feed is a blog")})
    counts, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    assert counts["careers pages dropped (not a list of jobs)"] == 1
    assert msgs == ["<b>BD watcher: careers pages dropped</b>\n"
                    "These pages weren't the company's own list of jobs. Each one is cleared and added to "
                    "Rejected pages, so it isn't suggested again, and the finder looks for the right page "
                    "on its next run.\nWren: the careers page's feed is a blog"]
    row = s.targets().records()[0]
    assert row["Careers URL"] == "" and row[sh.REJECTED_COL] == "https://wren.xyz/careers"
    # The next run reads nothing there (the row has no page now), so nothing is said again.
    _, msgs = watch.run(s, CONFIG, "2026-12-23", weekend=False, dry=False)
    assert msgs == []
    # A test run changes nothing.
    s2 = _sheet([_row("Wren", "https://wren.xyz/careers", how="RSS", platform="Custom")])
    watch.run(s2, CONFIG, TODAY, weekend=False, dry=True)
    assert s2.targets().records()[0]["Careers URL"] == "https://wren.xyz/careers"


@pytest.fixture
def net_rss(web, monkeypatch):
    monkeypatch.setattr(d, "HOST_DELAY", 0)
    monkeypatch.setattr(d, "render", lambda url: None)
    return web


# ---------------------------------------------------------------------------
# The finder remembers pages that were wrong
# ---------------------------------------------------------------------------

def test_a_page_jay_replaced_or_deleted_is_remembered():
    s = _sheet([{"Company": "Nova", "Careers URL": "https://nova.xyz/jobs", "Status": "needs Jay",
                 sh.SUGGESTED_COL: "https://wrong.example/nova"},
                {"Company": "Kite", "Careers URL": "", "Status": "needs Jay",
                 "Evidence": "Needs you: other. Earlier guess"},
                {"Company": "Quill", "Careers URL": "https://jobs.lever.co/quill", "Status": "watching"}])
    rows = s.targets().records()
    counts = d.remember_rejections(s.targets(), rows, TODAY)
    got = {x["Company"]: x for x in s.targets().records()}
    assert got["Nova"][sh.REJECTED_COL] == "https://wrong.example/nova" and got["Nova"][sh.SUGGESTED_COL] == ""
    assert (got["Kite"]["Status"], got["Kite"]["Confidence"]) == (d.NO_PAGE, "")
    assert got["Kite"]["Evidence"].startswith(d.JAY_CHECKED_NO_PAGE)
    assert got["Quill"][sh.SUGGESTED_COL] == "https://jobs.lever.co/quill"   # remembered from now on
    assert counts["rows you cleared, now no careers page"] == 1
    # Nothing new the second time.
    assert not d.remember_rejections(s.targets(), s.targets().records(), TODAY)


def test_the_finder_never_suggests_a_rejected_page(web, monkeypatch):
    monkeypatch.setattr(d, "HOST_DELAY", 0)
    monkeypatch.setattr(d, "GITHUB_SEARCH_DELAY", 0)
    monkeypatch.setattr(d, "render", lambda url: None)
    web.add_html("https://wren.xyz", '<html><body><a href="https://jobs.lever.co/wren">Careers</a>'
                                     + "".join(f'<a href="/p{i}">x</a>' for i in range(30)) + "</body></html>")
    f = d.discover("Wren", "https://wren.xyz", rejected={d.norm_page("https://jobs.lever.co/wren")})
    assert f.careers_url != "https://jobs.lever.co/wren"
    assert any("rejected before" in e for e in f.evidence)


# ---------------------------------------------------------------------------
# 3. The Blocked tab, general applications and intern roles
# ---------------------------------------------------------------------------

def test_the_blocked_tab_is_filled_once_then_jays():
    book = FakeSpreadsheet()
    s = sh.Sheet(book)
    first = s.blocked()
    assert first == [{c: (row.get(c) or "") for c in sh.BLOCKED_COLUMNS} for row in sh.BLOCKED_SEED]
    ws = book.tabs[sh.BLOCKED_TAB]
    del ws.cells[1]                               # Jay deletes the first row
    assert len(s.blocked()) == len(sh.BLOCKED_SEED) - 1


def test_blocked_companies_and_title_starts():
    b = w.Blocklist([{"Company": "Nova Talent", "Title starts with": "", "Why": "an agency"},
                     {"Company": "", "Title starts with": "Language Lead", "Why": "gigs"}])
    assert b.reason("Nova Talent", "Rust Engineer") == "company"
    assert b.reason("Nova Talent Partners", "Rust Engineer") == "company"     # starts with the same words
    assert b.reason("Nova", "Rust Engineer") == ""
    assert b.reason("Supernova Talent", "Rust Engineer") == ""
    assert b.reason("Kite", "Language Lead - Hindi") == "title"
    assert b.reason("Kite", "Senior Language Lead") == ""


def test_the_built_in_list_is_used_without_the_sheet():
    blocks, where = w.load_blocklist(None)
    assert where == "the built-in list" and blocks.titles == ["language lead"]


@pytest.mark.parametrize("title,general,intern", [
    ("Don't See A Perfect Fit?", True, False),
    ("General Application", True, False),
    ("Join our Talent Network", True, False),
    ("Senior Rust Engineer", False, False),
    ("Campus Python Software Engineer (Intern)", False, True),
    ("Summer Internship, Solana", False, True),
    ("International Business Development Lead", False, False),
    ("Internal Audit Manager", False, False),
])
def test_general_applications_and_intern_roles(title, general, intern):
    assert w.is_general_application(title) is general
    assert w.is_intern(title) is intern


def test_jays_feed_never_sends_a_blocked_role(web, monkeypatch):
    monkeypatch.setattr(w, "BLOCKLIST", w.Blocklist([{"Company": "Nova Talent"},
                                                     {"Title starts with": "Language Lead"}]))
    jobs = [job("Solana Engineer", "Nova Talent", "https://jobs.lever.co/novatalent/1", "Direct"),
            job("Language Lead - Hindi (Solana)", "Kite", "https://jobs.lever.co/kite/2", "Direct")]
    report = []
    assert w.jay_select(jobs, {}, {}, {}, TODAY, report=report) == []
    assert all("Blocked tab" in reason for _, reason, _ in report)


def test_the_watcher_skips_blocked_titles(monkeypatch):
    s = _sheet([_row("Wren", "https://jobs.ashbyhq.com/wren")])
    pages = {"Wren": lambda: r.Result(r.READ, _jobs(("Rust Engineer", "")))}
    _reader(monkeypatch, pages)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    pages["Wren"] = lambda: r.Result(r.READ, _jobs(("Rust Engineer", ""), ("Language Lead, Rust docs", ""),
                                                    ("Rust Intern", ""), ("General Application", "")))
    counts, msgs = watch.run(s, CONFIG, "2026-12-23", weekend=False, dry=False)
    assert msgs == [] and counts["roles skipped (blocked, general application or intern)"] == 3


# ---------------------------------------------------------------------------
# 4. One copy per role
# ---------------------------------------------------------------------------

def test_copies_pointing_to_the_same_ad_merge():
    ad = "https://jobs.ashbyhq.com/nova/0b6a7c1e-4444-4a2b-9c3d-000000000001"
    a = job("Streaming Engineering Lead", "Nova", "https://jobs.someboard.test/companies/nova/jobs/1",
            "Some Board", apply_url=ad, posted_at="2026-12-19")
    b = job("Streaming Engineering Lead (Remote)", "Nova Labs", "https://jobs.otherboard.test/companies/n/jobs/9",
            "Other Board", apply_url=ad, posted_at="2026-12-18")
    merged = w.dedupe_jay_jobs([a, b])
    assert len(merged) == 1 and merged[0]["posted_at"] == "2026-12-18"


def test_a_shared_careers_home_page_never_merges_two_roles():
    a = job("Rust Engineer", "Nova", "https://x.test/1", "A", apply_url="https://nova.xyz/careers")
    b = job("Designer", "Nova", "https://x.test/2", "A", apply_url="https://nova.xyz/careers")
    assert len(w.dedupe_jay_jobs([a, b])) == 2


def test_the_feed_skips_roles_the_watcher_sent_without_saving_them(web):
    role = job("Solana Engineer", "Nova", "https://jobs.lever.co/nova/1", "Direct")
    seen = {}
    picked = w.jay_select([role], seen, {}, {}, TODAY, watcher_sent={role["_jid"]})
    assert picked == [] and seen == {}            # not added to the public seen file


def test_the_watcher_skips_roles_the_feed_sent_and_records_what_it_sends(monkeypatch):
    s = _sheet([_row("Wren", "https://jobs.ashbyhq.com/wren")])
    pages = {"Wren": lambda: r.Result(r.READ, _jobs(("Office Manager", "")))}
    _reader(monkeypatch, pages)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    sent_by_feed = w.make_seen_id("Rust Engineer", "Wren", "")
    monkeypatch.setattr(watch, "feed_sent", lambda: {sent_by_feed})
    pages["Wren"] = lambda: r.Result(r.READ, _jobs(("Office Manager", ""), ("Rust Engineer", ""),
                                                    ("Senior Rust Engineer", "")))
    counts, msgs = watch.run(s, CONFIG, "2026-12-23", weekend=False, dry=False)
    assert counts["roles the job feed already sent"] == 1
    assert len(msgs) == 1 and "Senior Rust Engineer" in msgs[0]
    sent = {m["Key"] for m in s.memory().records() if m["Kind"] == watch.SENT_KIND}
    assert sent == {w.make_seen_id("Senior Rust Engineer", "Wren", "")}
    # The feed reads those from the memory tab.
    assert w.load_watcher_sent(s) == sent


def test_logs_name_no_company(monkeypatch, capsys):
    s = _sheet([_row("Wren", "https://wren.xyz/careers", how="JSON in page", platform="Custom")])
    _reader(monkeypatch, {"Wren": lambda: r.Result(r.READ, _jobs(("Rust A", "Nova"), ("Rust B", "Kite"),
                                                                  ("Rust C", "Quill")))})
    counts, _ = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    line = watch.log_line(counts)
    assert not any(n in line for n in ("Wren", "Nova", "Kite", "Quill"))
    assert "Wren" not in capsys.readouterr().err


def test_a_companys_own_board_listing_is_never_dropped_for_its_board_name(web, monkeypatch):
    """The listing's name can differ from the Sheet's (Wren against "Wren
    Protocol Inc"): its roles are still the company's own."""
    monkeypatch.setattr(d, "BOARD_DELAY", 0)
    origin = "https://jobs.solana.com"

    def ad(i, slug, name, url):
        return {"id": 100 + i, "title": f"Rust Engineer {i}", "slug": "role", "url": url, "created_at": 1765800000,
                "organization": {"id": 7, "slug": slug, "name": name}}
    ads = [ad(i, "wren-protocol-inc", "Wren Protocol Inc", f"https://wrenprotocol.xyz/careers/{i}") for i in range(4)]
    ads.append(ad(9, "wren-protocol-inc", "Wren Protocol Inc", f"{OTHER_BOARD}/companies/nova/jobs/5-role"))
    web.getro_board(origin, "858", [], {7: ads})
    res = r.read_row({"Company": "Glimmer", "Careers URL": f"{origin}/jobs?organization.id=7",
                      "How read": "Getro board", "Platform": "Getro board"})
    assert res.status == r.READ and len(res.jobs) == 5
    own, other = watch.split_by_employer("Glimmer", f"{origin}/jobs?organization.id=7", res.jobs)
    assert len(own) == 4 and [j["employer"] for j in other] == ["Nova"]


def test_a_job_boards_repeat_counter_is_not_part_of_the_company(monkeypatch):
    from types import SimpleNamespace
    links = ["https://cryptojobslist.com/jobs/senior-rust-engineer-remote-at-nova-labs-1",
             "https://cryptojobslist.com/jobs/rust-developer-at-kite"]
    monkeypatch.setattr(w.feedparser, "parse", lambda url: SimpleNamespace(
        entries=[SimpleNamespace(title=t, link=u) for t, u in zip(["Senior Rust Engineer", "Rust Developer"], links)]))
    got = w.scrape_cryptojobslist()
    assert [j["company"] for j in got] == ["Nova Labs", "Kite"]
    assert got[0]["_old_company"] == "Nova Labs 1" and "_old_company" not in got[1]
