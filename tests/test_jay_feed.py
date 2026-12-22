"""Jay's feed rules and the CLAUDE.md test cases (25 Nov to 13 Dec 2026)."""
import pytest

import web3_job_scraper as w
from conftest import job

TODAY = "2026-12-14"

HELIUS_PRIVACY = "fbe6a0fa-e4b1-4d3f-857c-01be00738d5f"
HELIUS_BACKEND = "2548cac4-348b-4103-8f8c-79c510fbd009"
HELIUS_STAFF = "fff1e597-ca3c-48aa-a171-d68c624419da"


def select(jobs, seen=None, checked=None, history=None, today=TODAY):
    return w.jay_select(jobs, {} if seen is None else seen, {} if checked is None else checked,
                        {} if history is None else history, today)


def titles(selected):
    return sorted((j["title"], j.get("company", "")) for j in selected)


# ---------------------------------------------------------------------------
# Keyword rules
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("Senior Rust Engineer", {"rust"}),
    ("We build trust with our partners", set()),
    ("Rust-based backend, Rust/Go", {"rust"}),
    ("Solana Program Engineer", {"solana"}),
    ("Store manager, Solana Beach, CA", set()),
    ("Leasing agent at the Shoppes at Solana", set()),
    ("SVM model for credit scoring", set()),
    ("Experience with the Anchor framework", {"anchor"}),
    ("anchor-lang and Rust", {"anchor", "rust"}),
    ("Rust/Anchor programs", {"anchor", "rust"}),
    ("You will anchor the team", set()),
    ("Anchorage Digital is hiring a compliance analyst", set()),
    ("Anchor Protocol alumni welcome", set()),
    ("Write on-chain programs in Anchor for Solana. Also do code review.", {"anchor", "solana"}),
])
def test_keyword_hits(text, expected):
    assert w.jay_keyword_hits(text) == expected


def test_company_name_is_never_searched(web):
    """Anchor Co-Living matched 'anchor' in the old feed."""
    j = job("Live-In Care Coordinator", "Anchor Co-Living",
            "https://www.linkedin.com/jobs/view/live-in-care-coordinator-at-anchor-co-living-4495440314",
            "LinkedIn")
    web.add_html(j["url"], "<div class='show-more-less-html__markup'>Care home role, help residents daily.</div>")
    assert select([j]) == []


def test_rust_alone_no_longer_reaches_jay(web):
    """The Patch split (Jay, 17 Dec 2026): a Rust role at a company that isn't
    one of Jay's Solana companies goes to Hugo, even with crypto in the ad."""
    plain = job("Backend Engineer", "Healthco", "https://talent.octopusventures.com/companies/healthco/jobs/1-backend",
                "Octopus Ventures")
    web.getro_job_page(plain["url"], "Rust services for patient records.", "Healthco")
    crypto = job("Backend Engineer", "Chainco", "https://talent.octopusventures.com/companies/chainco/jobs/2-backend",
                 "Octopus Ventures")
    web.getro_job_page(crypto["url"], "Rust services for our blockchain settlement layer.", "Chainco")
    assert select([plain, crypto]) == []
    assert crypto["_jid"] in w.JAY_RUST_FOR_HUGO


def test_solana_needs_crypto_context(web):
    """A Solana mention on a generalist VC board is only kept if the ad shows crypto."""
    crypto = job("Backend Engineer", "Chainco", "https://talent.octopusventures.com/companies/chainco/jobs/2-backend",
                 "Octopus Ventures")
    web.getro_job_page(crypto["url"], "Build our Solana settlement layer.", "Chainco")
    assert titles(select([crypto])) == [("Backend Engineer", "Chainco")]


def test_crypto_only_board_gives_context(web):
    j = job("Backend Engineer", "Someco", "https://jobs.solana.com/companies/someco/jobs/3-backend", "SolanaJobs")
    web.getro_job_page(j["url"], "Strong Rust skills needed.", "Someco")
    assert len(select([j])) == 1


# ---------------------------------------------------------------------------
# Must disappear
# ---------------------------------------------------------------------------

