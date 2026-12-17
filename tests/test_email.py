"""Jay's email copy of his Telegram alerts, and the once-a-day guard for the
feed. Made-up company names and addresses only. Nothing is really sent."""
from datetime import datetime, timezone
from pathlib import Path

import yaml

import run_guard as g
import send_email as se
import send_telegram as st

ROOT = Path(__file__).resolve().parent.parent

JAY, PERSONAL, HUGO = "11", "33", "22"


class FakeSMTP:
    """Records what would have been sent."""
    sent: list = []
    logins: list = []
    fail = False

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        if FakeSMTP.fail:
            raise se.smtplib.SMTPAuthenticationError(535, b"bad password for jay@example.com")
        FakeSMTP.logins.append((user, password))

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


def _reset():
    FakeSMTP.sent, FakeSMTP.logins, FakeSMTP.fail = [], [], False


def _env(tmp_path, **extra):
    env = {"EMAIL_OUTBOX": str(tmp_path / "outbox.jsonl"), "GMAIL_ADDRESS": "sender@example.com",
           "GMAIL_APP_PASSWORD": "abcd efgh ijkl mnop", "ALERT_EMAIL_TO": "jay@example.com"}
    env.update(extra)
    return env


def _chats(monkeypatch, tmp_path):
    monkeypatch.setenv("EMAIL_OUTBOX", str(tmp_path / "outbox.jsonl"))
    monkeypatch.setenv("TELEGRAM_CHAT_ID", JAY)
    monkeypatch.setenv("TELEGRAM_CHAT_ID_JAY_PERSONAL", PERSONAL)
    monkeypatch.setenv("TELEGRAM_CHAT_ID_HUGO", HUGO)
    monkeypatch.setattr(st, "_post", lambda url, data, ct: None)
    monkeypatch.setattr(st.time, "sleep", lambda s: None)


# ---------------------------------------------------------------------------
# What gets copied for the email
# ---------------------------------------------------------------------------

def test_only_jays_chats_are_copied(tmp_path, monkeypatch):
    _chats(monkeypatch, tmp_path)
    st.send_chunked("t", JAY, "<b>BD TRIGGER: Nova</b>\nRole: Rust Engineer")
    st.send_chunked("t", HUGO, "Hugo's digest")
    st.send_chunked("t", PERSONAL, "Market map")
    st.send_chunked("t", JAY, "<b>Solana / Rust</b>\nNo new jobs since last run.")
    st.send_document("t", JAY, "jay_backlog.txt", "Rust Engineer\nNova")
    texts, files = se.read_outbox(str(tmp_path / "outbox.jsonl"))
    assert texts == ["<b>BD TRIGGER: Nova</b>\nRole: Rust Engineer", "Market map"]
    assert files == [("jay_backlog.txt", "Rust Engineer\nNova")]


def test_nothing_is_copied_without_an_outbox(tmp_path, monkeypatch):
    _chats(monkeypatch, tmp_path)
    monkeypatch.delenv("EMAIL_OUTBOX")
    st.send_chunked("t", JAY, "Rust Engineer")
    assert not (tmp_path / "outbox.jsonl").exists()


def test_the_feed_copies_jays_digests_with_their_tags(tmp_path, monkeypatch):
    _chats(monkeypatch, tmp_path)
    monkeypatch.setenv("TELEGRAM_TOKEN", "t")
    monkeypatch.setenv("PLEXUS_CLIENTS", "Acme Labs\n")
    monkeypatch.setenv("PLEXUS_TARGETS", "")
    (tmp_path / "jobs_digest.txt").write_text("<b>Rust Engineer</b>\n🏢 Acme\n🔗 https://x\n")
    (tmp_path / "jobs_digest_hugo.txt").write_text("Hugo role\n🏢 Bolt\n")
    (tmp_path / "jobs_digest_jay_personal.txt").write_text("Head of BD\n🏢 Kite\n")
    st.main(tmp_path)
    texts, _ = se.read_outbox(str(tmp_path / "outbox.jsonl"))
    assert len(texts) == 2 and "Acme" in texts[0] and "CLIENT" in texts[0] and "Kite" in texts[1]
    assert not any("Bolt" in t for t in texts)


# ---------------------------------------------------------------------------
# The email
# ---------------------------------------------------------------------------

