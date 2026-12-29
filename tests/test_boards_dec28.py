"""Two job sites the feed couldn't read (Jay, 28 Dec 2026). Made-up names only."""
import sys
from pathlib import Path
import json

import web3_job_scraper as w


def _claw_page(jobs):
    data = {"type": "jobs", "path": "/crypto", "jobsResponse": {"jobs": jobs, "total": len(jobs)}}
    return f"<html><script>window.__SSR_DATA__={json.dumps(data)};</script></html>"


def test_clawjobs_gives_company_ad_link_and_date(web):
    web.add_html(w.CLAWJOBS_URL, _claw_page([
        {"id": 101, "title": "Senior Rust Engineer", "company_name": "Nova Labs", "is_active": True,
         "url": "https://jobs.ashbyhq.com/novalabs/11111111-2222-3333-4444-555555555555",
         "created_at": "2026-12-20T10:00:00Z", "location": "Remote"},
        {"id": 102, "title": "Head of Growth", "company_name": "Kite Protocol", "is_active": True,
         "url": "", "created_at": "2026-12-21T10:00:00Z", "location": ["Poland", "Spain"]},
        {"id": 103, "title": "Closed Role Engineer", "company_name": "Moss", "is_active": False,
         "url": "https://jobs.lever.co/moss/11111111-2222-3333-4444-555555555555"},
    ]))
    jobs = w.scrape_defi_jobs_xyz()
    assert [j["company"] for j in jobs] == ["Nova Labs", "Kite Protocol"]      # the closed one is skipped
    rust = jobs[0]
    assert rust["url"] == rust["apply_url"] and w._ats_match(rust["url"])       # the company's own ad
    assert rust["posted_at"] == "2026-12-20" and rust["source"] == "ClawJobs"
    assert jobs[1]["url"] == "https://clawjobs.cc/jobs/102" and "apply_url" not in jobs[1]
    assert rust["location"] == "Remote" and jobs[1]["location"] == "Poland, Spain"   # a list of places
    assert "ClawJobs" in w.JAY_CRYPTO_BOARD_SOURCES


def test_clawjobs_page_without_data_gives_nothing(web):
    web.add_html(w.CLAWJOBS_URL, "<html><body>No jobs here</body></html>")
    assert w.scrape_defi_jobs_xyz() == []


def test_myweb3jobs_ad_is_read_with_its_company(web):
    url = "https://myweb3jobs.com/job/senior-rust-engineer/"
    web.add_html(url, "<html><head><title>Senior Rust Engineer at Kite Protocol - Web3 Jobs</title></head>"
                      "<body><div class='content-container'><div class='content-description'>"
                      "<p>Build Solana programs in Rust with Anchor.</p></div></div>"
                      "<aside class='related'>Other jobs: Marketing Lead</aside></body></html>")
    text, info = w._read_page(url)
    assert "solana programs in rust" in text.lower() and "marketing lead" not in text.lower()
    assert info["company"] == "Kite Protocol"


def test_page_title_company_only_for_known_sites(web):
    url = "https://example-board.xyz/job/1"
    web.add_html(url, "<html><head><title>Engineer at Kite Protocol - Web3 Jobs</title></head>"
                      "<body><div class='job-description'>Rust and Solana.</div></body></html>")
    _, info = w._read_page(url)
    assert "company" not in info