def test_wrong_boards_are_not_scraped():
    boards = w.CRYPTO_COMPANIES_ASHBY + w.CRYPTO_COMPANIES_LEVER + w.CRYPTO_COMPANIES_GREENHOUSE
    slugs = {(c, s) for c, s in boards}
    assert ("Render Network", "render") not in slugs
    assert ("Zeta Markets", "zeta") not in slugs
    assert ("Sonic SVM", "sonic") not in slugs
    for bare in ("render", "zeta", "sonic"):
        assert bare not in w.SOLANA_ECOSYSTEM_COMPANIES


@pytest.mark.parametrize("title,company,url,setup", [
    ("Paid Media Manager", "Render Network", "https://jobs.ashbyhq.com/render/566c3a20-bfc3-4ba0-a6f4-d378e05a5525",
     lambda web: web.ashby_ad("render", "566c3a20-bfc3-4ba0-a6f4-d378e05a5525", "Render is the cloud for developers.")),
    ("Senior Director of Engineering, Runtime", "Render Network",
     "https://jobs.ashbyhq.com/render/e95722d4-2c08-42d7-840c-3f718cb515fd",
     lambda web: web.ashby_ad("render", "e95722d4-2c08-42d7-840c-3f718cb515fd", "Lead our cloud runtime team.")),
    ("Senior Manager Legal", "Zeta Markets", "https://jobs.lever.co/zeta/17bc3788-4101-4c32-b852-6a1650115b46",
     lambda web: web.lever_ad("zeta", "17bc3788-4101-4c32-b852-6a1650115b46", "Zeta is a banking tech company.")),
    ("Plant Closeout Specialist", "Sonic SVM", "https://job-boards.greenhouse.io/sonic/jobs/4392689",
     lambda web: web.greenhouse_ad("sonic", "4392689", "Close out construction projects at our plants.")),
])
def test_old_noise_disappears_even_if_it_slipped_back_in(web, title, company, url, setup):
    """Even if a wrong-company ad reached the pool another way, the allowlist
    shortcut is gone, so it needs Solana or Rust in the ad itself."""
    setup(web)
    assert select([job(title, company, url, "Direct")]) == []


# ---------------------------------------------------------------------------
# Must stay
# ---------------------------------------------------------------------------

