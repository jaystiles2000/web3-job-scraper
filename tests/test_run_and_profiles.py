"""End-to-end runs in a temp folder, Hugo/jay_personal safety, backlog, Getro paging."""
import json

import pytest
import requests

import web3_job_scraper as w
from conftest import FakeResponse, job


# ---------------------------------------------------------------------------
# Hugo's description reading is unchanged
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://web3.career/senior-rust-engineer-privacy-helius/156534",
    "https://defi-jobs.xyz/jobs/33474630",
    "https://cryptojobslist.com/jobs/solana-program-engineer-remote-at-zama",
    "https://jobs.solana.com/companies/helius/jobs/123-rust-engineer",
    "https://jobs.delphiventures.io/jobs/companies/solana-2/jobs/100834870-blockchain-engineer",
    "https://www.linkedin.com/jobs/view/account-executive-at-turnkey-4496367710",
])
def test_hugo_reader_still_ignores_non_ats_links(web, url):
    assert w._description_for({"url": url}) == ""
    assert web.requested == []


def test_hugo_reader_same_text_for_ats_links(web):
    web.ashby_ad("helius", "fbe6a0fa-e4b1-4d3f-857c-01be00738d5f", "Rust and Solana.")
    web.greenhouse_ad("figment", "123", "Staking infra in Rust.")
    web.lever_ad("jito", "17bc3788-4101-4c32-b852-6a1650115b46", "MEV in Rust.")
    assert w._description_for({"url": "https://jobs.ashbyhq.com/helius/fbe6a0fa-e4b1-4d3f-857c-01be00738d5f"}) == "rust and solana."
    assert w._description_for({"url": "https://job-boards.greenhouse.io/figment/jobs/123"}) == "staking infra in rust."
    assert w._description_for({"url": "https://jobs.lever.co/jito/17bc3788-4101-4c32-b852-6a1650115b46"}) == "mev in rust."


def test_hugo_matcher_unchanged_by_jay_reading_full_ads(web):
    """Jay reads the web3.career ad; Hugo must still judge it on title only."""
    j = job("Backend Engineer", "Someco", "https://web3.career/backend-engineer-someco/1", "Web3.career")
    web.jsonld_page(j["url"], "Rust backend for our DeFi protocol.", company="Someco")
    w.jay_select([j], {}, {}, {}, "2026-12-14")
    assert w._matches_hugo(j) is False


# ---------------------------------------------------------------------------
# Full runs in a temp folder
# ---------------------------------------------------------------------------

def _run(tmp_path, monkeypatch, jobs, **kw):
    monkeypatch.setattr(w, "SCRAPERS", [lambda: [dict(j) for j in jobs]])
    return w.run(base_dir=tmp_path, **kw)


def _rust_jobs(n, company="Helius"):
    return [{"title": f"Rust Engineer {i}", "company": company,
             "url": f"https://jobs.ashbyhq.com/helius/{i:08d}-0000-0000-0000-000000000000",
             "source": "Direct", "location": ""} for i in range(n)]


def _serve_rust(web, jobs):
    for j in jobs:
        slug, jid = j["url"].split("/")[-2:]
        web.ashby_ad(slug, jid, "Solana infrastructure in Rust.")


def _mark_upgraded(tmp_path):
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION}))


def test_job_in_jays_seen_file_still_reaches_hugo(web, tmp_path, monkeypatch):
    _mark_upgraded(tmp_path)
    jobs = _rust_jobs(1)
    _serve_rust(web, jobs)
    jid = w.make_seen_id(jobs[0]["title"], "Helius", w.normalise_url(jobs[0]["url"]))
    (tmp_path / "seen_jobs.json").write_text(json.dumps({jid: "2026-12-01"}))
    _run(tmp_path, monkeypatch, jobs)
    assert "No new jobs" in (tmp_path / "jobs_digest.txt").read_text()
    assert "Rust Engineer 0" in (tmp_path / "jobs_digest_hugo.txt").read_text()


def test_first_run_sends_backlog_as_one_file(web, tmp_path, monkeypatch):
    jobs = _rust_jobs(300)
    _serve_rust(web, jobs)
    _run(tmp_path, monkeypatch, jobs)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert "Backlog after the feed upgrade: 300 roles" in digest
    assert "Safety cap" not in digest
    backlog = (tmp_path / "backlog_jay.txt").read_text()
    assert backlog.count("Rust Engineer") == 300 and "<b>" not in backlog
    assert len(json.loads((tmp_path / "seen_jobs.json").read_text())) >= 300
    assert json.loads((tmp_path / "feed_state.json").read_text()) == {"jay_feed_version": w.JAY_FEED_VERSION}
    # Hugo gets the same treatment in his own chat.
    assert "Backlog after the feed upgrade: 300 roles" in (tmp_path / "jobs_digest_hugo.txt").read_text()

    # Second run: nothing new, normal behaviour, no backlog file left behind.
    _run(tmp_path, monkeypatch, jobs)
    assert "No new jobs" in (tmp_path / "jobs_digest.txt").read_text()
    assert not (tmp_path / "backlog_jay.txt").exists()


