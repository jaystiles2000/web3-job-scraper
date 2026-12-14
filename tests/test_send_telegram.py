"""Tagging at send time. Uses made-up company names only."""
import send_telegram as st
from company_names import normalise_company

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
"""
TARGETS = """Bolt
Dune
Kite Trading
Echo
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
    assert t.tag_for("Bolt") == st.TAG_MY_CLIENT          # in both: client wins
    assert t.tag_for("Cobalt") == st.TAG_PAST_CLIENT
    assert t.tag_for("Dune") == st.TAG_TARGET             # lapsed client = target
    assert t.tag_for("Echo") == st.TAG_CLIENT             # Echo.xyz, in both
    assert t.tag_for("Fern") == st.TAG_CLIENT
    assert t.tag_for("Gale") == st.TAG_MY_CLIENT          # several lines, most specific wins
    assert t.tag_for("Kite Trading") == st.TAG_TARGET
    assert t.tag_for("Kite") == st.TAG_NEW                # whole name only
    assert t.tag_for("Hxro") == st.TAG_NEW                # never "contains"
    assert t.tag_for("") == st.TAG_NEW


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


def test_only_jays_digest_is_tagged():
    t = st.Tagger(CLIENTS, TARGETS)
    body = "<b>Role</b>\n🏢 Acme\n🔗 https://x"
    assert st.prepare("hugo", body, t)[0] == body
    assert "🏷" in st.prepare("jay", body, t)[0]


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