def test_helius_privacy_role_shown_once_with_copies_merged(web):
    ats = job("Senior Rust Engineer, Privacy", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct")
    web.ashby_ad("helius", HELIUS_PRIVACY, "Helius is the leading Solana RPC platform. Rust required.")
    w3c = job("Senior Rust Engineer Privacy", "Helius", "https://web3.career/senior-rust-engineer-privacy-helius/156534",
              "Web3.career")
    defi = job("Senior Rust Engineer, Privacy", "", "https://defi-jobs.xyz/jobs/33474630", "DeFiJobsXYZ")
    web.jsonld_page(defi["url"], "Helius builds Solana infrastructure. Senior Rust engineer.", company="Helius")
    out = select([w3c, defi, ats])
    assert len(out) == 1
    kept = out[0]
    assert kept["url"].startswith("https://jobs.ashbyhq.com/helius/")
    assert kept["also_on"] == ["defi-jobs.xyz", "web3.career"]


def test_helius_backend_roles_stay(web):
    jobs = [
        job("Senior Backend Engineer, Data Platform", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_BACKEND}", "Direct"),
        job("Staff Backend Engineer, Data Platform", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_STAFF}", "Direct"),
    ]
    web.ashby_ad("helius", HELIUS_BACKEND, "Build data pipelines over Solana blocks in Rust.")
    web.ashby_ad("helius", HELIUS_STAFF, "Own our Solana data platform.")
    assert len(select(jobs)) == 2


def test_delphi_blockchain_engineer_stays(web):
    j = job("Blockchain Engineer", "Solana",
            "https://jobs.delphiventures.io/jobs/companies/solana-2/jobs/100834870-blockchain-engineer",
            "Delphi Ventures")
    web.getro_job_page(j["url"], "Work on Solana validator client performance.", "Solana Foundation")
    out = select([j])
    assert titles(out) == [("Blockchain Engineer", "Solana")]


def test_zama_shown_once_with_copies_merged(web):
    cjl = job("Solana Program Engineer", "Zama", "https://cryptojobslist.com/jobs/solana-program-engineer-remote-at-zama",
              "CryptoJobsList")
    w3c = job("Solana Program Engineer", "Zama", "https://web3.career/solana-program-engineer-zama/156736", "Web3.career")
    out = select([cjl, w3c])
    assert len(out) == 1
    assert out[0]["also_on"]


def test_solana_developer_gets_company_filled_in(web):
    j = job("Solana Developer - Within European timezone", "",
            "https://www.cryptojobs.com/job/solana-developer-within-european-timezone-4659", "CryptoJobs.com")
    web.jsonld_page(j["url"], "Build Solana programs in Rust.", company="Example Chain Ltd")
    out = select([j])
    assert len(out) == 1
    assert out[0]["company"] == "Example Chain Ltd"


# ---------------------------------------------------------------------------
# Keep only if the full ad mentions Solana or Rust
# ---------------------------------------------------------------------------

KEEP_IF = [
    ("Creative Operations Manager", "Phantom", "https://jobs.ashbyhq.com/phantom/d64dd80a-8745-482e-9da3-797cf51b003b"),
    ("Junior Brand Designer", "Phantom", "https://jobs.ashbyhq.com/phantom/e9b7f265-ea29-40f9-91df-f38950d64526"),
    ("People Ops Generalist", "Helius", "https://jobs.ashbyhq.com/helius/0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"),
    ("Infrastructure Engineer", "Privy", "https://cryptojobslist.com/jobs/infrastructure-engineer-privy-new-york-at-privy"),
    ("Social & Content Marketing, Stripe Crypto", "Privy",
     "https://cryptojobslist.com/jobs/social-content-marketing-stripe-new-york-at-privy"),
    ("Account Executive", "Turnkey", "https://www.linkedin.com/jobs/view/account-executive-at-turnkey-4496367710"),
    ("Senior Backend Engineer (Ondo Stocks)", "Ondo Finance",
     "https://www.linkedin.com/jobs/view/senior-backend-engineer-ondo-stocks-at-ondo-finance-4498309953"),
    ("Data Scientist", "Solana", "https://jobs.delphiventures.io/jobs/companies/solana-2/jobs/100753863-data-scientist"),
]


def _serve(web, url, text):
    if "ashbyhq" in url:
        slug, jid = url.rstrip("/").split("/")[-2:]
        web.ashby_ad(slug, jid, text)
    elif "linkedin" in url:
        web.add_html(url, f"<div class='show-more-less-html__markup'>{text}</div>")
    elif "/companies/" in url:
        web.getro_job_page(url, text, "Org")
    else:
        web.jsonld_page(url, text)


@pytest.mark.parametrize("title,company,url", KEEP_IF)
def test_keep_only_if_ad_mentions_solana_or_rust(web, title, company, url):
    source = {"cryptojobslist": "CryptoJobsList", "linkedin": "LinkedIn",
              "delphi": "Delphi Ventures"}.get(next((k for k in ("cryptojobslist", "linkedin", "delphi") if k in url), ""),
                                               "Direct")
    _serve(web, url, "Our crypto wallet team is growing. You will run campaigns and events.")
    checked = {}
    assert select([job(title, company, url, source)], checked=checked) == []
    assert len(checked) == 1, "should be dropped because the ad was read, not because it failed"

    w._JAY_DESC_CACHE.clear()
    w._ASHBY_BOARDS.clear()
    _serve(web, url, "Our crypto team builds on Solana and writes Rust.")
    assert len(select([job(title, company, url, source)])) == 1


# ---------------------------------------------------------------------------
# Seen, checked, struggling to hire
# ---------------------------------------------------------------------------

def test_seen_roles_are_not_resent_and_copies_are_marked(web):
    ats = job("Senior Rust Engineer, Privacy", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct")
    web.ashby_ad("helius", HELIUS_PRIVACY, "Solana and Rust.")
    seen = {ats["_jid"]: "2026-12-01"}
    w3c = job("Senior Rust Engineer Privacy", "Helius", "https://web3.career/senior-rust-engineer-privacy-helius/1",
              "Web3.career")
    assert select([ats, w3c], seen=seen) == []
    assert w3c["_jid"] in seen


def test_rejected_ads_are_not_reread_for_a_month(web):
    j = job("Account Executive", "Turnkey", "https://jobs.ashbyhq.com/turnkey/11111111-2222-3333-4444-555555555555",
            "Direct")
    web.ashby_ad("turnkey", "11111111-2222-3333-4444-555555555555", "Sell our crypto wallet infrastructure.")
    checked = {}
    assert select([j], checked=checked) == []
    assert checked == {j["_jid"]: TODAY}
    web.requested.clear()
    w._JAY_DESC_CACHE.clear()
    assert select([j], checked=checked, today="2026-12-20") == []
    assert web.requested == []


def test_unreadable_ad_is_retried_next_run(web):
    j = job("Marketing Lead", "", "https://web3.career/marketing-lead/1", "Web3.career")
    checked = {}
    assert select([j], checked=checked) == []
    assert checked == {}


def test_struggling_to_hire_two_to_three_months(web):
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct",
            posted_at="2026-10-01")
    out = select([j])
    assert out[0]["_struggling"] == "open since Oct 2026 (2 months)"


def test_recent_role_has_no_struggling_flag(web):
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct",
            posted_at="2026-11-20")
    assert select([j])[0]["_struggling"] == ""


