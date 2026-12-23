"""BD watcher (step 2): reading careers pages and alerting on new roles.
Fake internet, fake Sheet, made-up companies."""
import json
import re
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
from conftest import FakeResponse  # noqa: E402
from fake_sheet import FakeSpreadsheet  # noqa: E402

TODAY = "2026-12-15"
CONFIG = {
    "cooldown_days": 7, "max_ats_failure_ratio": 0.25,
    "lanes": {"engineering": ["rust", "engineer"], "bd_sales": ["sales"]},
    "instant_lanes": ["engineering", "bd_sales"], "digest_lanes": ["other"],
    "angles": {"engineering": "They are hiring {title}.", "other": "Worth a check-in."},
    "prefix_instant": "BD TRIGGER", "prefix_digest": "BD DIGEST", "prefix_warning": "BD watcher warning",
}


@pytest.fixture
def net(web, monkeypatch):
    monkeypatch.setattr(d, "HOST_DELAY", 0)
    monkeypatch.setattr(d, "render", lambda url: None)
    return web


def row(company, url, how="API", platform="", confidence="high", status="watching"):
    return {"Company": company, "Careers URL": url, "How read": how, "Platform": platform,
            "Confidence": confidence, "Status": status}


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------

def test_ashby_feed_skips_unlisted_roles(net):
    net.add_json("https://api.ashbyhq.com/posting-api/job-board/nova", {"jobs": [
        {"id": "1", "title": "Rust Engineer", "jobUrl": "https://jobs.ashbyhq.com/nova/1",
         "publishedAt": "2026-12-10T09:00:00Z"},
        {"id": "2", "title": "Hidden", "jobUrl": "https://jobs.ashbyhq.com/nova/2", "isListed": False}]})
    res = r.read_row(row("Nova", "https://jobs.ashbyhq.com/nova", platform="Ashby"))
    assert res.status == r.READ
    assert [(j["title"], j["posted_at"], j["external_id"]) for j in res.jobs] == [("Rust Engineer", "2026-12-10", "1")]


def test_greenhouse_and_workable_feeds(net):
    net.add_json("https://boards-api.greenhouse.io/v1/boards/kite/jobs", {"jobs": [
        {"id": 7, "title": "Protocol Engineer", "absolute_url": "https://kite.xyz/jobs/7",
         "location": {"name": "Remote"}, "first_published": "2026-12-01"}]})
    net.add_json("https://apply.workable.com/api/v1/widget/accounts/quill", {"jobs": [
        {"title": "Head of Sales", "shortcode": "AB12", "url": "https://apply.workable.com/j/AB12",
         "city": "London", "country": "UK", "published_on": "2026-12-02"}]})
    gh = r.read_row(row("Kite", "https://job-boards.greenhouse.io/kite", platform="Greenhouse"))
    wk = r.read_row(row("Quill", "https://apply.workable.com/quill", platform="Workable"))
    assert gh.jobs[0]["url"] == "https://kite.xyz/jobs/7" and gh.jobs[0]["location"] == "Remote"
    assert wk.jobs[0]["title"] == "Head of Sales" and wk.jobs[0]["location"] == "London, UK"


def test_lever_falls_back_to_europe(net):
    net.add_json("https://api.eu.lever.co/v0/postings/bolt?mode=json", [
        {"id": "x1", "text": "Solana Engineer", "hostedUrl": "https://jobs.eu.lever.co/bolt/x1",
         "createdAt": 1765000000000}])
    res = r.read_row(row("Bolt", "https://jobs.lever.co/bolt", platform="Lever"))
    assert res.status == r.READ and res.jobs[0]["title"] == "Solana Engineer"