def test_clawjobs_role_sent_under_its_old_link_is_not_sent_again(web, tmp_path, monkeypatch):
    """defi-jobs.xyz roles were remembered by their old link (no company).
    The same role now comes with its company and the company's own ad."""
    ad = "https://jobs.ashbyhq.com/novalabs/11111111-2222-3333-4444-555555555555"
    web.add_html(w.CLAWJOBS_URL, _claw_page([
        {"id": 777, "title": "Solana Protocol Engineer", "company_name": "Nova Labs", "is_active": True, "url": ad},
        {"id": 778, "title": "Solana Program Engineer", "company_name": "Nova Labs", "is_active": True,
         "url": ad.replace("5555", "6666")}]))
    web.ashby_ad("novalabs", "11111111-2222-3333-4444-555555555555", "Solana programs in Rust.")
    web.ashby_ad("novalabs", "11111111-2222-3333-4444-555555556666", "Solana programs in Rust.")
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION,
                                                          "sources_catch_up_version": w.SOURCES_CATCH_UP_VERSION}))
    (tmp_path / "seen_jobs.json").write_text(json.dumps({"url::https://defi-jobs.xyz/jobs/777": "2026-12-20"}))
    monkeypatch.setattr(w, "SCRAPERS", [w.scrape_defi_jobs_xyz])
    w.run(base_dir=tmp_path)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert "Solana Program Engineer" in digest           # new
    assert "Solana Protocol Engineer" not in digest      # sent before under its old link


# ---------------------------------------------------------------------------
# Roles already open on the new sources: one catch-up file (Jay, 28 Dec 2026)
# ---------------------------------------------------------------------------

def _days_ago(n):
    from datetime import datetime, timedelta
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


def _new_board_jobs(monkeypatch, web, roles):
    """roles: (title, days since posted or None). All on a fixed Ashby board."""
    monkeypatch.setattr(w, "NEW_SOURCE_BOARDS", {("ashby", "novalabs")})
    jobs = []
    for i, (title, age) in enumerate(roles):
        jid = f"{i:08d}-0000-0000-0000-000000000000"
        url = f"https://jobs.ashbyhq.com/novalabs/{jid}"
        web.ashby_ad("novalabs", jid, "Solana programs in Rust.")
        job = {"title": title, "company": "Nova Labs", "url": url, "source": "Direct", "location": ""}
        if age is not None:
            job["posted_at"] = _days_ago(age)
        jobs.append(job)
    def scrape():
        out = [dict(j) for j in jobs]
        w._flag_new_source(out, "ashby", "novalabs")
        return out
    monkeypatch.setattr(w, "SCRAPERS", [scrape])


def _state(tmp_path, **extra):
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION,
                                                          "jay_catch_up_sent": "2026-12-24", **extra}))


ROLES = [("Solana Engineer A", 30), ("Solana Engineer B", None), ("Solana Engineer C", 200),
         ("Solana Engineer D", 1)]


def test_new_sources_wait_for_a_day_the_sheet_is_read(web, tmp_path, monkeypatch):
    _new_board_jobs(monkeypatch, web, ROLES)
    _state(tmp_path)
    monkeypatch.setattr(w, "load_patches", lambda book: None)
    w.run(base_dir=tmp_path)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert "Solana Engineer D" in digest and "Solana Engineer A" not in digest   # only the fresh one
    assert not (tmp_path / "catch_up_jay.txt").exists()
    assert "sources_catch_up_version" not in json.loads((tmp_path / "feed_state.json").read_text())
    seen = json.loads((tmp_path / "seen_jobs.json").read_text())
    assert not any("solanaengineera" in k for k in seen)                       # not marked as seen


def test_new_sources_catch_up_file_once_on_a_day_the_sheet_is_read(web, tmp_path, monkeypatch):
    import patches as P
    _new_board_jobs(monkeypatch, web, ROLES)
    _state(tmp_path)
    monkeypatch.setattr(w, "load_patches", lambda book: P.Lookup([], []))
    w.run(base_dir=tmp_path)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    catch_up = (tmp_path / "catch_up_jay.txt").read_text()
    assert "Solana Engineer D" in digest and "Catch-up attached" in digest     # posted yesterday: as normal
    assert "Solana Engineer A" in catch_up and "Solana Engineer B" in catch_up
    assert "Solana Engineer C" not in catch_up and "1 older roles were left out" in catch_up
    assert "<b>" not in catch_up
    assert json.loads((tmp_path / "feed_state.json").read_text())["sources_catch_up_version"] == 1
    # The next day nothing comes again, and no file.
    w.run(base_dir=tmp_path)
    assert "No new jobs" in (tmp_path / "jobs_digest.txt").read_text()
    assert not (tmp_path / "catch_up_jay.txt").exists()


