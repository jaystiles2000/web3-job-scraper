"""End-to-end runs in a temp folder, Hugo/jay_personal safety, backlog, Getro paging."""
import json
from datetime import datetime, timedelta

import pytest
import requests

import web3_job_scraper as w
from conftest import FakeResponse, job


# ---------------------------------------------------------------------------
# Hugo's description reading: unchanged except Ashby, which now works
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


def _serve_rust(web, jobs, text="Solana infrastructure in Rust."):
    for j in jobs:
        slug, jid = j["url"].split("/")[-2:]
        web.ashby_ad(slug, jid, text)


def _state(tmp_path):
    return json.loads((tmp_path / "feed_state.json").read_text())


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
    state = _state(tmp_path)
    assert state["jay_feed_version"] == w.JAY_FEED_VERSION
    assert state["patch_split_from"] == datetime.now().strftime("%Y-%m-%d")
    # These ads mention Solana, so they are Jay's (the Patch split) and not Hugo's.
    assert "No new jobs" in (tmp_path / "jobs_digest_hugo.txt").read_text()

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
    jobs[0]["posted_at"] = (datetime.now() - timedelta(days=70)).strftime("%Y-%m-%d")
    jobs.append({"title": "Rust Engineer 0", "company": "Helius", "url": "https://web3.career/rust-engineer-0-helius/9",
                 "source": "Web3.career", "location": ""})
    _serve_rust(web, jobs[:1])
    _run(tmp_path, monkeypatch, jobs)
    digest = (tmp_path / "jobs_digest.txt").read_text()
    assert digest.count("Rust Engineer 0") == 1
    assert "⏳ Struggling to hire: open since " in digest and "(2 months)" in digest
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
    assert j["url"] == "https://jobs.solana.com/companies/helius/jobs/1000-engineer-0"
    assert j["apply_url"].startswith("https://jobs.ashbyhq.com/helius/")
    assert j["posted_at"] == "2026-01-01"


def test_getro_falls_back_to_html(web):
    web.add_html("https://jobs.solana.com/jobs",
                 "<a href='/companies/helius/jobs/1-rust-engineer'>Rust Engineer</a>")
    jobs = w.scrape_solana_jobs()
    assert [(j["title"], j["company"]) for j in jobs] == [("Rust Engineer", "Helius")]


def test_hugo_ashby_reader_uses_the_board_feed(web):
    """Real Ashby answers 401 on the per-job API (the fake does too), so
    Hugo's reader now reads the company's board feed, once per company,
    without touching Jay's read budget."""
    ids = ["d64dd80a-8745-482e-9da3-797cf51b003b", "e9b7f265-ea29-40f9-91df-f38950d64526"]
    web.ashby_ad("phantom", ids[0], "Phantom is a wallet. We write Rust.")
    web.ashby_ad("phantom", ids[1], "Talent partner for our recruiting team.")
    first = {"title": "Backend Engineer", "company": "Phantom", "url": f"https://jobs.ashbyhq.com/phantom/{ids[0]}"}
    second = {"title": "People Partner", "company": "Phantom", "url": f"https://jobs.ashbyhq.com/phantom/{ids[1]}"}
    assert w._description_for(first) == "phantom is a wallet. we write rust."
    assert w._matches_hugo(dict(first)) is True
    assert w._description_for(second) == "talent partner for our recruiting team."
    assert web.requested.count("https://api.ashbyhq.com/posting-api/job-board/phantom") == 1
    assert not any(u.count("/") > 5 and "posting-api" in u for u in web.requested)  # no per-job calls
    assert w.JAY_FETCH_STATS["fetches"] == 0


def test_hugo_ashby_reader_unknown_job_gives_empty_text(web):
    web.ashby_ad("phantom", "d64dd80a-8745-482e-9da3-797cf51b003b", "Rust.")
    gone = {"url": "https://jobs.ashbyhq.com/phantom/00000000-0000-0000-0000-000000000000"}
    assert w._description_for(gone) == ""
    assert w._description_for({"url": "https://jobs.ashbyhq.com/nosuchboard/00000000-0000-0000-0000-000000000000"}) == ""