# ---------------------------------------------------------------------------
# Roles posted over 3 months ago never show
# ---------------------------------------------------------------------------

def test_role_older_than_three_months_hidden_and_remembered(web):
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct",
            posted_at="2026-04-01")
    seen, history = {}, {}
    assert select([j], seen=seen, history=history) == []
    assert seen == {j["_jid"]: TODAY}
    assert history[j["_jid"]]["ats"] == f"ashby:helius:{HELIUS_PRIVACY}"
    # Next day: not looked at again.
    web.requested.clear()
    assert select([j], seen=seen, history=history, today="2026-12-15") == []


def test_exactly_three_months_still_shows(web):
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct",
            posted_at="2026-09-15")
    assert len(select([j])) == 1


def test_role_with_no_posting_date_is_shown(web):
    j = job("Solana Developer", "Acme Chain", "https://web3.career/solana-developer-acme/5", "Web3.career")
    web.jsonld_page(j["url"], "Solana programs in Rust.", company="Acme Chain")
    seen = {}
    out = select([j], seen=seen)
    assert len(out) == 1 and out[0]["_struggling"] == ""


def test_old_copy_makes_the_merged_role_old(web):
    """A role still listed on a VC board since 2024 is old even if another
    site copied it last week."""
    fresh = job("Senior Rust Engineer", "Kite Chain", "https://web3.career/senior-rust-engineer-kite/7", "Web3.career",
                posted_at="2026-12-01")
    stale = job("Senior Rust Engineer", "Kite Chain", "https://jobs.dragonfly.xyz/companies/kite/jobs/42-senior-rust-engineer",
                "Dragonfly", posted_at="2024-12-01")
    web.jsonld_page(fresh["url"], "Rust at a Solana RPC company.", company="Kite Chain")
    web.getro_job_page(stale["url"], "Rust at a Solana RPC company.", "Kite Chain")
    assert select([fresh, stale]) == []


def test_repost_of_old_role_sent_once_then_not_again(web):
    old_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct",
            posted_at="2026-04-01")
    seen = {j["_jid"]: "2026-05-01"}
    history = {j["_jid"]: {"first_seen": "2026-05-01", "ats": f"ashby:helius:{old_id}"}}
    out = select([j], seen=seen, history=history)
    assert len(out) == 1
    assert out[0]["_struggling"] == "reposted, first posted Apr 2026"
    assert select([j], seen=seen, history=history, today="2026-12-15") == []