def test_personio_and_teamtailor(net):
    net.add_html("https://moss.jobs.personio.de/xml",
                 "<workzag-jobs><position><id>55</id><name>Rust Developer</name><office>Berlin</office>"
                 "<createdAt>2026-12-03T10:00:00+00:00</createdAt></position></workzag-jobs>")
    net.add_html("https://fern.teamtailor.com/jobs.rss",
                 "<rss version='2.0'><channel><title>Jobs</title><item><title>Ops Lead</title>"
                 "<link>https://fern.teamtailor.com/jobs/9-ops-lead</link>"
                 "<pubDate>Mon, 08 Dec 2026 10:00:00 +0000</pubDate></item></channel></rss>")
    pe = r.read_row(row("Moss", "https://moss.jobs.personio.de", platform="Personio"))
    tt = r.read_row(row("Fern", "https://fern.teamtailor.com/jobs", how="RSS", platform="Teamtailor"))
    assert pe.jobs[0]["url"] == "https://moss.jobs.personio.de/job/55"
    assert tt.jobs[0]["title"] == "Ops Lead" and tt.jobs[0]["posted_at"] == "2026-12-08"


def test_json_in_page_reads_every_posting(net):
    net.add_html("https://wren.xyz/careers",
                 "<script type='application/ld+json'>[{\"@type\":\"JobPosting\",\"title\":\"Rust Engineer\","
                 "\"url\":\"https://wren.xyz/careers/1\"},{\"@type\":\"JobPosting\",\"title\":\"Counsel\","
                 "\"url\":\"https://wren.xyz/careers/2\",\"datePosted\":\"2026-12-05\"}]</script>")
    res = r.read_row(row("Wren", "https://wren.xyz/careers", how="JSON in page", platform="Custom"))
    assert [j["title"] for j in res.jobs] == ["Rust Engineer", "Counsel"]


def test_pages_for_claude_are_only_measured(net):
    net.add_html("https://wren.xyz/jobs",
                 "<html><nav>Home About</nav><script>var x=1</script><main>Open roles: Rust Engineer</main>"
                 "<footer>(c) Wren</footer></html>")
    res = r.read_row(row("Wren", "https://wren.xyz/jobs", how="page + Claude", platform="Custom"))
    assert res.status == r.NEEDS_CLAUDE and res.jobs == []
    assert res.chars == len("Open roles: Rust Engineer") and len(res.fingerprint) == 16


def test_bot_check_is_never_bypassed(net):
    net.pages["https://wren.xyz/jobs"] = FakeResponse("https://wren.xyz/jobs", text="Access denied", status=403)
    res = r.read_row(row("Wren", "https://wren.xyz/jobs", how="page + Claude"))
    assert res.status == r.BLOCKED
    assert net.requested == ["https://wren.xyz/jobs"]      # stopped there, no second try


def test_missing_board_is_gone(net):
    res = r.read_row(row("Nova", "https://jobs.ashbyhq.com/nova", platform="Ashby"))
    assert res.status == r.GONE


# ---------------------------------------------------------------------------
# Watching
# ---------------------------------------------------------------------------

def _sheet(rows):
    s = sh.Sheet(FakeSpreadsheet())
    s.targets().append(rows)
    return s


def _title_rule(company, job):
    t = job["title"].lower()
    return True if ("rust" in t or "solana" in t) else (None if "unreadable" in t else False)


def _board(monkeypatch, boards, rule=_title_rule):
    """boards: {company: Result or list of (id, title, posted)}"""
    monkeypatch.setattr(watch, "matches_jay", rule)
    def fake(rw):
        v = boards[rw["Company"]]
        if isinstance(v, r.Result):
            return v
        return r.Result(r.READ, [{"title": t, "url": f"https://x/{i}", "posted_at": p, "location": "",
                                  "external_id": i} for i, t, p in v])
    monkeypatch.setattr(r, "read_row", fake)


ROWS = [row("Nova", "https://jobs.ashbyhq.com/nova", platform="Ashby"),
        row("Kite", "https://jobs.ashbyhq.com/kite", platform="Ashby", confidence="confirmed by Jay"),
        row("Quill", "https://jobs.ashbyhq.com/quill", platform="Ashby", confidence="uncertain",
            status="needs Jay")]