def test_ashby_board_feed_read_once_per_company(web):
    ids = ["11111111-0000-0000-0000-00000000000%d" % i for i in range(5)]
    for i in ids:
        web.ashby_ad("helius", i, "Solana and Rust.")
    jobs = [job(f"Role {n}", "Helius", f"https://jobs.ashbyhq.com/helius/{i}", "Direct") for n, i in enumerate(ids)]
    assert len(w.jay_select(jobs, {}, {}, {}, "2026-12-14")) == 5
    assert web.requested.count("https://api.ashbyhq.com/posting-api/job-board/helius") == 1


def test_getro_ad_without_text_reads_company_page(web):
    j = job("Engineer", "Someco", "https://jobs.solana.com/companies/someco/jobs/5-engineer", "SolanaJobs",
            apply_url="https://careers.someco.xyz/jobs/5")
    web.getro_job_page(j["url"], "", "Someco")
    web.jsonld_page("https://careers.someco.xyz/jobs/5", "Write Rust for our Solana programs.")
    assert len(w.jay_select([j], {}, {}, {}, "2026-12-14")) == 1


def test_read_order_puts_likely_roles_first():
    pool = ([job(f"Ops {i}", "A", f"https://jobs.theblockchainassociation.org/companies/a/jobs/{i}-ops",
                 "Blockchain Association") for i in range(3)]
            + [job("Ops", "B", "https://jobs.polychain.capital/companies/b/jobs/9-ops", "Polychain"),
               job("Designer", "C", "https://jobs.solana.com/companies/c/jobs/8-d", "SolanaJobs"),
               job("Rust Engineer", "D", "https://example.com/r", "Other")])
    order = [j["title"] + "|" + j["source"] for j in w.jay_read_order(pool)]
    assert order[0] == "Rust Engineer|Other"
    assert order[1] == "Designer|SolanaJobs"
    assert order[2] == "Ops|Polychain"
    assert order[-1].endswith("Blockchain Association")


def test_backlog_mode_continues_until_everything_read(web, tmp_path, monkeypatch):
    jobs = _rust_jobs(3)
    for j in jobs:
        j["title"] = j["title"].replace("Rust ", "")   # forces a full-ad read
    _serve_rust(web, jobs)
    monkeypatch.setattr(w, "JAY_MAX_DESCRIPTION_FETCHES", 0)
    _run(tmp_path, monkeypatch, jobs)
    first = _state(tmp_path)
    assert "jay_feed_version" not in first
    # The day the split began is kept, so Jay's roles from today stay his.
    assert first["patch_split_from"] == datetime.now().strftime("%Y-%m-%d")
    monkeypatch.setattr(w, "JAY_MAX_DESCRIPTION_FETCHES", 100)
    w.JAY_FETCH_STATS["over_budget"] = 0
    _run(tmp_path, monkeypatch, jobs)
    assert _state(tmp_path)["jay_feed_version"] == w.JAY_FEED_VERSION
    assert _state(tmp_path)["patch_split_from"] == first["patch_split_from"]


def test_old_solana_role_hidden_for_jay_and_not_sent_to_hugo(web, tmp_path, monkeypatch):
    """A Solana role is Jay's even when the 3-month rule hides it, so Hugo
    doesn't get it either."""
    _mark_upgraded(tmp_path)
    jobs = _rust_jobs(2)
    jobs[0]["posted_at"] = "2024-01-10"
    jobs[1]["posted_at"] = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")
    _serve_rust(web, jobs)
    _run(tmp_path, monkeypatch, jobs)
    jay = (tmp_path / "jobs_digest.txt").read_text()
    hugo = (tmp_path / "jobs_digest_hugo.txt").read_text()
    assert "Rust Engineer 0" not in jay and "Rust Engineer 1" in jay
    assert "Rust Engineer 0" not in hugo and "Rust Engineer 1" not in hugo
    seen = json.loads((tmp_path / "seen_jobs.json").read_text())
    assert w.make_seen_id("Rust Engineer 0", "Helius", "") in seen


def test_rust_role_with_no_solana_goes_to_hugo_not_jay(web, tmp_path, monkeypatch):
    _mark_upgraded(tmp_path)
    jobs = _rust_jobs(2)
    _serve_rust(web, jobs, text="Rust services for our blockchain.")
    _run(tmp_path, monkeypatch, jobs)
    assert "No new jobs" in (tmp_path / "jobs_digest.txt").read_text()
    hugo = (tmp_path / "jobs_digest_hugo.txt").read_text()
    assert "Rust Engineer 0" in hugo and "Rust Engineer 1" in hugo