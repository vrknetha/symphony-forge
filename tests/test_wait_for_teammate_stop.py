from __future__ import annotations

import json

import pytest

from test_runner_wait_for_stop import _waiting


STORY = "the-wait-command-reads-local-runner-reco"


@pytest.mark.parametrize("source", ["branch", "stale local branch", "pull request", "shared watcher"])
def test_1_wait_reports_a_teammates_stop_without_a_local_checkout(repo, gh, tmp_path, monkeypatch, source):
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
    monkeypatch.setenv("FORGE_NOW", at)
    with _waiting(repo, tmp_path) as (wait, output):
        if source in ("branch", "stale local branch"):
            state["stop"] = {"question": reason, "at": at}
            publish()
            # Wait mode stays offline and reads local refs updated by a fetch.
            repo.git("fetch", "-q", "origin")
        elif source == "shared watcher":
            head = peer.git("rev-parse", "HEAD")
            stop = {"head": head, "kind": "owner", "reason": reason,
                    "next_step": f"forge work {item}", "recipient_login": None}
            body = f"<!-- forge:runner-stop {json.dumps(stop)} -->\n"
            pr = {"number": 11, "state": "open", "body": body,
                  "html_url": "https://github.com/acme/client/pull/11",
                  "head": {"ref": branch, "sha": head, "repo": {"full_name": "acme/client"}},
                  "base": {"ref": "main", "repo": {"full_name": "acme/client"}}}
            # Publish only through the shared GitHub watcher cache (no prs-cache.json).
            watch_key = json.dumps([head])
            entry_name = json.dumps([".", "repos/{owner}/{repo}/pulls",
                                     ["--method", "GET", "--raw-field", "state=open", "--raw-field", "per_page=100"],
                                     True])
            repo.write(".git/forge/github-watch.new", json.dumps({
                "targets": {watch_key: {entry_name: {"at": 1.0, "due": 61.0, "delay": 60.0,
                                                     "body": [pr], "etag": '"pulls-v1"',
                                                     "error": "", "connection": False}}},
            })).replace(repo.path / ".git" / "forge" / "github-watch.json")
        else:
            record = {"events": [{"event": "worker question", "item": item, "id": "question",
                                  "question": reason, "at": at}]}
            body = f"<!-- forge:begin -->\n<!-- forge:time-record {json.dumps(record)} -->\n<!-- forge:end -->"
            # Publish the snapshot the same way as Forge, by replacing the file.
            repo.write(".git/forge/prs-cache.new", json.dumps({
                "open_snapshot": [{"headRefName": branch, "headRefOid": peer.git("rev-parse", "HEAD"),
                                   "state": "OPEN", "isCrossRepository": False, "body": body}],
            })).replace(repo.path / ".git" / "forge" / "prs-cache.json")
        assert wait.wait(timeout=30) == 0, output.read_text(encoding="utf-8")

    assert f"{item} needs you:\n{reason}" in output.read_text(encoding="utf-8")
    assert repo.git("worktree", "list", "--porcelain").count("worktree ") == 1