def test_small_first_run_is_a_normal_digest(web, tmp_path, monkeypatch):
    jobs = _rust_jobs(3)
    _serve_rust(web, jobs)
    _run(tmp_path, monkeypatch, jobs)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert "3 new jobs" in digest and "Backlog" not in digest


def test_safety_cap_still_applies_on_normal_runs(web, tmp_path, monkeypatch):
    _mark_upgraded(tmp_path)
    jobs = _rust_jobs(250)
    _serve_rust(web, jobs)
    _run(tmp_path, monkeypatch, jobs)
    assert "Safety cap tripped: 250" in (tmp_path / "jobs_digest.txt").read_text()


def test_dry_run_saves_nothing(web, tmp_path, monkeypatch):
    jobs = _rust_jobs(3)
    _serve_rust(web, jobs)
    (tmp_path / "seen_jobs.json").write_text("{}")
    _run(tmp_path, monkeypatch, jobs, dry_run=True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dry_run", "seen_jobs.json"]
    assert (tmp_path / "seen_jobs.json").read_text() == "{}"
    out = tmp_path / "dry_run"
    assert (out / "jobs_digest.txt").exists() and (out / "jay_report.txt").exists()
    assert "KEEP" in (out / "jay_report.txt").read_text()


def test_digest_lines_for_new_flags(web, tmp_path, monkeypatch):
    _mark_upgraded(tmp_path)
    jobs = _rust_jobs(1)
    jobs[0]["posted_at"] = "2026-01-10"
    jobs.append({"title": "Rust Engineer 0", "company": "Helius", "url": "https://web3.career/rust-engineer-0-helius/9",
                 "source": "Web3.career", "location": ""})
    _serve_rust(web, jobs[:1])
    _run(tmp_path, monkeypatch, jobs)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert digest.count("Rust Engineer 0") == 1
    assert "⏳ Struggling to hire: open since Jan 2026" in digest
    assert "🔁 Also on: web3.career" in digest
    assert "🏷" not in digest and "CLIENT" not in digest and "TARGET" not in digest


# ---------------------------------------------------------------------------
# Getro paging
# ---------------------------------------------------------------------------

def _getro_item(i, org="helius"):
    return {"id": 1000 + i, "title": f"Engineer {i}", "slug": f"engineer-{i}",
            "organization": {"name": org.title(), "slug": org},
            "url": f"https://jobs.ashbyhq.com/{org}/{i:08d}-0000-0000-0000-000000000000",
            "created_at": 1767225600, "locations": ["Remote"]}


def test_getro_reads_every_page(web, monkeypatch):
    first = [_getro_item(i) for i in range(20)]
    page_data = {"props": {"pageProps": {"initialState": {
        "jobs": {"found": first, "total": 45}, "network": {"id": 77, "name": "Solana"}}}}}
    web.add_html("https://jobs.solana.com/jobs",
                 f"<script id=\"__NEXT_DATA__\" type=\"application/json\">{json.dumps(page_data)}</script>")
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json["page"]))
        start = json["page"] * 20
        items = [_getro_item(i) for i in range(start, min(start + 20, 45))]
        return FakeResponse(url, data={"results": {"jobs": items, "count": 45}})

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(w.time, "sleep", lambda s: None)
    jobs = w.scrape_solana_jobs()
    assert len(jobs) == 45
    assert calls[0][0] == "https://api.getro.com/api/v2/collections/77/search/jobs"
    j = jobs[0]
    assert j["company"] == "Helius" and j["source"] == "SolanaJobs"
    assert j["url"].startswith("https://jobs.solana.com/jobs/companies/helius/jobs/1000-engineer-0")
    assert j["apply_url"].startswith("https://jobs.ashbyhq.com/helius/")
    assert j["posted_at"] == "2026-01-01"


def test_getro_falls_back_to_html(web):
    web.add_html("https://jobs.solana.com/jobs",
                 "<a href='/companies/helius/jobs/1-rust-engineer'>Rust Engineer</a>")
    jobs = w.scrape_solana_jobs()
    assert [(j["title"], j["company"]) for j in jobs] == [("Rust Engineer", "Helius")]
