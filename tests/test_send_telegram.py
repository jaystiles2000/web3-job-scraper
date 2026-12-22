"""Tagging at send time. Uses made-up company names only."""
import send_telegram as st
from company_names import exact_company_key, normalise_company

CLIENTS = """Acme Labs
Bolt Protocol, mine
Cobalt Finance, past
Dune Network, lapsed
Echo.xyz
the Fern Foundation
Gale, past
Gale, mine
Hx
IO.net
Nova Labs
Nova Systems, past
"""
TARGETS = """Bolt
Dune
Kite Trading
Echo
Nova
"""


def test_normalise_company():
    assert normalise_company("Helius Labs") == normalise_company("helius")
    assert normalise_company("Pyth Network") == normalise_company("Pyth")
    assert normalise_company("LI.FI") == normalise_company("lifi")
    assert normalise_company("Alchemy.xyz") == normalise_company("Alchemy")
    assert normalise_company("IO.net") == "ionet"
    assert normalise_company("The Sandbox") == normalise_company("Sandbox")
    assert normalise_company("Labs") == "labs"
    assert normalise_company("código") == normalise_company("Codigo")


def test_tags():
    t = st.Tagger(CLIENTS, TARGETS)
    assert t.tag_for("ACME") == st.TAG_CLIENT
    assert t.tag_for("acme labs inc") == st.TAG_CLIENT
    assert t.tag_for("Bolt") == st.TAG_TARGET             # exact target line beats "Bolt Protocol"
    assert t.tag_for("Bolt Protocol") == st.TAG_MY_CLIENT
    assert t.tag_for("Bolt Protocol, Inc.") == st.TAG_MY_CLIENT
    assert t.tag_for("Cobalt") == st.TAG_PAST_CLIENT
    assert t.tag_for("Dune") == st.TAG_TARGET             # lapsed client = target
    assert t.tag_for("Echo") == st.TAG_CLIENT             # Echo.xyz and Echo: same exact name, client wins
    assert t.tag_for("Fern") == st.TAG_CLIENT
    assert t.tag_for("Gale") == st.TAG_MY_CLIENT          # several lines, most specific wins
    assert t.tag_for("Kite Trading") == st.TAG_TARGET
    assert t.tag_for("Kite") == st.TAG_NEW                # whole name only
    assert t.tag_for("Hxro") == st.TAG_NEW                # never "contains"
    assert t.tag_for("") == st.TAG_NEW


def test_exact_company_key():
    assert exact_company_key("Nova Labs") == "novalabs"
    assert exact_company_key("Nova Labs, Inc.") == "novalabs"
    assert exact_company_key("NOVA labs ltd") == "novalabs"
    assert exact_company_key("Nova") == "nova"
    assert exact_company_key("Echo.xyz") == "echo"
    assert exact_company_key("The Nova Foundation") == "novafoundation"


def test_exact_name_first():
    # A current client "Nova Labs", a past client "Nova Systems" and a
    # different company "Nova" on the target list. Each keeps its own tag.
    t = st.Tagger(CLIENTS, TARGETS)
    assert t.tag_for("Nova Labs") == st.TAG_CLIENT
    assert t.tag_for("nova labs inc") == st.TAG_CLIENT
    assert t.tag_for("Nova") == st.TAG_TARGET
    assert t.tag_for("Nova Systems") == st.TAG_PAST_CLIENT
    # No exact line: falls back to the loose match, where a client wins.
    assert t.tag_for("Nova Protocol") == st.TAG_CLIENT
    assert t.tag_for("Bolt Labs") == st.TAG_MY_CLIENT


def test_no_secrets_means_everything_new():
    t = st.Tagger("", "")
    text, counts = t.tag_digest("<b>Role</b>\n🏢 Acme\n🔗 https://x\n")
    assert "🏷 NEW" in text and counts == {st.TAG_NEW: 1}


def test_tag_digest_only_adds_lines():
    t = st.Tagger(CLIENTS, TARGETS)
    body = "🆕 <b>Jobs</b>\n\n<b>Rust Engineer</b>\n🏢 Acme &amp; Co\n🔗 https://a\n\n<b>Dev</b>\n🏢 Dune\n🔗 https://b\n"
    text, counts = t.tag_digest(body)
    assert text.replace("🏷 NEW\n", "").replace("🏷 TARGET\n", "") == body
    assert counts == {st.TAG_NEW: 1, st.TAG_TARGET: 1}


def test_jay_and_hugo_are_tagged_not_the_market_map():
    t = st.Tagger(CLIENTS, TARGETS)
    body = "<b>Role</b>\n🏢 Acme Labs\n🔗 https://x"
    assert st.prepare("jay_personal", body, t)[0] == body
    assert "🏷 CLIENT (check owner before contacting)" in st.prepare("jay", body, t)[0]
    assert "🏷 CLIENT (check owner before contacting)" in st.prepare("hugo", body, t)[0]


