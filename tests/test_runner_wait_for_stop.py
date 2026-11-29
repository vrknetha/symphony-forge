from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager

from conftest import Repo
from test_runner_moves_approved_work_to_merge import _wait_for


STORY = "FORGE-RUNNER-2"


def _start_fix(repo, item):
    started = repo.forge("fix", "start", f"Work on {item}", "--done", "The work is complete",
                         "--kind", "mechanical", "--slug", item)
    assert started.returncode == 0, started.stdout + started.stderr


def _record_stops(repo, stopped, told):
    # Seed the saved format, including a stop from before the wait command existed.
    path = repo.path / ".git" / "forge" / "runner.json"
    path.parent.mkdir(exist_ok=True)
    pending = path.with_suffix(".new")
    pending.write_text(json.dumps({"stopped": stopped, "told": told}), encoding="utf-8")
    pending.replace(path)


@contextmanager
def _waiting(repo, tmp_path):
    trace = tmp_path / "wait-git.log"
    output = tmp_path / "wait-output.log"
    with output.open("w+b") as stream, subprocess.Popen(
        [sys.executable, str(repo.bin / "forge"), "next", "--wait"],
        cwd=repo.path, env={**os.environ, "FORGE_RUNNER_TICK": "0.05", "GIT_TRACE": trace.as_posix()},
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


# Done-when 5: a chat sees its first new stop while other work remains, without GitHub.
def test_5_wait_returns_on_first_new_stop(repo, gh, tmp_path):
    _start_fix(repo, "first-fix")
    _start_fix(repo, "second-fix")
    _record_stops(repo, ["first-fix"], {})
    tree = repo.path.with_name("repo-fix-second-fix")
    state = (tree / ".factory/fixes/second-fix.json").read_text(encoding="utf-8")
    # Replay the persisted notice from a runner that just stopped the second fix.
    signature = hashlib.sha256(json.dumps([repo.git("rev-parse", "HEAD", cwd=tree), state, ""]).encode()).hexdigest()
    calls = gh.calls()
    with _waiting(repo, tmp_path) as (wait, output):
        repo.write(".git/forge/runner.log", "[second-fix] Stopped: second-fix needs you.\n"
                   "[second-fix] The worker stopped before it finished.\n"
                   "[second-fix] Next: forge work second-fix\n")
        _record_stops(repo, ["first-fix"], {"second-fix": signature})
        assert wait.wait(timeout=30) == 0
        assert output.read_text(encoding="utf-8").splitlines() == [
            "second-fix needs you:",
            "The worker stopped before it finished.",
            "Next: forge work second-fix",
        ]
    assert gh.calls() == calls


# Done-when 6: init ships the chat and age rules, and saved stops survive until merge.
def test_6_wait_keeps_saved_stops_on_a_new_repo(repo, gh, tmp_path):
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
    _start_fix(repo, "saved-fix")
    _record_stops(repo, ["saved-fix"], {})
    calls = gh.calls()
    with _waiting(repo, tmp_path) as (wait, output):
        repo.git("update-ref", "refs/remotes/origin/main", "refs/heads/fix/saved-fix")
        assert wait.wait(timeout=30) == 0
        assert output.read_text(encoding="utf-8").strip() == "No work is left."
    assert gh.calls() == calls