def test_the_email_keeps_bold_line_breaks_and_makes_links_clickable():
    text = "<b>BD TRIGGER: Nova</b>\n🏷 TARGET\nLink: https://jobs.ashbyhq.com/nova/1?a=1&amp;b=2"
    msg = se.build_email([text], [("jay_backlog.txt", "Rust Engineer")], "BD watcher, Thu 17 Dec 06:52",
                         "sender@example.com", ["jay@example.com"])
    html_part = msg.get_body(("html",)).get_content()
    plain = msg.get_body(("plain",)).get_content()
    assert "<b>BD TRIGGER: Nova</b><br>" in html_part
    assert '<a href="https://jobs.ashbyhq.com/nova/1?a=1&amp;b=2">' in html_part
    assert "a=1&b=2" in plain and "<b>" not in plain
    files = [p.get_filename() for p in msg.iter_attachments()]
    assert files == ["jay_backlog.txt"]


def test_the_subject_says_what_and_when():
    when = datetime(2026, 12, 17, 6, 52, tzinfo=timezone.utc)
    assert se.subject_for("BD watcher", when) == "BD watcher, Thu 17 Dec 06:52"
    summer = datetime(2027, 6, 17, 5, 52, tzinfo=timezone.utc)                    # UK time in summer
    assert se.subject_for("Job feed", summer) == "Job feed, Thu 17 Jun 06:52"


def test_main_sends_one_email_and_logs_counts_only(tmp_path, monkeypatch, capsys):
    _reset()
    _chats(monkeypatch, tmp_path)
    st.send_chunked("t", JAY, "Rust Engineer\n🏢 Nova")
    st.send_chunked("t", PERSONAL, "Head of BD\n🏢 Kite")
    assert se.main(["Job feed"], env=_env(tmp_path), smtp=FakeSMTP) == 0
    assert FakeSMTP.logins == [("sender@example.com", "abcdefghijklmnop")]      # spaces dropped
    msg = FakeSMTP.sent[0]
    assert len(FakeSMTP.sent) == 1 and msg["To"] == "jay@example.com" and msg["Subject"].startswith("Job feed, ")
    out = capsys.readouterr().out
    assert "Email sent: 2 message(s), 0 file(s)" in out
    assert "example.com" not in out and "Nova" not in out


def test_no_messages_means_no_email(tmp_path, capsys):
    _reset()
    assert se.main(["BD watcher"], env=_env(tmp_path), smtp=FakeSMTP) == 0
    assert FakeSMTP.sent == [] and "no email" in capsys.readouterr().out


def test_missing_secrets_send_nothing_and_pass(tmp_path, monkeypatch, capsys):
    _reset()
    _chats(monkeypatch, tmp_path)
    st.send_chunked("t", JAY, "Rust Engineer")
    assert se.main(["Job feed"], env=_env(tmp_path, GMAIL_APP_PASSWORD=""), smtp=FakeSMTP) == 0
    assert FakeSMTP.sent == [] and "not set" in capsys.readouterr().out


def test_a_failed_send_fails_the_step_without_logging_addresses(tmp_path, monkeypatch, capsys):
    _reset()
    _chats(monkeypatch, tmp_path)
    st.send_chunked("t", JAY, "Rust Engineer")
    FakeSMTP.fail = True
    assert se.main(["Job feed"], env=_env(tmp_path), smtp=FakeSMTP) == 1
    out = capsys.readouterr().out
    assert "SMTPAuthenticationError" in out and "example.com" not in out


def test_the_subject_has_no_dashes_or_semicolons():
    subject = se.subject_for("BD watcher")
    assert "—" not in subject and "–" not in subject and ";" not in subject


# ---------------------------------------------------------------------------
# Once a day
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 17, 6, 45, tzinfo=timezone.utc)   # the morning run, 06:45 UK in winter


def _run(i, started, conclusion="success"):
    return {"id": i, "run_started_at": started, "conclusion": conclusion}