def test_first_read_is_silent_then_new_roles_alert(monkeypatch):
    s = _sheet(ROWS)
    boards = {"Nova": [("1", "Rust Engineer", "")], "Kite": [("5", "Office Manager", "")]}
    _board(monkeypatch, boards)
    counts, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    assert msgs == [] and counts["companies"] == 2 and counts["companies seeded"] == 2   # Quill not watched
    boards["Nova"].append(("2", "Senior Rust Engineer", ""))
    boards["Kite"].append(("6", "Designer", ""))
    boards["Kite"].append(("7", "Solana Designer", ""))
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert counts["new roles"] == 2 and counts["instant alerts"] == 1 and counts["roles checked"] == 3
    assert "BD TRIGGER: Nova" in msgs[0] and "Senior Rust Engineer" in msgs[0]
    assert "BD DIGEST" in msgs[1] and "Kite: Solana Designer" in msgs[1] and "Kite: Designer\n" not in msgs[1]


def test_cooldown_and_weekend_send_to_digest(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"].append(("2", "Rust Engineer II", ""))
    _, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert "BD TRIGGER" in msgs[0]
    boards["Nova"].append(("3", "Rust Engineer III", ""))
    _, msgs = watch.run(s, CONFIG, "2026-12-18", weekend=False, dry=False)    # inside 7 days
    assert len(msgs) == 1 and "BD DIGEST" in msgs[0]
    boards["Nova"].append(("4", "Rust Engineer IV", ""))
    _, msgs = watch.run(s, CONFIG, "2026-12-26", weekend=True, dry=False)     # cooled down, but weekend
    assert len(msgs) == 1 and "BD DIGEST" in msgs[0]


def test_dry_run_changes_nothing_and_shows_recent_roles(monkeypatch):
    s = _sheet(ROWS[:1])
    _board(monkeypatch, {"Nova": [("1", "Rust Engineer", "2026-12-12"), ("2", "Old Role", "2026-10-01")]})
    counts, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=True)
    assert len(msgs) == 1 and "Rust Engineer" in msgs[0] and "Old Role" not in msgs[0]
    assert s.memory().records() == []


def test_blocked_and_gone_rows_are_updated(monkeypatch):
    s = _sheet(ROWS[:2])
    _board(monkeypatch, {"Nova": r.Result(r.BLOCKED, note="bot check or CAPTCHA"),
                         "Kite": r.Result(r.GONE, note="page gone (404)")})
    counts, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    by_name = {x["Company"]: x for x in s.targets().records()}
    assert by_name["Nova"]["Status"] == "blocked" and "never" not in by_name["Nova"]["Evidence"]
    assert by_name["Kite"]["Status"] == "needs Jay"            # Jay confirmed it, so Jay decides
    assert "careers pages now blocked" in msgs[0] and "Nova" in msgs[0]
    assert "you confirmed has gone" in msgs[1] and "Kite" in msgs[1]


def test_gone_board_is_found_again(monkeypatch):
    s = _sheet(ROWS[:1])
    _board(monkeypatch, {"Nova": r.Result(r.GONE, note="page gone (404)")})
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    nova = s.targets().records()[0]
    assert nova["Status"] == "" and d.due(nova, TODAY)        # discovery looks again next run


def test_too_many_failures_warns(monkeypatch):
    s = _sheet(ROWS[:2])
    _board(monkeypatch, {"Nova": r.Result(r.FAILED, note="error 500"), "Kite": [("1", "Rust Engineer", "")]})
    _, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    assert "1 of 2 careers pages could not be read" in msgs[0]


def test_claude_pages_are_counted_for_the_cost_estimate(monkeypatch):
    s = _sheet(ROWS[:1])
    res = {"Nova": r.Result(r.NEEDS_CLAUDE, chars=1200, fingerprint="aaaa")}
    _board(monkeypatch, res)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    res["Nova"] = r.Result(r.NEEDS_CLAUDE, chars=1300, fingerprint="bbbb")
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert msgs == [] and counts["claude pages changed"] == 1
    line = watch.log_line(counts)
    assert "average 1300 characters" in line and "1 changed" in line