def test_hugo_sees_jays_own_clients_and_no_new_tag():
    t = st.Tagger(CLIENTS, TARGETS)
    text = st.prepare("hugo", "Role\n🏢 Bolt Protocol\nRole\n🏢 Zephyr Chain\nRole\n🏢 Nova", t)[0]
    assert "🏷 JAY'S CLIENT" in text and "MY CLIENT" not in text
    assert "🏷 TARGET" in text and "NEW" not in text
    assert text.count("🏷") == 2
    # Jay still sees his own label.
    assert "🏷 MY CLIENT" in st.prepare("jay", "Role\n🏢 Bolt Protocol", t)[0]


def test_loose_name_match_says_check_and_never_joins_the_watch_list():
    """Jay, 17 Dec 2026: a short name matched a longer client name. Only the
    exact name on the Clients tab gives the tag without "check"."""
    t = st.Tagger(CLIENTS, TARGETS)
    text, counts = st.prepare("jay", "Role\n🏢 Acme\nRole\n🏢 Cobalt\nRole\n🏢 Cobalt Finance", t)
    assert "🏷 CLIENT (check)" in text
    assert "🏷 PAST CLIENT (check)" in text
    assert counts[st.TAG_PAST_CLIENT] == 2
    assert t.last_names[st.TAG_PAST_CLIENT] == {"Cobalt Finance"}
    assert st.prepare("hugo", "Role\n🏢 Bolt Labs", t)[0].endswith("🏷 JAY'S CLIENT (check)")
    assert t.label("Acme") == "CLIENT (check)" and t.tag_for("Acme") == st.TAG_CLIENT


def test_main_prints_counts_only(tmp_path, monkeypatch, capsys):
    (tmp_path / "jobs_digest.txt").write_text("<b>Role</b>\n🏢 Acme\n🔗 https://x\n")
    (tmp_path / "backlog_jay.txt").write_text("Role\n🏢 Acme\n")
    sent = []
    monkeypatch.setattr(st, "_post", lambda url, data, ct: sent.append((url, data)))
    monkeypatch.setattr(st.time, "sleep", lambda s: None)
    monkeypatch.setenv("TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setenv("PLEXUS_CLIENTS", CLIENTS)
    monkeypatch.setenv("PLEXUS_TARGETS", TARGETS)
    st.main(tmp_path)
    out = capsys.readouterr().out
    assert "Acme" not in out and "CLIENT (" not in out
    assert "1 CLIENT" in out
    assert sent[0][0].endswith("/sendMessage") and b"CLIENT" in sent[0][1]
    assert sent[1][0].endswith("/sendDocument") and b"CLIENT" in sent[1][1]
    # The committed file itself is untouched.
    assert "🏷" not in (tmp_path / "jobs_digest.txt").read_text()


def _feed_with_sheet(tmp_path, monkeypatch, digest, post=None):
    """Run main() with a fake Sheet. Returns the fake Sheet."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import sheet as sh
    from fake_sheet import FakeSpreadsheet
    fake = sh.Sheet(FakeSpreadsheet())
    monkeypatch.setattr(sh, "open_sheet", lambda env=None: fake)
    (tmp_path / "jobs_digest.txt").write_text(digest)
    monkeypatch.setattr(st, "_post", post or (lambda url, data, ct: None))
    monkeypatch.setattr(st.time, "sleep", lambda s: None)
    monkeypatch.setenv("TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1")
    monkeypatch.setenv("PLEXUS_CLIENTS", CLIENTS)
    monkeypatch.setenv("PLEXUS_TARGETS", TARGETS)
    st.main(tmp_path)
    return fake


def test_past_client_in_feed_joins_the_watch_list(tmp_path, monkeypatch, capsys):
    digest = "Rust Engineer\n🏢 Cobalt Finance\n🔗 https://x\n\nSolana Dev\n🏢 Acme\n🔗 https://y\n"
    fake = _feed_with_sheet(tmp_path, monkeypatch, digest)
    rows = fake.targets().records()
    assert [(r["Company"], r["Source"]) for r in rows] == [("Cobalt Finance", "past client in your feed")]
    out = capsys.readouterr().out
    assert "1 past client(s)" in out and "Cobalt" not in out
    # Added once only, and it never becomes a TARGET in the feed.
    st.main(tmp_path)
    assert len(fake.targets().records()) == 1 and fake.target_names() == []


def test_past_client_not_added_if_the_feed_was_not_sent(tmp_path, monkeypatch):
    def fail(url, data, ct):
        raise OSError("telegram down")
    fake = _feed_with_sheet(tmp_path, monkeypatch, "Rust Engineer\n🏢 Cobalt Finance\n🔗 https://x\n", post=fail)
    assert fake.targets().records() == []


def test_digest_says_when_tags_came_from_the_backup(tmp_path, monkeypatch):
    sent = []
    post = lambda url, data, ct: sent.append(data.decode())  # noqa: E731
    digest = "Rust Engineer\n🏢 Acme Labs\n🔗 https://x\n"
    # Empty Sheet: the backup lists are used, and the digest says so.
    fake = _feed_with_sheet(tmp_path, monkeypatch, digest, post=post)
    assert "backup lists" in sent[0] and "CLIENT" in sent[0]
    # Once the Sheet has its Clients and Targets rows, no note.
    fake.seed_clients(CLIENTS)
    fake.targets().append([{"Company": "Nova", "Source": "target list"}])
    sent.clear()
    st.main(tmp_path)
    assert "backup lists" not in sent[0] and "CLIENT" in sent[0]