def _at(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def test_the_morning_run_runs_even_after_last_nights_backup():
    # GitHub starts the 08:00 backup schedule 8 to 20 hours late. Before 17 Dec
    # the guard skipped the morning run after it, so Jay's email came the night before.
    assert not g.ran_today([_run(1, "2026-12-16T23:15:00Z")], "9", NOW)
    assert not g.ran_today([_run(1, "2026-12-17T04:08:00Z")], "9", NOW)
    assert not g.ran_today([_run(1, "2026-12-16T06:45:00Z")], "9", NOW)    # yesterday morning


def test_the_late_backup_is_skipped_after_a_good_morning_run():
    morning = [_run(1, "2026-12-17T06:44:00Z")]
    assert g.ran_today(morning, "9", _at("2026-12-17T07:30:00Z"))           # started again by hand
    assert g.ran_today(morning, "9", _at("2026-12-17T18:00:00Z"))           # backup the same evening
    assert g.ran_today(morning, "9", _at("2026-12-18T02:00:00Z"))           # backup in the night
    assert not g.ran_today(morning, "9", _at("2026-12-18T06:43:00Z"))       # next morning runs


def test_the_backup_runs_when_the_morning_run_failed():
    failed = [_run(1, "2026-12-17T06:44:00Z", "failure")]
    assert not g.ran_today(failed, "9", _at("2026-12-17T18:00:00Z"))
    assert not g.ran_today([_run(9, "2026-12-17T06:44:00Z")], "9", NOW)    # this run itself


def test_the_feed_day_starts_at_six_uk_time_in_summer_too():
    assert g.day_start(NOW) == _at("2026-12-17T06:00:00Z")                 # winter: 06:00 UTC
    assert g.day_start(_at("2026-12-17T05:59:00Z")) == _at("2026-12-16T06:00:00Z")
    assert g.day_start(_at("2026-07-01T05:30:00Z")) == _at("2026-07-01T05:00:00Z")   # summer: 05:00 UTC
    assert g.day_start(_at("2026-07-01T04:30:00Z")) == _at("2026-06-30T05:00:00Z")
    assert g.day_start(_at("2026-03-29T05:30:00Z")) == _at("2026-03-29T05:00:00Z")   # clocks go forward
    assert g.day_start(_at("2026-10-25T05:30:00Z")) == _at("2026-10-24T05:00:00Z")   # clocks go back
    summer = [_run(1, "2026-07-01T04:50:00Z")]                                  # 05:50 UK, the day before
    assert not g.ran_today(summer, "9", _at("2026-07-01T05:43:00Z"))


def test_force_and_github_errors_both_run():
    recent = lambda env: [_run(1, "2026-12-17T06:10:00Z")]  # noqa: E731
    assert g.decide({"GITHUB_RUN_ID": "9"}, recent, NOW)[0] is False
    assert g.decide({"GITHUB_RUN_ID": "9", "FORCE": "true"}, recent, NOW)[0] is True

    def down(env):
        raise OSError("api down")
    run, why = g.decide({"GITHUB_RUN_ID": "9"}, down, NOW)
    assert run is True and "OSError" in why


# ---------------------------------------------------------------------------
# The workflows
# ---------------------------------------------------------------------------

def _workflow(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text())


def test_feed_workflow_guards_its_steps_and_emails_last():
    wf = _workflow("scraper.yml")
    steps = wf["jobs"]["scrape"]["steps"]
    names = [s.get("name", "") for s in steps]
    guard = names.index("Run once a day")
    for s in steps[guard + 1:]:
        assert "steps.guard.outputs.run == 'true'" in s.get("if", ""), s.get("name")
    assert names[-1] == "Email Jay a copy" and "always()" in steps[-1]["if"]
    assert wf["concurrency"]["cancel-in-progress"] is False
    assert wf["permissions"]["actions"] == "read"


def test_watcher_workflow_never_overlaps_and_emails_last():
    wf = _workflow("bd-watcher.yml")
    on = wf.get("on") or wf.get(True)
    assert [c["cron"] for c in on["schedule"]] == ["30 15 * * *"]           # mornings come from the 06:43 task
    assert wf["concurrency"]["group"] == "bd-watcher" and wf["concurrency"]["cancel-in-progress"] is False
    steps = wf["jobs"]["bd-watcher"]["steps"]
    assert steps[-1]["name"] == "Email Jay a copy" and "always()" in steps[-1]["if"]


def test_test_runs_never_email():
    text = (ROOT / ".github" / "workflows" / "scraper-dry-run.yml").read_text()
    assert "GMAIL" not in text and "send_email" not in text
