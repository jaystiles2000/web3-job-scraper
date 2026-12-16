"""The feed's save step in scraper.yml, run for real in a throwaway git repo.

On 16 Dec 2026 the step named feed_state.json, which only exists once the
feed has read every old ad. Git stopped on the missing file and nothing was
saved. These tests run the step's own script, as written in the workflow.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

# Only this test's settings: no signing or other settings from the machine.
GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.com",
               GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.com")


def save_step() -> str:
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "scraper.yml").read_text())
    steps = wf["jobs"]["scrape"]["steps"]
    return next(s["run"] for s in steps if s.get("name", "").startswith("Commit digests"))


def git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path):
    """A checkout with a remote, like the one actions/checkout makes."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git("init", "--bare", "-q", str(remote), cwd=tmp_path)
    git("init", "-q", str(work), cwd=tmp_path)
    git("checkout", "-q", "-b", "main", cwd=work)
    (work / "README.md").write_text("x")
    (work / "seen_jobs.json").write_text("{}")
    (work / "jobs_digest.txt").write_text("old digest")
    git("add", ".", cwd=work)
    git("commit", "-q", "-m", "start", cwd=work)
    git("remote", "add", "origin", str(remote), cwd=work)
    git("push", "-q", "-u", "origin", "main", cwd=work)
    return work, remote


def run_step(work):
    return subprocess.run(["bash", "-e", "-c", save_step()], cwd=work, env=GIT_ENV,
                          capture_output=True, text=True)


def pushed_files(remote) -> set[str]:
    out = git("show", "--name-only", "--format=", "main", cwd=remote)
    return set(out.split())


def test_saves_everything_while_feed_state_is_missing(repo):
    work, remote = repo
    (work / "seen_jobs.json").write_text('{"a": 1}')
    (work / "seen_jobs_hugo.json").write_text('{"b": 1}')
    (work / "jobs_digest.txt").write_text("new digest")
    result = run_step(work)
    assert result.returncode == 0, result.stderr
    assert pushed_files(remote) == {"seen_jobs.json", "seen_jobs_hugo.json", "jobs_digest.txt"}


def test_saves_feed_state_once_it_exists(repo):
    work, remote = repo
    (work / "seen_jobs.json").write_text('{"a": 1}')
    (work / "feed_state.json").write_text('{"jay_feed_version": 2}')
    result = run_step(work)
    assert result.returncode == 0, result.stderr
    assert pushed_files(remote) == {"seen_jobs.json", "feed_state.json"}


def test_nothing_changed_is_fine(repo):
    work, remote = repo
    before = git("rev-parse", "main", cwd=remote)
    result = run_step(work)
    assert result.returncode == 0, result.stderr
    assert "Nothing to commit" in result.stdout
    assert git("rev-parse", "main", cwd=remote) == before
