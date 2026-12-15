from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from test_runner_moves_approved_work_to_merge import _wait_for


STORY = "the-wait-command-reads-local-runner-reco"


@pytest.mark.parametrize("source", ["branch", "stale local branch", "pull request"])
def test_1_wait_reports_a_teammates_stop_without_a_local_checkout(repo, gh, tmp_path, source):
    item, branch = "SHOP-1/ONE", "task/SHOP-1-ONE"
    at = "2026-12-10T12:00:00Z"
    reason = "Which label should the part use?"
    teammate = tmp_path / "teammate"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(teammate))
    peer = repo.at(teammate)
    peer.git("switch", "-c", branch)
    path = ".factory/stories/SHOP-1/tasks/ONE.json"
    state = {"branch": branch, "status": "working", "steps": [{"step": "start", "at": at}]}

    def publish():
        peer.write(path, json.dumps(state))
        peer.git("add", path)
        peer.git("commit", "-m", "Save the part state")
        peer.git("push", "origin", branch)

    publish()
    repo.git("fetch", "-q", "origin")
    if source == "stale local branch":
        # Retain a stale local branch after removing its worktree; the teammate's newer remote stop must still surface.
        repo.git("branch", branch, f"origin/{branch}")
    trace, output = tmp_path / "git-trace", tmp_path / "wait-output"
    with output.open("wb") as stream, subprocess.Popen(
        [sys.executable, str(repo.bin / "forge"), "next", "--wait"],
        cwd=repo.path, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
        env={**os.environ, "FORGE_NOW": at, "FORGE_RUNNER_TICK": "0.05", "FORGE_RUNNER_PASS": "0.1",
             "GIT_TRACE": trace.as_posix()},
    ) as wait:
        try:
            def polled():
                assert wait.poll() is None, output.read_text(encoding="utf-8")
                return trace.exists() and trace.read_text(encoding="utf-8").count("git worktree list") >= 2

            _wait_for(polled, timeout=20)
            if source in ("branch", "stale local branch"):
                state["stop"] = {"question": reason, "at": at}
                publish()
                # Wait mode stays offline and reads local refs updated by a fetch.
                repo.git("fetch", "-q", "origin")
            else:
                record = {"events": [{"event": "worker question", "item": item, "id": "question",
                                      "question": reason, "at": at}]}
                body = f"<!-- forge:begin -->\n<!-- forge:time-record {json.dumps(record)} -->\n<!-- forge:end -->"
                # Wait mode stays offline and reads the cached open PR snapshot in prs-cache.json.
                repo.write(".git/forge/prs-cache.json", json.dumps({
                    "open_snapshot": [{"headRefName": branch, "headRefOid": peer.git("rev-parse", "HEAD"),
                                       "state": "OPEN", "isCrossRepository": False, "body": body}],
                }))
            assert wait.wait(timeout=30) == 0, output.read_text(encoding="utf-8")
        finally:
            if wait.poll() is None:
                wait.kill()
            wait.wait(timeout=10)

    assert f"{item} needs you:\n{reason}" in output.read_text(encoding="utf-8")
    assert "git fetch" not in trace.read_text(encoding="utf-8")
    assert repo.git("worktree", "list", "--porcelain").count("worktree ") == 1