def test_dry_run_report_says_why_old_roles_drop(web, tmp_path):
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct",
            posted_at="2026-04-01")
    w._write_dry_run_report([j], tmp_path, TODAY)
    report = (tmp_path / "jay_report.txt").read_text()
    assert "KEPT after merging duplicates: 0" in report
    assert "DROP  | posted 2026-04-01, older than 3 months | Senior Solana Engineer" in report


def test_struggling_to_hire_repost(web):
    old_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    j = job("Senior Solana Engineer", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct")
    seen = {j["_jid"]: "2026-10-01"}
    history = {j["_jid"]: {"first_seen": "2026-10-01", "ats": f"ashby:helius:{old_id}"}}
    out = select([j], seen=seen, history=history)
    assert len(out) == 1 and out[0]["_struggling"] == "reposted"
    assert select([j], seen=seen, history=history, today="2026-12-15") == []
    assert history[j["_jid"]]["ats"] == f"ashby:helius:{HELIUS_PRIVACY}"
    # Same ad again tomorrow: not resent.
    assert select([j], seen=seen, history=history, today="2026-12-15") == []


def test_linkedin_sign_in_wall_is_flagged_not_bypassed(web):
    j = job("Rust/Anchor Developer", "Someco", "https://www.linkedin.com/jobs/view/rust-anchor-developer-at-someco-123",
            "LinkedIn")
    web.add_html(j["url"], "<html>Sign in</html>", final_url="https://www.linkedin.com/authwall?trk=x")
    out = select([j])
    assert len(out) == 1 and out[0]["_check_by_hand"]
    assert web.requested == [j["url"]]  # one polite try, no retries or workarounds


# ---------------------------------------------------------------------------
# Stale listings: closed on the company's own board
# ---------------------------------------------------------------------------

def test_getro_listing_closed_on_ashby_is_dropped(web):
    web.ashby_ad("helius", "22222222-0000-0000-0000-000000000000", "Another open Solana role.")
    j = job("Rust Engineer", "Helius", "https://jobs.solana.com/companies/helius/jobs/7-rust-engineer", "SolanaJobs",
            apply_url="https://jobs.ashbyhq.com/helius/33333333-0000-0000-0000-000000000000")
    web.getro_job_page(j["url"], "Old copy: Rust and Solana.", "Helius")
    checked = {}
    assert select([j], checked=checked) == []
    assert checked == {j["_jid"]: TODAY}


def test_getro_listing_closed_on_greenhouse_is_dropped(web):
    j = job("Rust Engineer", "Someco", "https://jobs.solana.com/companies/someco/jobs/8-rust-engineer", "SolanaJobs",
            apply_url="https://job-boards.greenhouse.io/someco/jobs/999")
    web.getro_job_page(j["url"], "Old copy: Rust and Solana.", "Someco")
    assert select([j]) == []


def test_getro_listing_open_on_greenhouse_is_kept(web):
    j = job("Engineer", "Someco", "https://jobs.solana.com/companies/someco/jobs/9-engineer", "SolanaJobs",
            apply_url="https://job-boards.greenhouse.io/someco/jobs/1000")
    web.add_json("https://boards-api.greenhouse.io/v1/boards/someco/jobs/1000",
                 {"content": "&lt;p&gt;Solana programs in Rust.&lt;/p&gt;", "first_published": "2026-11-01T00:00:00Z"})
    out = select([j])
    assert len(out) == 1 and out[0]["posted_at"] == "2026-11-01"


def test_self_hosted_greenhouse_ad_is_read(web):
    """Coinbase-style: ad lives on the company site, Greenhouse has the text."""
    j = job("Software Engineer", "Coinbase", "https://www.coinbase.com/careers/positions/555", "Direct",
            apply_url="https://job-boards.greenhouse.io/coinbase/jobs/555")
    web.add_json("https://boards-api.greenhouse.io/v1/boards/coinbase/jobs/555",
                 {"content": "&lt;p&gt;Build Solana staking in Rust.&lt;/p&gt;"})
    assert len(select([j])) == 1


# ---------------------------------------------------------------------------
# Copies with no company name that can't be read (defi-jobs.xyz in real life)
# ---------------------------------------------------------------------------

def test_unreadable_no_company_copies_merge_on_specific_title(web):
    # defi-jobs.xyz pages build in the browser, so the reader gets nothing.
    w3c = job("Senior Rust Engineer Privacy", "Helius 📍 United States",
              "https://web3.career/senior-rust-engineer-privacy-helius/156534", "Web3.career")
    web.jsonld_page(w3c["url"], "Helius builds Solana infrastructure in Rust.", company="Helius")
    defi1 = job("Senior Rust Engineer, Privacy", "", "https://defi-jobs.xyz/jobs/33474630", "DeFiJobsXYZ")
    defi2 = job("Senior Rust Engineer, Privacy", "", "https://defi-jobs.xyz/jobs/33473598", "DeFiJobsXYZ")
    for d in (defi1, defi2):
        web.add_html(d["url"], "<html><title>Crypto Jobs</title><body>loading</body></html>")
    out = select([defi1, w3c, defi2])
    assert len(out) == 1
    assert out[0]["company"].startswith("Helius")
    assert out[0]["also_on"] == ["defi-jobs.xyz"]


def test_no_company_copy_not_merged_when_two_companies_share_the_title(web):
    helius = job("Senior Rust Engineer, Data Platform", "Helius", "https://web3.career/a-helius/1", "Web3.career")
    other = job("Senior Rust Engineer, Data Platform", "Acme Chain", "https://web3.career/a-acme/2", "Web3.career")
    for j in (helius, other):
        web.jsonld_page(j["url"], "Solana infrastructure in Rust.", company=j["company"])
    defi = job("Senior Rust Engineer, Data Platform", "", "https://defi-jobs.xyz/jobs/1", "DeFiJobsXYZ")
    web.add_html(defi["url"], "<html><body>loading</body></html>")
    out = select([helius, other, defi])
    # The unreadable copy joins neither role, and on its own it waits until its ad can be read.
    assert len(out) == 2 and all(o["also_on"] == [] for o in out)


def test_short_title_with_no_company_is_never_merged_by_title(web):
    acme = job("Rust Engineer", "Acme Chain", "https://web3.career/rust-acme/3", "Web3.career")
    web.jsonld_page(acme["url"], "Solana programs in Rust.", company="Acme Chain")
    defi1 = job("Rust Engineer", "", "https://defi-jobs.xyz/jobs/2", "DeFiJobsXYZ")
    defi2 = job("Rust Engineer", "", "https://defi-jobs.xyz/jobs/3", "DeFiJobsXYZ")
    for d in (defi1, defi2):
        web.add_html(d["url"], "<html><body>loading</body></html>")
    out = select([acme, defi1, defi2])
    assert len(out) == 1 and out[0]["also_on"] == []


def test_pay_note_ignored_when_comparing_titles():
    assert (w.normalise_title("Staff Solana Program Engineer ($300 - $500k salary)")
            == w.normalise_title("Staff Solana Program Engineer"))
    assert w.normalise_title("Engineer (Rust)") == "engineer rust"


def test_garbled_list_title_replaced_by_the_ads_own_title(web):
    garbled = ("#060Kraken ExchangeSenior Software Engineer - Rust - BackendKraken is a mission-focused "
               "company rooted in crypto values.RustCompetitiveRemote · 131d")
    j = job(garbled, "", "https://blockchain.works-hub.com/jobs/remote-senior-software-engineer-rust-backend-364",
            "BlockchainWorks")
    web.jsonld_page(j["url"], "Build Kraken's crypto exchange backend in Rust, with Solana staking.", company="Kraken",
                    title="Senior Software Engineer - Rust - Backend")
    out = select([j])
    assert titles(out) == [("Senior Software Engineer - Rust - Backend", "Kraken")]


def test_short_garbled_title_with_list_number_is_replaced(web):
    j = job("#081HeliusSenior Backend EngineerThe Best Solana RPCsRustSolanaCompetitiveRemote · 131d", "",
            "https://blockchain.works-hub.com/jobs/remote-senior-backend-engineer-342", "BlockchainWorks")
    web.jsonld_page(j["url"], "Solana RPC backend in Rust.", company="Helius", title="Senior Backend Engineer")
    assert titles(select([j])) == [("Senior Backend Engineer", "Helius")]


def test_normal_title_is_kept_even_if_the_ad_words_it_differently(web):
    j = job("Senior Rust Engineer", "", "https://cryptojobslist.com/jobs/senior-rust-engineer-at-acme", "CryptoJobsList")
    web.jsonld_page(j["url"], "Rust for our Solana programs.", company="Acme Chain", title="Sr. Rust Eng (Remote)")
    assert titles(select([j])) == [("Senior Rust Engineer", "Acme Chain")]


# ---------------------------------------------------------------------------
# Tidying company names and titles from site readers
# ---------------------------------------------------------------------------

def test_web3career_location_in_company_does_not_block_merge(web):
    ats = job("Senior Rust Engineer, Privacy", "Helius", f"https://jobs.ashbyhq.com/helius/{HELIUS_PRIVACY}", "Direct")
    web.ashby_ad("helius", HELIUS_PRIVACY, "Helius is the leading Solana RPC platform. Rust required.")
    w3c = job("Senior Rust Engineer Privacy", "Helius 📍 United States",
              "https://web3.career/senior-rust-engineer-privacy-helius/156534", "Web3.career")
    out = select([w3c, ats])
    assert len(out) == 1
    assert out[0]["company"] == "Helius"
    assert out[0]["also_on"] == ["web3.career"]


@pytest.mark.parametrize("company,title,expected_company,expected_location", [
    ("Phaxis 📍 Charlotte, NC, United States", "Security Lead", "Phaxis", "Charlotte, NC, United States"),
    ("Matter Labs Senior Software Engineer Production", "Senior Software Engineer, Production", "Matter Labs", ""),
    ("Spruceid Seniorstaff Forward Deployed Engineer Mobile", "Senior/Staff Forward-Deployed Engineer (Mobile)",
     "Spruceid", ""),
    ("Rust Labs", "Rust Labs", "Rust Labs", ""),
    ("Helius", "Senior Rust Engineer", "Helius", ""),
])
def test_tidy_company(company, title, expected_company, expected_location):
    j = {"title": title, "company": company, "location": ""}
    w.tidy_jay_job(j)
    assert (j["company"], j["location"]) == (expected_company, expected_location)


def test_tidy_fixes_broken_characters_in_title():
    j = {"title": "Rust Blockchain Developer â€” Autheo", "company": "Autheo"}
    w.tidy_jay_job(j)
    assert j["title"] == "Rust Blockchain Developer — Autheo"
    j = {"title": "Ingeniero de código Rust", "company": "Acme"}
    w.tidy_jay_job(j)
    assert j["title"] == "Ingeniero de código Rust"


@pytest.mark.parametrize("title,url,expected", [
    ("Data Platm Product Analytics Engineer",
     "https://web3.career/data-platform-product-analytics-engineer-animocabrands/156852",
     "Data Platform Product Analytics Engineer"),
    ("100% Remote Inmation Security Lead",
     "https://web3.career/100-remote-information-security-lead-neobank-phaxis/156813",
     "100% Remote Information Security Lead"),
    ("Senior Rust Engineer", "https://web3.career/senior-rust-engineer-helius/1", "Senior Rust Engineer"),
    ("Data Platm Engineer", "https://cryptojobslist.com/jobs/data-platform-engineer", "Data Platm Engineer"),
])
def test_web3career_missing_for_repaired_from_link(title, url, expected):
    j = {"title": title, "company": "Acme", "url": url}
    w.tidy_jay_job(j)
    assert j["title"] == expected
