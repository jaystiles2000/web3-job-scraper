"""The Patch split (Jay, 17 and 22 Dec 2026): "I keep Solana, Hugo gets
non-Solana Rust." Made-up company names only."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bd-watcher"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fill_patch  # noqa: E402
import patches as P  # noqa: E402
import send_telegram as st  # noqa: E402
import sheet as sh  # noqa: E402
import watch  # noqa: E402
import web3_job_scraper as w  # noqa: E402
from conftest import job  # noqa: E402
from fake_sheet import FakeSpreadsheet  # noqa: E402

TODAY = "2026-12-23"


def lookup(**values):
    return P.Lookup([{"Company": c.replace("_", " "), "Patch": v} for c, v in values.items()], [])


def select(jobs, seen=None, today=TODAY, catch_up=None):
    return w.jay_select(jobs, {} if seen is None else seen, {}, {}, today, catch_up=catch_up)


def titles(roles):
    return sorted((r["title"], r.get("company", "")) for r in roles)


def ashby(n):
    return f"https://jobs.ashbyhq.com/novachain/{n:08d}-0000-0000-0000-000000000000"


# ---------------------------------------------------------------------------
# The three routes to Jay
# ---------------------------------------------------------------------------

def test_any_role_at_a_patch_jay_company_reaches_jay_with_no_3_month_limit(web, monkeypatch):
    monkeypatch.setattr(w, "PATCHES", lookup(Nova_Chain="Jay"))
    j = job("Office Manager", "Nova Chain", ashby(1), "Direct", posted_at="2024-04-10")
    out = select([j])
    assert titles(out) == [("Office Manager", "Nova Chain")]
    assert out[0]["_struggling"] == "open since Apr 2024 (32 months)"
    assert web.requested == []          # no need to read the ad


def test_any_role_at_a_company_on_jobs_solana_com_reaches_jay(web, monkeypatch):
    board = job("Head of Marketing", "Kite Chain",
                "https://jobs.solana.com/companies/kite-chain/jobs/1-head-of-marketing", "SolanaJobs")
    elsewhere = job("Office Manager", "Kite Chain", "https://web3.career/office-manager-kite-chain/2", "Web3.career")
    monkeypatch.setattr(w, "SOLANA_BOARD_KEYS", {w.exact_company_key("Kite Chain")})
    assert titles(select([board, elsewhere])) == [("Head of Marketing", "Kite Chain"),
                                                  ("Office Manager", "Kite Chain")]


def test_a_company_marked_hugo_on_jobs_solana_com_keeps_only_its_solana_roles_for_jay(web, monkeypatch):
    monkeypatch.setattr(w, "PATCHES", lookup(Kite_Chain="Hugo"))
    rust = job("Backend Engineer", "Kite Chain",
               "https://jobs.solana.com/companies/kite-chain/jobs/3-backend-engineer", "SolanaJobs")
    web.getro_job_page(rust["url"], "Rust services for our exchange.", "Kite Chain")
    sol = job("Program Engineer", "Kite Chain",
              "https://jobs.solana.com/companies/kite-chain/jobs/4-program-engineer", "SolanaJobs")
    web.getro_job_page(sol["url"], "Write Solana programs for our exchange.", "Kite Chain")
    assert titles(select([rust, sol])) == [("Program Engineer", "Kite Chain")]
    assert rust["_jid"] in w.JAY_RUST_FOR_HUGO


def test_a_solana_mention_at_any_crypto_company_reaches_jay_with_the_3_month_rule(web):
    new = job("Backend Engineer", "Quill Protocol", "https://web3.career/backend-engineer-quill/5", "Web3.career",
              posted_at="2026-12-01")
    old = job("Data Engineer", "Quill Protocol", "https://web3.career/data-engineer-quill/6", "Web3.career",
              posted_at="2026-01-01")
    for j in (new, old):
        web.jsonld_page(j["url"], "Index Solana blocks for our DeFi protocol.", company="Quill Protocol")
    seen = {}
    assert titles(select([new, old], seen=seen)) == [("Backend Engineer", "Quill Protocol")]
    assert old["_jid"] in seen          # hidden and remembered, as before


def test_svm_counts_except_as_a_machine_learning_term():
    assert w.jay_solana_hits("Senior SVM Runtime Engineer") == {"svm"}
    assert w.jay_solana_hits("Train SVM and random forest models on market data.") == set()
    assert w.jay_solana_hits("Build on Anchor (Solana).") == {"anchor", "solana"}


# ---------------------------------------------------------------------------
# The catch-up attachment
# ---------------------------------------------------------------------------

def test_catch_up_holds_old_roles_at_jays_companies_he_wasnt_sent_lately(web, monkeypatch):
    monkeypatch.setattr(w, "PATCHES", lookup(Nova_Chain="Jay"))
    hidden = job("Rust Engineer", "Nova Chain", ashby(1), "Direct", posted_at="2026-01-05")
    sent_lately = job("Protocol Engineer", "Nova Chain", ashby(2), "Direct", posted_at="2026-09-01")
    sent_long_ago = job("Designer", "Nova Chain", ashby(3), "Direct", posted_at="2026-06-01")
    never_seen = job("Counsel", "Nova Chain", ashby(4), "Direct", posted_at="2025-05-01")
    fresh = job("SRE", "Nova Chain", ashby(5), "Direct", posted_at="2026-12-01")
    seen = {hidden["_jid"]: "2026-12-16",          # already over 3 months, so it was hidden, not sent
            sent_lately["_jid"]: "2026-11-30",     # 90 days old then, so it was sent, 23 days ago
            sent_long_ago["_jid"]: "2026-07-01"}   # sent, but over four weeks ago
    catch_up = []
    out = select([hidden, sent_lately, sent_long_ago, never_seen, fresh], seen=seen, catch_up=catch_up)
    assert titles(out) == [("SRE", "Nova Chain")]
    assert titles(catch_up) == [("Counsel", "Nova Chain"), ("Designer", "Nova Chain"), ("Rust Engineer", "Nova Chain")]
    assert all(r["_struggling"].startswith("open since") for r in catch_up)
    assert never_seen["_jid"] in seen


def test_without_the_catch_up_seen_roles_are_not_sent_again(web, monkeypatch):
    monkeypatch.setattr(w, "PATCHES", lookup(Nova_Chain="Jay"))
    hidden = job("Rust Engineer", "Nova Chain", ashby(1), "Direct", posted_at="2026-01-05")
    assert select([hidden], seen={hidden["_jid"]: "2026-12-16"}) == []


def _run(tmp_path, monkeypatch, jobs, **kw):
    monkeypatch.setattr(w, "SCRAPERS", [lambda: [dict(j) for j in jobs]])
    return w.run(base_dir=tmp_path, **kw)


def _pool():
    return [{"title": t, "company": c, "url": f"https://web3.career/{t.lower().replace(' ', '-')}-{i}/{i}",
             "source": "Web3.career", "location": "", "posted_at": p}
            for i, (t, c, p) in enumerate([("Office Manager", "Nova Chain", "2025-02-01"),
                                           ("Senior Rust Engineer", "Nova Chain", "2026-12-20"),
                                           ("Head of Growth", "Nova Chain", "2026-12-20"),
                                           ("Senior Rust Engineer", "Zephyr Labs", "2026-12-20")])]


def test_catch_up_is_sent_once_as_a_file(web, tmp_path, monkeypatch):
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION}))
    monkeypatch.setattr(w, "load_patches", lambda book: lookup(Nova_Chain="Jay", Zephyr_Labs="Hugo"))
    jobs = _pool()
    web.jsonld_page(jobs[3]["url"], "Rust for our L2 sequencer.", company="Zephyr Labs")
    _run(tmp_path, monkeypatch, jobs)
    catch_up = (tmp_path / "catch_up_jay.txt").read_text()
    assert "Office Manager" in catch_up and "open since Feb 2025" in catch_up
    jay = (tmp_path / "jobs_digest.txt").read_text()
    assert "Catch-up attached" in jay and "Office Manager" not in jay
    # Engineering first, everything else at the bottom.
    assert jay.index("Senior Rust Engineer") < jay.index("Other roles at Solana companies") < jay.index("Head of Growth")
    # Hugo gets the Rust role at the company that isn't Jay's, never Jay's own.
    hugo = (tmp_path / "jobs_digest_hugo.txt").read_text()
    assert "Zephyr Labs" in hugo and "Nova Chain" not in hugo
    assert json.loads((tmp_path / "feed_state.json").read_text())["jay_catch_up_sent"]
    _run(tmp_path, monkeypatch, jobs)
    assert not (tmp_path / "catch_up_jay.txt").exists()


def test_catch_up_waits_for_a_day_the_patch_column_can_be_read(web, tmp_path, monkeypatch):
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION}))
    _run(tmp_path, monkeypatch, _pool())
    assert not (tmp_path / "catch_up_jay.txt").exists()
    assert "jay_catch_up_sent" not in json.loads((tmp_path / "feed_state.json").read_text())
    assert "Patch column is unknown today" in (tmp_path / "jobs_digest.txt").read_text()


# ---------------------------------------------------------------------------
# Hugo's feed
# ---------------------------------------------------------------------------

def test_roles_jay_was_sent_since_the_split_stay_out_of_hugos_feed(monkeypatch):
    monkeypatch.setattr(w, "PATCH_SPLIT_FROM", "2026-12-23")
    j = job("Rust Engineer", "Zephyr Labs", "https://web3.career/rust-engineer-zephyr/9", "Web3.career")
    assert w.routes_to_jay(j, {j["_jid"]: "2026-12-23"}) is True
    # Sent under the old rule, with no Solana in sight: it can go to Hugo.
    assert w.routes_to_jay(j, {j["_jid"]: "2026-12-01"}) is False


def test_engineering_roles_come_first():
    for title in ("Senior Rust Engineer", "Smart Contract Auditor", "Head of Engineering", "SRE",
                  "Security Researcher", "CTO", "Data Scientist", "Solidity Developer", "Product Engineer"):
        assert w.is_engineering_role(title), title
    for title in ("Technical Recruiter", "Developer Relations Lead", "Sales Engineer", "Head of Growth",
                  "Brand Designer", "Counsel", "Product Lead, Developer Experience", "Senior Product Manager"):
        assert not w.is_engineering_role(title), title


# ---------------------------------------------------------------------------
# The watcher and the Sheet
# ---------------------------------------------------------------------------

ROW = {"Company": "Nova Chain", "Status": "watching", "Confidence": "high",
       "Careers URL": "https://jobs.ashbyhq.com/novachain"}


def test_the_watcher_skips_only_patch_hugo_rows():
    assert watch.watchable({**ROW, "Patch": "Jay"})
    assert watch.watchable({**ROW, "Patch": ""})        # until the fill step writes one
    assert watch.watchable({**ROW, "Patch": "check"})   # Solana roles only, until Jay decides
    assert not watch.watchable({**ROW, "Patch": "Hugo"})
    assert watch.not_watched_for_patch({**ROW, "Patch": "Hugo"})
    assert not watch.not_watched_for_patch({**ROW, "Patch": "check"})


def test_a_check_company_alerts_only_on_solana_roles():
    w.PATCHES = P.Lookup([{"Company": "Nova Chain", "Patch": "check"}], [])
    base = {"company": "Nova Chain", "source": "Direct", "url": "https://jobs.ashbyhq.com/novachain/1"}
    assert w.jay_company_route(base) == ""
    w.PATCHES = P.Lookup([{"Company": "Nova Chain", "Patch": "Jay"}], [])
    assert w.jay_company_route(base) == "b"


def _sheet(targets=(), clients=()):
    s = sh.Sheet(FakeSpreadsheet())
    s.targets().append(list(targets))
    s.clients().append(list(clients))
    return s


def test_a_patch_jay_typed_is_never_changed():
    s = _sheet([{"Company": "Nova Chain", "Patch": "Hugo"},
                {"Company": "Kite Chain", "Patch": "", "Patch evidence": ""}])
    counts = P.fill(s, lambda rec: (P.JAY, "on jobs.solana.com (same name)"),
                    lambda rec, lk: ("", ""), TODAY)
    recs = {r["Company"]: r for r in s.targets().records()}
    assert recs["Nova Chain"]["Patch"] == "Hugo" and recs["Nova Chain"]["Patch evidence"] == P.SET_BY_JAY
    assert recs["Kite Chain"]["Patch"] == "Jay"
    assert recs["Kite Chain"]["Patch evidence"] == "auto Jay: on jobs.solana.com (same name)"
    assert counts["Targets rows set to Jay"] == 1
    # The next run leaves both alone.
    again = P.fill(s, lambda rec: (P.HUGO, "no sign"), lambda rec, lk: ("", ""), TODAY)
    assert "Targets rows set to Hugo" not in again


def test_the_plan_tab_is_used_once():
    s = _sheet([{"Company": "Nova Chain"}], [{"Company": "Bolt Finance", "Status": "mine"}])
    plan = s.book.add_worksheet("Plan", 10, 5)
    plan.cells = [["Company", "Also known as", "Website", "Patch"],
                  ["Nova Chain", "", "", "Jay"],
                  ["Bolt", "Bolt Finance", "", "Jay"],
                  ["Quill Protocol", "", "quill.xyz", "Jay"]]
    counts = P.import_plan(s)
    assert counts["set on the Targets tab"] == 1 and counts["set on the Clients tab"] == 1
    assert counts["added to the Targets tab"] == 1
    added = [r for r in s.targets().records() if r["Company"] == "Quill Protocol"][0]
    assert added["Patch"] == "Jay" and added["Website"] == "https://quill.xyz"
    assert "Plan" not in s.book.tabs and P.PLAN_USED_TAB in s.book.tabs
    assert P.import_plan(s) is None


def test_the_review_list_names_jay_and_check_rows_check_first():
    s = _sheet([{"Company": "Nova Chain", "Patch": "Jay", "Patch evidence": "auto Jay: on jobs.solana.com"},
                {"Company": "Kite Chain", "Patch": "check", "Patch evidence": "auto check: no sign either way"},
                {"Company": "Zephyr Labs", "Patch": "Hugo"}])
    msgs = fill_patch.review_messages(s)
    text = "\n".join(msgs)
    assert "1 rows marked Jay and 1 marked check" in text
    assert text.index("Kite Chain") < text.index("Nova Chain") and "Zephyr Labs" not in text
    assert "—" not in text and ";" not in text


def test_the_lookup_takes_the_exact_name_first():
    lk = P.Lookup([{"Company": "Nova", "Patch": "Hugo"}, {"Company": "Nova Labs", "Patch": "Jay"}], [])
    assert lk.get("Nova") == "Hugo" and lk.get("Nova Labs") == "Jay"
    # Loose fallback only when the rows agree.
    assert lk.get("Nova Protocol") == ""
    assert P.Lookup([{"Company": "Kite Labs", "Patch": "Jay"}], []).get("Kite Protocol") == "Jay"


def test_hugo_tags_never_reach_the_committed_digest(web, tmp_path, monkeypatch):
    (tmp_path / "feed_state.json").write_text(json.dumps({"jay_feed_version": w.JAY_FEED_VERSION}))
    _run(tmp_path, monkeypatch, _pool())
    for name in ("jobs_digest.txt", "jobs_digest_hugo.txt"):
        text = (tmp_path / name).read_text()
        assert "🏷" not in text and st.TAG_CLIENT not in text