# The board audit's website check (Jay, 28 Dec 2026): a new board must link
# back to the company's own website before the feed uses it.

def _audit():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import audit_boards
    return audit_boards


def test_a_new_board_must_link_to_the_companys_website(monkeypatch):
    a = _audit()
    sites = {"nova": {"nova.xyz"}, "kite": {"kite.io"}}
    owners = {"nova-labs": ("Nova", "https://www.nova.xyz/"), "kite": ("Kite", "https://kitepay.com"),
              "quill": ("Quill", ""), "wren": ("Wren", "https://wren.xyz")}
    monkeypatch.setattr(a, "owner_parts", lambda kind, slug: owners[slug])
    monkeypatch.setattr(a, "final_site", lambda d: "")
    assert a.website_check("Nova Labs", "ashby", "nova-labs", sites)[0] is True
    ok, why = a.website_check("Kite", "ashby", "kite", sites)
    assert ok is False and "kite.io" in why                       # another company's website
    assert a.website_check("Quill", "lever", "quill", sites)[0] is False      # no website shown
    assert a.website_check("Wren", "ashby", "wren", sites)[0] is True         # not listed, but carries its name
    monkeypatch.setattr(a, "final_site", lambda d: "kitepay.com" if d == "kite.io" else "")
    ok, why = a.website_check("Kite", "ashby", "kite", sites)
    assert ok is True and "now goes" in why                       # the listed website moved there


def test_hugo_gets_one_copy_of_a_role_listed_on_two_sites(web, tmp_path, monkeypatch):
    """28 Dec: a role came twice in Hugo's catch-up file, once from a site
    that gave no company name and once with it. One copy per role now
    applies to Hugo's feed too."""
    ad = "https://jobs.ashbyhq.com/mosslabs/11111111-2222-3333-4444-555555555555"
    jobs = [{"title": "Senior Rust Platform Engineer", "company": "", "source": "MyWeb3Jobs",
             "url": "https://myweb3jobs.com/job/senior-rust-platform-engineer/", "location": ""},
            {"title": "Senior Rust Platform Engineer", "company": "Moss Labs", "source": "ClawJobs",
             "url": ad, "apply_url": ad, "location": "Remote"},
            {"title": "Rust Compiler Engineer", "company": "Moss Labs", "source": "ClawJobs",
             "url": "https://jobs.ashbyhq.com/mosslabs/22222222-2222-3333-4444-555555555555", "location": ""}]
    monkeypatch.setattr(w, "SCRAPERS", [lambda: [dict(j) for j in jobs]])
    _state(tmp_path, sources_catch_up_version=w.SOURCES_CATCH_UP_VERSION, patch_split_from="2026-12-24")
    w.run(base_dir=tmp_path)
    digest = (tmp_path / "jobs_digest_hugo.txt").read_text()
    assert digest.count("Senior Rust Platform Engineer") == 1 and "Rust Compiler Engineer" in digest
    assert "Moss Labs" in digest
    seen = json.loads((tmp_path / "seen_jobs_hugo.json").read_text())
    for job in jobs:                                   # every copy is remembered, so none comes later
        assert w.make_seen_id(job["title"], job["company"], w.normalise_url(job["url"])) in seen


def test_every_new_board_is_one_the_feed_reads():
    """A typo here would leave a fixed board out of the catch-up file."""
    boards = ({("greenhouse", s) for _, s in w.CRYPTO_COMPANIES_GREENHOUSE}
              | {("ashby", s) for _, s in w.CRYPTO_COMPANIES_ASHBY}
              | {("lever", s) for _, s in w.CRYPTO_COMPANIES_LEVER})
    assert w.NEW_SOURCE_BOARDS <= boards, w.NEW_SOURCE_BOARDS - boards
