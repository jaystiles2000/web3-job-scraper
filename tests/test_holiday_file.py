"""Jay's holiday file (Jay, 28 Dec 2026). Made-up companies, a made-up git history."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import holiday_file as h  # noqa: E402

DAY1 = """🆕 <b>Solana / Rust Jobs — 25 Dec 2026 15:23</b>
<i>2 new jobs</i>

<b>Solana Engineer</b>
🏢 Nova Labs
📍 Remote
🔗 https://jobs.ashbyhq.com/novalabs/11111111-2222-3333-4444-555555555555

<b>Head of Growth</b>
🏢 Kite Protocol
📍 London
⏳ Struggling to hire: open since Sep 2026 (3 months)
🔗 https://kite.example/jobs/9

🔎 Couldn't read full ads on linkedin.com (bot check or sign-in wall). Worth a look by hand.
"""
DAY2 = """🆕 <b>Solana / Rust Jobs — 26 Dec 2026 14:00</b>
<i>1 new jobs</i>

<b>Head of Growth</b>
🏢 Kite Protocol
🔗 https://kite.example/jobs/9
"""


def _commit(repo, text, when):
    (repo / "jobs_digest.txt").write_text(text, encoding="utf-8")
    env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
    subprocess.run(["git", "add", "jobs_digest.txt"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "d"],
                   cwd=repo, check=True, env=env)


def test_each_days_last_digest_from_git(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    _commit(tmp_path, "old day", "2026-12-24T07:00:00Z")
    _commit(tmp_path, "morning, replaced later that day", "2026-12-25T07:00:00Z")
    _commit(tmp_path, DAY1, "2026-12-25T15:00:00Z")
    _commit(tmp_path, DAY2, "2026-12-26T15:00:00Z")
    days = h.digests_by_day(repo=tmp_path)
    assert [d for d, _ in days] == ["2026-12-25", "2026-12-26"]
    assert days[0][1] == DAY1


def test_one_line_per_role_with_patch_and_date():
    text, count = h.build([("2026-12-25", DAY1), ("2026-12-26", DAY2)],
                          patch_of=lambda c: {"Nova Labs": "Jay"}.get(c, ""),
                          posted_of=lambda link: "2026-12-20" if "ashbyhq" in link else "",
                          today="2027-01-04")
    lines = text.splitlines()
    assert count == 2 and "25 Dec 2026 to 4 Jan 2027: 2 roles" in lines[0]
    assert ("Nova Labs | Solana Engineer | https://jobs.ashbyhq.com/novalabs/11111111-2222-3333-4444-555555555555"
            " | 2026-12-20 | Jay | 2026-12-25") in lines
    assert "Kite Protocol | Head of Growth | https://kite.example/jobs/9 | open since Sep 2026 | blank | 2026-12-25" in lines
    assert "<b>" not in text and "linkedin" not in text and "market map is left out" in text


def test_not_sent_before_4_january(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(h, "ROOT", tmp_path)
    monkeypatch.setattr(h, "uk_today", lambda: "2027-01-03")
    assert h.main([]) == 0 and "not due" in capsys.readouterr().out
    (tmp_path / "feed_state.json").write_text('{"holiday_file_sent": "2027-01-04"}')
    monkeypatch.setattr(h, "uk_today", lambda: "2027-01-05")
    assert h.main([]) == 0 and "not due" in capsys.readouterr().out


def test_waits_for_a_day_the_sheet_can_be_read(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(h, "ROOT", tmp_path)
    monkeypatch.setattr(h, "uk_today", lambda: "2027-01-04")
    monkeypatch.setattr(h.w, "_feed_sheet", lambda env=None: None)
    assert h.main([]) == 0 and "waits" in capsys.readouterr().out
    assert not (tmp_path / "feed_state.json").exists()