def test_log_has_counts_only_and_messages_are_plain(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"].append(("2", "Solana Sales & BD <Lead>", ""))
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert "Nova" not in watch.log_line(counts)
    text = re.sub(r"&\w+;", "", "\n".join(msgs))
    assert "—" not in text and ";" not in text
    assert "Solana Sales &amp; BD &lt;Lead&gt;" in msgs[0]


def test_memory_forgets_old_roles():
    m = watch.Memory([])
    m.new_roles("Nova", ["a"], "2026-01-01")
    m.new_roles("Nova", ["b"], "2026-12-15")
    keys = [x["Key"] for x in m.records("2026-12-15") if x["Kind"] == "job"]
    assert keys == ["b"]


def test_getro_warnings_never_name_the_company(net, capsys):
    net.add_html("https://jobs.wren.xyz", "<html><a href='/companies/wren/jobs/1-rust-engineer'>Rust Engineer</a></html>")
    res = r.read_row({"Company": "Wren Secret Co", "Careers URL": "https://jobs.wren.xyz", "How read": "Getro data",
                      "Platform": "Getro"})
    assert res.status == r.READ and res.jobs[0]["title"] == "Rust Engineer"
    out = capsys.readouterr()
    assert "Wren Secret Co" not in out.out + out.err



def test_roles_outside_jays_rule_never_alert(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"].append(("2", "Office Manager", ""))
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert msgs == [] and counts["roles checked"] == 1
    counts, _ = watch.run(s, CONFIG, "2026-12-17", weekend=False, dry=False)
    assert counts.get("roles checked", 0) == 0                 # decided once, remembered


def test_unreadable_ads_are_retried_twice_then_dropped(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"].append(("2", "Engineer (unreadable)", ""))
    seen = [watch.run(s, CONFIG, f"2026-12-{d}", weekend=False, dry=False)[0] for d in (16, 17, 18, 19)]
    assert [c.get("roles to check again", 0) for c in seen] == [1, 1, 0, 0]
    assert [c.get("roles dropped (ad unreadable)", 0) for c in seen] == [0, 0, 1, 0]


FOUR = [row(c, f"https://jobs.ashbyhq.com/{c.lower()}", platform="Ashby") for c in ("Moss", "Wren", "Pine", "Bolt")]
FOUR_TAGS = watch.st.Tagger("Moss, mine\nWren, past\nBolt", "Pine")   # MY CLIENT, PAST CLIENT, TARGET, CLIENT


def test_unreadable_ads_go_to_jay_once_for_his_own_past_clients_and_targets(monkeypatch):
    s = _sheet(FOUR)
    boards = {c: [("1", "Rust Engineer", "")] for c in ("Moss", "Wren", "Pine", "Bolt")}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False, tagger=FOUR_TAGS)
    for c in boards:
        boards[c].append(("2", "Protocol Engineer (unreadable)", ""))
    runs = [watch.run(s, CONFIG, f"2026-12-{d}", weekend=False, dry=False, tagger=FOUR_TAGS) for d in (16, 17, 18, 19)]
    # Tried on three runs. On the third, sent for three companies and dropped for the colleague's client.
    assert [c.get("roles to check again", 0) for c, _ in runs] == [4, 4, 0, 0]
    assert [c.get("roles sent to check by hand", 0) for c, _ in runs] == [0, 0, 3, 0]
    assert [c.get("roles dropped (ad unreadable)", 0) for c, _ in runs] == [0, 0, 1, 0]
    text = "\n".join(runs[2][1])
    assert text.count("Couldn't read the ad, check by hand") == 3
    for company in ("Moss", "Wren", "Pine"):
        assert f"{company}: Protocol Engineer (unreadable)" in text or f"BD TRIGGER: {company}" in text
    assert "Bolt" not in text and "https://x/2" in text
    assert runs[3][1] == []                                    # sent once only


def test_a_used_up_read_budget_is_not_a_try(monkeypatch):
    s = _sheet(FOUR[2:3])
    boards = {"Pine": [("1", "Rust Engineer", "")]}
    budget = {"left": 0}
    def rule(company, job):
        if "unreadable" not in job["title"]:
            return _title_rule(company, job)
        if budget["left"] <= 0:
            return watch.LATER
        return None
    _board(monkeypatch, boards, rule=rule)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False, tagger=FOUR_TAGS)
    boards["Pine"].append(("2", "Engineer (unreadable)", ""))
    for d in (16, 17, 18, 19):                                 # budget gone on four runs: still waiting
        counts, msgs = watch.run(s, CONFIG, f"2026-12-{d}", weekend=False, dry=False, tagger=FOUR_TAGS)
        assert counts["roles to check again"] == 1 and msgs == []
    budget["left"] = 1
    sent = [watch.run(s, CONFIG, f"2026-12-2{d}", weekend=False, dry=False, tagger=FOUR_TAGS)[0] for d in (0, 1, 2)]
    assert [c.get("roles sent to check by hand", 0) for c in sent] == [0, 0, 1]


def test_test_run_shows_unreadable_ads_straight_away(monkeypatch):
    s = _sheet(FOUR[:1])
    _board(monkeypatch, {"Moss": [("1", "Engineer (unreadable)", "2026-12-14")]})
    counts, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=True, tagger=FOUR_TAGS)
    assert counts["roles sent to check by hand"] == 1
    assert "Couldn't read the ad, check by hand" in msgs[0] and "MY CLIENT" in msgs[0]
    assert s.memory().records() == []                          # a test run changes nothing


