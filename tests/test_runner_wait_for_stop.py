from __future__ import annotations

import os
import subprocess
import sys
from contextlib import contextmanager

import pytest

from conftest import Repo, _install
from test_close import env  # noqa: F401
from test_land import URL, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,  # noqa: F401
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier


STORY = "FORGE-RUNNER-2"


def _start_fix(repo, item):
    started = repo.forge("fix", "start", f"Work on {item}", "--done", "The work is complete",
                         "--kind", "mechanical", "--slug", item)
    assert started.returncode == 0, started.stdout + started.stderr


@contextmanager
def _waiting(repo, tmp_path):
    trace = tmp_path / "wait-git.log"
    output = tmp_path / "wait-output.log"
    trace.unlink(missing_ok=True)
    offline = tmp_path / "wait-bin"
    offline.mkdir(exist_ok=True)
    gh_called = offline / "gh-called"
    _install(offline, "gh", f"#!{sys.executable}\nfrom pathlib import Path\n"
             f"Path({gh_called.as_posix()!r}).touch()\nraise SystemExit(1)\n")
    with output.open("w+b") as stream, subprocess.Popen(
        [sys.executable, str(repo.bin / "forge"), "next", "--wait"],
        cwd=repo.path, env={**os.environ, "FORGE_NO_RUNNER": "1", "FORGE_RUNNER_TICK": "0.05",
                            "GIT_TRACE": trace.as_posix(), "PATH": f"{offline}{os.pathsep}{os.environ['PATH']}"},
        stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
    ) as wait:
        def polled():
            if wait.poll() is not None:
                raise AssertionError(output.read_text(encoding="utf-8"))
            return trace.exists() and trace.read_text(encoding="utf-8").count("git worktree list") >= 2

        try:
            _wait_for(polled, timeout=20)
            assert output.read_text(encoding="utf-8") == ""
            yield wait, output
        finally:
            if wait.poll() is None:
                wait.kill()
            wait.wait(timeout=10)
    assert not gh_called.exists()


# Done-when 5: a chat sees a new runner stop while an owner stop remains, without GitHub.
@pytest.mark.platform
def test_5_wait_returns_on_first_new_stop(land, tmp_path, monkeypatch):
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    _install_notifier(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.05")
    _start_fix(repo, "first-fix")
    _start_fix(repo, "second-fix")
    stopped = repo.forge("stop", "first-fix")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    question = "Question: Which label should the fix use?"
    sdk = repo.bin / "claude_agent_sdk" / "__init__.py"
    original = sdk.read_text(encoding="utf-8")
    before_commit = '    if options.permission_mode != "plan" and not int('
    assert before_commit in original
    sdk.write_text(original.replace(before_commit,
        '    if options.permission_mode != "plan" and os.environ.get("STUB_WAIT_QUESTION"):\n'
        f'        yield ResultMessage(session_id=session, result={question!r})\n'
        '        return\n' + before_commit, 1), encoding="utf-8")

    with _waiting(repo, tmp_path) as (wait, output):
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            start.setenv("STUB_WAIT_QUESTION", "1")
            assert repo.forge("lanes").returncode == 0
        assert wait.wait(timeout=90) == 0
        assert output.read_text(encoding="utf-8").splitlines() == [
            "second-fix needs you:",
            question,
            'Next: forge work second-fix --note "<answer>"',
        ]
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))

    with _waiting(repo, tmp_path) as (wait, output):
        answered = repo.forge("work", "second-fix", "--note", "Use the short label.")
        assert answered.returncode == 0, answered.stdout + answered.stderr
        with monkeypatch.context() as start:
            start.delenv("FORGE_NO_RUNNER")
            assert repo.forge("lanes").returncode == 0
        assert wait.wait(timeout=90) == 0
        assert output.read_text(encoding="utf-8").splitlines() == [
            "second-fix needs you:",
            f"second-fix is ready; a human merges its pull request: {URL}",
            f"Next: merge {URL}",
        ]
    stopped = repo.forge("stop", "second-fix")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45, detail=lambda: _runner_log(land))


# Done-when 6: init ships the chat and age rules, and saved stops survive until merge.
def test_6_wait_keeps_saved_stops_on_a_new_repo(repo, gh, tmp_path, monkeypatch):
    client, remote = tmp_path / "client", tmp_path / "client.git"
    repo.git("init", "-q", "--bare", "-b", "main", str(remote))
    repo.git("init", "-q", "-b", "main", str(client))
    repo = Repo(client, repo.bin)
    repo.git("remote", "add", "origin", str(remote))
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    initialized = repo.forge("init", "--actions", "yes")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for family in ("claude", "codex"):
        guide = (repo.path / f".{family}/skills/forge/SKILL.md").read_text(encoding="utf-8")
        assert "forge next --wait" in guide and "first new stop" in guide
        assert "recorded activity in the last seven days" in guide
    monkeypatch.setenv("FORGE_NOW", "2026-11-01T00:00:00+00:00")
    _start_fix(repo, "saved-fix")
    monkeypatch.setenv("FORGE_NOW", "2026-11-09T00:00:00+00:00")
    idle = repo.forge("next", "--wait", timeout=20)
    assert idle.returncode == 0, idle.stderr
    assert idle.stdout.strip() == "No work is left."
    # Independent compatibility fixture: an owner stop saved before --wait existed.
    saved = '{"stopped": ["saved-fix"], "told": {}}'
    record = repo.write(".git/forge/runner.json", saved)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert record.read_text(encoding="utf-8") == saved
    with _waiting(repo, tmp_path) as (wait, output):
        repo.git("update-ref", "refs/remotes/origin/main", "refs/heads/fix/saved-fix")
        assert wait.wait(timeout=30) == 0
        assert output.read_text(encoding="utf-8").strip() == "No work is left."
