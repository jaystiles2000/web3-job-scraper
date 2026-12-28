"""Two job sites the feed couldn't read (Jay, 28 Dec 2026). Made-up names only."""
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
         "url": "", "created_at": "2026-12-21T10:00:00Z"},
        {"id": 103, "title": "Closed Role Engineer", "company_name": "Moss", "is_active": False,
         "url": "https://jobs.lever.co/moss/11111111-2222-3333-4444-555555555555"},
    ]))
    jobs = w.scrape_defi_jobs_xyz()
    assert [j["company"] for j in jobs] == ["Nova Labs", "Kite Protocol"]      # the closed one is skipped
    rust = jobs[0]
    assert rust["url"] == rust["apply_url"] and w._ats_match(rust["url"])       # the company's own ad
    assert rust["posted_at"] == "2026-12-20" and rust["source"] == "ClawJobs"
    assert jobs[1]["url"] == "https://clawjobs.cc/jobs/102" and "apply_url" not in jobs[1]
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
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION}))
    (tmp_path / "seen_jobs.json").write_text(json.dumps({"url::https://defi-jobs.xyz/jobs/777": "2026-12-20"}))
    monkeypatch.setattr(w, "SCRAPERS", [w.scrape_defi_jobs_xyz])
    w.run(base_dir=tmp_path)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert "Solana Program Engineer" in digest           # new
    assert "Solana Protocol Engineer" not in digest      # sent before under its old link