def test_alerts_carry_the_client_or_target_tag(monkeypatch):
    s = _sheet(ROWS[:2])
    boards = {"Nova": [("1", "Rust Engineer", "")], "Kite": [("5", "Solana Engineer", "")]}
    _board(monkeypatch, boards)
    tagger = watch.st.Tagger("Nova\nKite, past", "")
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False, tagger=tagger)
    boards["Nova"].append(("2", "Senior Rust Engineer", ""))
    boards["Kite"].append(("6", "Solana Lead", ""))
    _, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False, tagger=tagger)
    nova = next(m for m in msgs if "Nova" in m)
    kite = next(m for m in msgs if "Kite" in m)
    assert "CLIENT (check owner before contacting)" in nova
    assert "PAST CLIENT" in kite


def test_jays_rule_reads_the_full_ad(net, capsys):
    net.ashby_ad("nova", "0b6a7c1e-1111-4a2b-9c3d-aaaaaaaaaaaa", "You will build our Solana indexer.")
    net.ashby_ad("nova", "0b6a7c1e-2222-4a2b-9c3d-bbbbbbbbbbbb", "Run the London office.")
    yes = {"title": "Backend Engineer", "url": "https://jobs.ashbyhq.com/nova/0b6a7c1e-1111-4a2b-9c3d-aaaaaaaaaaaa"}
    no = {"title": "Office Manager", "url": "https://jobs.ashbyhq.com/nova/0b6a7c1e-2222-4a2b-9c3d-bbbbbbbbbbbb"}
    assert watch.matches_jay("Secret Nova Co", yes) is True
    assert watch.matches_jay("Secret Nova Co", no) is False
    # Rust alone is Hugo's (the Patch split), so the ad must be read for Solana.
    # This one can't be read, so it is tried again next run.
    assert watch.matches_jay("Secret Nova Co", {"title": "Rust Engineer", "url": "https://nova.xyz/1"}) is None
    out = capsys.readouterr()
    assert "Secret Nova Co" not in out.out + out.err and "nova" not in (out.out + out.err).lower()


def test_test_run_alerts_go_below_discoverys_summary(monkeypatch):
    s = _sheet(ROWS[:1])
    s.write_test_run(["<b>Discovery summary</b>"], fresh=True)
    monkeypatch.setattr(watch, "run", lambda *a, **k: ({"companies": 1}, ["<b>BD TRIGGER: Nova</b>\nRole: R&amp;D"]))
    monkeypatch.setattr(watch.st, "build_tagger", lambda env=None: (watch.st.Tagger(), ""))
    monkeypatch.setattr(sh, "open_sheet", lambda: s)
    monkeypatch.setenv("BD_WATCHER_DRY_RUN", "1")
    watch.main()
    assert [r["Message"] for r in s.test_run().records()] == ["Discovery summary", "BD TRIGGER: Nova\nRole: R&D"]


# ---------------------------------------------------------------------------
# Job board listings and "check" rows (Jay, 16 Dec 2026)
# ---------------------------------------------------------------------------

SOL = "https://jobs.solana.com"


def _ad(org, name, job_id, title, url):
    return {"id": job_id, "title": title, "slug": "role", "url": url, "created_at": 1765800000,
            "organization": {"id": org, "slug": name.lower(), "name": name}}


def test_job_board_listing_reads_only_that_company(net, monkeypatch):
    monkeypatch.setattr(d, "BOARD_DELAY", 0)
    nova = [_ad(7, "Nova", 100 + i, f"Rust Engineer {i}", f"https://jobs.ashbyhq.com/nova/0b6a7c1e-1111-4a2b-9c3d-{i:012d}")
            for i in range(23)]
    other = [_ad(8, "Kite", 900, "Solana Engineer", "https://jobs.lever.co/kite/900")]
    # A board whose search ignores the company filter: other companies' roles must still stay out.
    net.getro_board(SOL, "858", [], {7: nova, 8: other}, ignore_filter=True)
    res = r.read_row(row("Nova", f"{SOL}/jobs?organization.id=7", how="Getro board", platform="Getro board"))
    assert res.status == r.READ and len(res.jobs) == 23
    assert res.jobs[0]["url"] == "https://jobs.ashbyhq.com/nova/0b6a7c1e-1111-4a2b-9c3d-000000000000"   # the original ad
    assert res.jobs[0]["external_id"] == "100" and res.jobs[0]["posted_at"] == "2025-12-15"
    assert "board_copy" not in res.jobs[0]          # Ashby ads are read on Ashby
    bodies = [b for u, b in net.posted if u.endswith("/search/jobs")]
    assert [b["page"] for b in bodies] == [0, 1, 2]     # until a page comes back empty
    assert bodies[0]["filters"] == {"organization.id": [7]}


def _board_copy_page(job_id, org, name, description, original):
    data = {"props": {"pageProps": {"job": {"id": job_id, "title": "Protocol Engineer", "url": original,
                                            "description": description, "created_at": 1765800000,
                                            "organization": {"id": org, "slug": name.lower(), "name": name}}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def test_an_ad_the_company_page_hides_is_read_from_the_boards_copy(net, monkeypatch):
    monkeypatch.setattr(d, "BOARD_DELAY", 0)
    own = "https://nova.example/careers/protocol-engineer"
    net.getro_board(SOL, "858", [], {7: [_ad(7, "Nova", 300, "Protocol Engineer", own)]})
    net.add_html(f"{SOL}/companies/nova/jobs/300-role",
                 _board_copy_page(300, 7, "Nova", "<p>You will write Solana programs.</p>", own))
    res = r.read_row(row("Nova", f"{SOL}/jobs?organization.id=7", how="Getro board", platform="Getro board"))
    ad = res.jobs[0]
    assert ad["url"] == own                                       # Jay still gets the company's own link
    assert ad["board_copy"] == f"{SOL}/companies/nova/jobs/300-role"
    # The company's own page answers 404 here, so only the board's copy can decide.
    assert watch.matches_jay("Nova", ad) is True
    assert watch.matches_jay("Nova", {k: v for k, v in ad.items() if k != "board_copy"}) is None


def test_job_board_link_without_a_company_fails_cleanly(net):
    res = r.read_row(row("Nova", f"{SOL}/jobs", how="Getro board"))
    assert res.status == r.FAILED and "no company id" in res.note


def test_check_rows_are_watched_and_their_alerts_say_so(monkeypatch):
    s = _sheet([row("Nova", "https://jobs.solana.com/jobs?organization.id=7", how="Getro board",
                    platform="Getro board", confidence="check")])
    boards = {"Nova": [("1", "Rust Engineer", "")]}
    _board(monkeypatch, boards)
    counts, _ = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    assert counts["companies"] == 1
    boards["Nova"] += [("2", "Senior Rust Engineer", ""), ("3", "Solana Engineer", "")]
    _, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert "Matched on name only" in msgs[0] and "Matched on name only" in msgs[1]
    assert all("—" not in m and ";" not in m for m in msgs)


def test_a_changed_careers_page_is_read_again_silently(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", ""), ("2", "Solana Engineer", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    # The finder moves Nova to a job board listing: same roles, new ids.
    s.update_target("Nova", {"Careers URL": "https://jobs.solana.com/jobs?organization.id=7",
                             "Platform": "Getro board", "How read": "Getro board"})
    boards["Nova"] = [("a1", "Rust Engineer", ""), ("a2", "Solana Engineer", "")]
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert msgs == [] and counts["companies re-read silently (careers page changed)"] == 1
    # After that, a new role alerts as usual.
    boards["Nova"].append(("a3", "Rust Lead", ""))
    counts, msgs = watch.run(s, CONFIG, "2026-12-17", weekend=False, dry=False)
    assert counts["new roles"] == 1 and "Rust Lead" in msgs[0]
    assert "companies re-read silently (careers page changed)" not in counts


def test_memory_from_before_sources_were_kept_is_not_re_read():
    m = watch.Memory([{"Company": "Nova", "Kind": "seeded", "Key": "", "Value": "2026-12-10"},
                      {"Company": "Nova", "Kind": "job", "Key": "Ashby:nova:1", "Value": "2026-12-10"}])
    assert not m.new_source("Nova", "https://jobs.ashbyhq.com/nova")      # first time it's noted
    assert "Nova" in m.seeded and ("Nova", "Ashby:nova:1") in m.jobs
    assert not m.new_source("Nova", "https://jobs.ashbyhq.com/nova")
    assert m.new_source("Nova", "https://jobs.lever.co/nova")
    assert "Nova" not in m.seeded and not m.jobs
    rec = next(x for x in m.records("2026-12-16") if x["Kind"] == "seeded") if m.seeded else None
    assert rec is None


def test_roles_with_new_ids_are_read_again_silently(monkeypatch):
    # 16 Dec 2026: companies watched before the careers page was remembered
    # moved to a job board listing. Their roles came back with new ids, and
    # old roles were sent as new. A company whose roles all change at once
    # is read again silently, like a first read.
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", ""), ("2", "Solana Engineer", ""), ("3", "Rust Lead", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"] = [("a1", "Rust Engineer", ""), ("a2", "Solana Engineer", ""), ("a3", "Rust Lead", "")]
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert msgs == [] and counts["companies re-read silently (role ids changed)"] == 1
    assert "re-read silently (role ids changed)" in watch.log_line(counts)
    # After that, a new role alerts as usual.
    boards["Nova"].append(("a4", "Senior Rust Engineer", ""))
    counts, msgs = watch.run(s, CONFIG, "2026-12-17", weekend=False, dry=False)
    assert counts["new roles"] == 1 and "Senior Rust Engineer" in msgs[0]


def test_a_small_company_replacing_its_roles_still_alerts(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"] = [("2", "Solana Engineer", "")]
    counts, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert counts["new roles"] == 1 and "Solana Engineer" in msgs[0]
    assert "companies re-read silently (role ids changed)" not in counts


def test_a_company_not_read_for_weeks_keeps_its_new_roles(monkeypatch):
    s = _sheet(ROWS[:1])
    boards = {"Nova": [("1", "Rust Engineer", ""), ("2", "Solana Engineer", ""), ("3", "Rust Lead", "")]}
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    boards["Nova"] = [("4", "Rust Engineer II", ""), ("5", "Solana Engineer II", ""), ("6", "Rust Lead II", "")]
    counts, _ = watch.run(s, CONFIG, "2027-01-20", weekend=False, dry=False)
    assert counts["new roles"] == 3


def test_a_gone_page_jay_confirmed_is_reported_once(monkeypatch):
    s = _sheet(ROWS[1:2])                                    # Kite, confirmed by Jay
    boards = {"Kite": r.Result(r.GONE, note="page gone (404)")}
    _board(monkeypatch, boards)
    tab = s.targets()

    def set_row(**changes):
        # As the finder does on its next run (or Jay, for the Careers URL).
        tab.update_cells(tab.records()[0]["_row"], changes)

    _, msgs = watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    assert len(msgs) == 1 and "you confirmed has gone" in msgs[0] and "Kite" in msgs[0]
    set_row(Status="watching")
    _, msgs = watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert msgs == [] and tab.records()[0]["Status"] == "needs Jay"
    # Jay pastes another page, and that one has gone too: he hears once more.
    set_row(Status="watching", **{"Careers URL": "https://jobs.ashbyhq.com/kite-two"})
    _, msgs = watch.run(s, CONFIG, "2026-12-17", weekend=False, dry=False)
    assert len(msgs) == 1 and "you confirmed has gone" in msgs[0]
    # It comes back, then goes again later: that's news again.
    set_row(Status="watching")
    boards["Kite"] = [("5", "Office Manager", "")]
    watch.run(s, CONFIG, "2026-12-18", weekend=False, dry=False)
    boards["Kite"] = r.Result(r.GONE, note="page gone (404)")
    _, msgs = watch.run(s, CONFIG, "2026-12-19", weekend=False, dry=False)
    assert len(msgs) == 1 and "you confirmed has gone" in msgs[0]


# ---------------------------------------------------------------------------
# The Not read tab (Jay, 16 and 23 Dec 2026)
# ---------------------------------------------------------------------------

NOT_READ_ROWS = [row("Nova", "https://jobs.ashbyhq.com/nova", platform="Ashby"),
                 row("Kite", "https://kite.xyz/careers", how="page + Claude"),
                 row("Bolt", "https://bolt.xyz/careers", how="JSON in page"),
                 row("Fern", "https://fern.xyz/jobs", how="RSS", confidence="confirmed by Jay"),
                 row("Moss", "https://jobs.ashbyhq.com/moss", platform="Ashby")]
NOT_READ_BOARDS = {"Nova": r.Result(r.FAILED, note="error 403"),
                   "Kite": r.Result(r.NEEDS_CLAUDE, chars=900, fingerprint="abc"),
                   "Bolt": r.Result(r.GONE, note="page gone (404)"),
                   "Fern": r.Result(r.NOT_JOBS, note="the careers page's feed is a blog, not a list of jobs"),
                   "Moss": [("1", "Rust Engineer", "")]}


def test_not_read_tab_names_each_company_and_why(monkeypatch):
    s = _sheet(NOT_READ_ROWS)
    boards = dict(NOT_READ_BOARDS)
    _board(monkeypatch, boards)
    watch.run(s, CONFIG, TODAY, weekend=False, dry=False)
    got = [(x["Company"], x["Why"]) for x in s.not_read().records()]
    assert got == [("Kite", "Waiting for the Claude step"), ("Nova", "Couldn't be read"),
                   ("Bolt", "Careers page gone"), ("Fern", "Not a list of jobs")]   # Moss was read
    by_name = {x["Company"]: x for x in s.not_read().records()}
    assert by_name["Nova"]["Detail"] == "error 403" and by_name["Nova"]["Date"] == TODAY
    assert by_name["Nova"]["Careers URL"] == "https://jobs.ashbyhq.com/nova"
    assert "you confirmed this page" in by_name["Fern"]["Detail"]
    # Rewritten on every run: a company read next time leaves the list.
    boards["Nova"] = [("2", "Designer", "")]
    watch.run(s, CONFIG, "2026-12-16", weekend=False, dry=False)
    assert "Nova" not in {x["Company"] for x in s.not_read().records()}


def test_test_run_lists_not_read_companies_in_the_test_run_tab(monkeypatch):
    s = _sheet(NOT_READ_ROWS)
    _board(monkeypatch, dict(NOT_READ_BOARDS))
    watch.run(s, CONFIG, TODAY, weekend=False, dry=True)
    assert s.not_read().records() == []                       # a test run changes nothing
    text = [x["Message"] for x in s.test_run().records()]
    assert text[0].startswith("Not read this run (test run): 4 of 5 watched companies")
    assert "Waiting for the Claude step (1): Kite" in text
    assert "Couldn't be read (1): Nova (error 403)" in text


def test_not_read_names_never_reach_the_log():
    line = watch.log_line({"companies": 5, r.READ: 1, r.FAILED: 1, r.NEEDS_CLAUDE: 1, "claude page chars": 900})
    assert "Nova" not in line and "Kite" not in line and line.startswith("Watcher: 5 companies")
