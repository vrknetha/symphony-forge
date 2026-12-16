from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from conftest import _install
from test_runner_moves_approved_work_to_merge import (
    _wait_for,
    runner_cleanup,  # noqa: F401 -- pytest fixture cleans up background runner
)
from test_runner_wait_for_stop import _waiting


STORY = "the-wait-command-reads-local-runner-reco"


@pytest.mark.parametrize("source", [
    "branch", "stale local branch", "pull request", "shared watcher", "shared watcher merged between refreshes",
])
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
    if source == "shared watcher merged between refreshes":
        # Test-audit: when a teammate opens and merges the final remote PR between open_pulls
        # refreshes (so the PR never appears in any open snapshot and open_pulls keeps returning 304),
        # passive `forge next --wait` resolves the outstanding remote branch via authoritative branch
        # lookup and wakes to report "No work is left." without a local git fetch or runner wake.
        version = repo.forge("--version").stdout.split()[-1]
        repo.write("forge.toml", f'version = "{version}"\n')
        head = peer.git("rev-parse", "HEAD")
        peer.write("extra.txt", "second commit\n")
        peer.git("add", "extra.txt")
        peer.git("commit", "-m", "Push a follow-up commit")
        peer.git("push", "origin", branch)
        newer_head = peer.git("rev-parse", "HEAD")
        assert newer_head != head
        unrelated_pr = {
            "number": 99, "state": "open", "body": "Unrelated docs PR",
            "html_url": "https://github.com/acme/client/pull/99",
            "head": {"ref": "feature/unrelated-pr", "sha": "0" * 40, "repo": {"full_name": "acme/client"}},
            "base": {"ref": "main", "repo": {"full_name": "acme/client"}},
        }
        merge_between = repo.bin / "merge-between"
        saw_304 = repo.bin / "saw-304"
        saw_list = repo.bin / "saw-list"
        _install(repo.bin, "gh", f'''#!{sys.executable}
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "gh-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[:1] == ["api"] and "repos/{{owner}}/{{repo}}/pulls" in args[-1]:
    inm = next((args[i + 1].split(": ", 1)[1] for i, a in enumerate(args[:-1])
                if a == "-H" and args[i + 1].startswith("If-None-Match: ")), "")
    if inm == '"pulls-empty"':
        with open(here / "saw-304", "a", encoding="utf-8") as seen:
            seen.write("empty\\n")
        sys.stdout.write('HTTP/2 304\\nETag: "pulls-empty"\\n\\n')
        sys.exit(0)
    sys.stdout.write('HTTP/2 200\\nETag: "pulls-empty"\\n\\n' + json.dumps({unrelated_pr!r}) + "\\n")
    sys.exit(0)
if args[:2] == ["pr", "list"] and "--head" in args and {branch!r} in args and "--state" in args:
    if (here / "merge-between").exists():
        sys.stdout.write(json.dumps([{{
            "number": 22, "headRefName": {branch!r}, "headRefOid": {newer_head!r},
            "baseRefName": "main", "state": "MERGED", "mergeable": "UNKNOWN",
            "mergeCommit": {{"oid": "8" * 40}},
        }}]) + "\\n")
        sys.exit(0)
    with open(here / "saw-list", "a", encoding="utf-8") as seen:
        seen.write("empty\\n")
    sys.stdout.write("[]\\n")
    sys.exit(0)
sys.exit(1)
''')
        registry = tmp_path / "config" / "forge" / "repos"
        runner_lock = tmp_path / "config" / "forge" / "runner.lock"
        runner_info = tmp_path / "config" / "forge" / "runner.json"
        trace = tmp_path / "wait-between-git.log"
        output = tmp_path / "wait-between-output.log"
        env = {k: v for k, v in os.environ.items() if k != "FORGE_NO_RUNNER"}
        env.update({"FORGE_RUNNER_PASS": "0.1", "GIT_TRACE": trace.as_posix()})

        def debug_info():
            gh_log = repo.bin / "gh-calls.jsonl"
            return (f"saw_304={saw_304.read_text('utf-8') if saw_304.exists() else ''!r}\n"
                    f"saw_list={saw_list.read_text('utf-8') if saw_list.exists() else ''!r}\n"
                    f"gh-calls:\n{gh_log.read_text('utf-8') if gh_log.exists() else '<missing>'}")

        with output.open("w+b") as stream, subprocess.Popen(
            [sys.executable, str(repo.bin / "forge"), "next", "--wait"],
            cwd=repo.path, env=env, stdin=subprocess.DEVNULL,
            stdout=stream, stderr=subprocess.STDOUT,
        ) as wait:
            try:
                _wait_for(lambda: (saw_304.exists() and saw_304.read_text("utf-8").count("empty") >= 1
                                   and saw_list.exists() and saw_list.read_text("utf-8").count("empty") >= 2),
                          timeout=20, detail=debug_info)
                assert wait.poll() is None, output.read_text(encoding="utf-8")
                assert output.read_text(encoding="utf-8") == ""
                wt = [line for line in trace.read_text("utf-8").splitlines() if "git worktree list" in line]
                assert len(wt) <= 2, f"wt={wt}\n{debug_info()}"
                merge_between.touch()
                assert wait.wait(timeout=30) == 0, output.read_text(encoding="utf-8")
            finally:
                if wait.poll() is None:
                    wait.kill()
                wait.wait(timeout=10)
        assert output.read_text(encoding="utf-8") == "No work is left.\n"
        assert "git fetch" not in trace.read_text(encoding="utf-8")
        assert not registry.exists() and not runner_lock.exists() and not runner_info.exists()
        assert not list((repo.path / ".git" / "forge").glob("github-watch-*.sub"))
        assert not list((repo.path / ".git" / "forge").glob("github-waiter-*.sub"))
        assert repo.git("worktree", "list", "--porcelain").count("worktree ") == 1
        return

    if source == "shared watcher":
        # Test-audit: with no local runner running, passive `forge next --wait` reads GitHub through
        # the shared watcher (ETag/304, no local fetch, no repeated worktree scans, no runner wake),
        # tracks PR identity across a new teammate commit pushed while waiting, retries a failed
        # merge confirmation even across 304 responses, and wakes an already-blocked wait to report
        # "No work is left." once the newer merged head is confirmed while an unrelated PR stays open.
        version = repo.forge("--version").stdout.split()[-1]
        repo.write("forge.toml", f'version = "{version}"\n')
        head = peer.git("rev-parse", "HEAD")
        # Teammate later pushes a second commit without any local git fetch in the owner's checkout.
        peer.write("extra.txt", "second commit\n")
        peer.git("add", "extra.txt")
        peer.git("commit", "-m", "Push a follow-up commit")
        peer.git("push", "origin", branch)
        newer_head = peer.git("rev-parse", "HEAD")
        assert newer_head != head
        stop = {"head": newer_head, "kind": "owner", "reason": reason,
                "next_step": f"forge work {item}", "recipient_login": None}
        stop_body = f"<!-- forge:runner-stop {json.dumps(stop)} -->\n"
        unrelated_pr = {
            "number": 99, "state": "open", "body": "Unrelated docs PR",
            "html_url": "https://github.com/acme/client/pull/99",
            "head": {"ref": "feature/unrelated-pr", "sha": "0" * 40, "repo": {"full_name": "acme/client"}},
            "base": {"ref": "main", "repo": {"full_name": "acme/client"}},
        }
        base_pr = {
            "number": 11, "state": "open", "body": "",
            "html_url": "https://github.com/acme/client/pull/11",
            "head": {"ref": branch, "sha": head, "repo": {"full_name": "acme/client"}},
            "base": {"ref": "main", "repo": {"full_name": "acme/client"}},
        }
        publish_marker = repo.bin / "publish-stop"
        finish_marker = repo.bin / "finish-remote"
        allow_confirm = repo.bin / "allow-confirm"
        confirm_failed = repo.bin / "confirm-failed"
        saw_304 = repo.bin / "saw-304"
        _install(repo.bin, "gh", f'''#!{sys.executable}
import json, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / "gh-calls.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args[:1] == ["api"] and "repos/{{owner}}/{{repo}}/pulls" in args[-1]:
    inm = next((args[i + 1].split(": ", 1)[1] for i, a in enumerate(args[:-1])
                if a == "-H" and args[i + 1].startswith("If-None-Match: ")), "")
    unrelated = {unrelated_pr!r}
    base = {base_pr!r}
    if (here / "finish-remote").exists():
        if inm == '"pulls-v3"':
            with open(here / "saw-304", "a", encoding="utf-8") as seen:
                seen.write("v3\\n")
            sys.stdout.write('HTTP/2 304\\nETag: "pulls-v3"\\n\\n')
            sys.exit(0)
        sys.stdout.write('HTTP/2 200\\nETag: "pulls-v3"\\n\\n' + json.dumps(unrelated) + "\\n")
        sys.exit(0)
    if (here / "publish-stop").exists():
        if inm == '"pulls-v2"':
            with open(here / "saw-304", "a", encoding="utf-8") as seen:
                seen.write("v2\\n")
            sys.stdout.write('HTTP/2 304\\nETag: "pulls-v2"\\n\\n')
            sys.exit(0)
        stopped = {{**base, "head": {{**base["head"], "sha": {newer_head!r}}}, "body": {stop_body!r}}}
        sys.stdout.write('HTTP/2 200\\nETag: "pulls-v2"\\n\\n' + json.dumps(stopped) + "\\n" + json.dumps(unrelated) + "\\n")
        sys.exit(0)
    if inm == '"pulls-v1"':
        with open(here / "saw-304", "a", encoding="utf-8") as seen:
            seen.write("v1\\n")
        sys.stdout.write('HTTP/2 304\\nETag: "pulls-v1"\\n\\n')
        sys.exit(0)
    sys.stdout.write('HTTP/2 200\\nETag: "pulls-v1"\\n\\n' + json.dumps(base) + "\\n" + json.dumps(unrelated) + "\\n")
    sys.exit(0)
if args[:3] == ["pr", "view", "11"]:
    if (here / "finish-remote").exists() and not (here / "allow-confirm").exists():
        with open(here / "confirm-failed", "a", encoding="utf-8") as failed:
            failed.write("502\\n")
        sys.stderr.write("HTTP 502: Bad Gateway\\n")
        sys.exit(1)
    state = "MERGED" if (here / "finish-remote").exists() else "OPEN"
    sys.stdout.write(json.dumps({{
        "number": 11, "headRefName": {branch!r}, "headRefOid": {newer_head!r},
        "baseRefName": "main", "state": state, "mergeable": "UNKNOWN",
        "mergeCommit": {{"oid": "9" * 40}} if state == "MERGED" else None,
    }}) + "\\n")
    sys.exit(0)
sys.exit(1)
''')
        registry = tmp_path / "config" / "forge" / "repos"
        runner_lock = tmp_path / "config" / "forge" / "runner.lock"
        runner_info = tmp_path / "config" / "forge" / "runner.json"

        def debug_info():
            gh_log = repo.bin / "gh-calls.jsonl"
            return (f"saw_304={saw_304.read_text('utf-8') if saw_304.exists() else ''!r}\n"
                    f"confirm_failed={confirm_failed.read_text('utf-8') if confirm_failed.exists() else ''!r}\n"
                    f"gh-calls:\n{gh_log.read_text('utf-8') if gh_log.exists() else '<missing>'}")

        def start_wait(name: str):
            trace = tmp_path / f"{name}-git.log"
            output = tmp_path / f"{name}-output.log"
            env = {k: v for k, v in os.environ.items() if k != "FORGE_NO_RUNNER"}
            env.update({"FORGE_RUNNER_PASS": "0.1", "GIT_TRACE": trace.as_posix()})
            stream = output.open("w+b")
            proc = subprocess.Popen(
                [sys.executable, str(repo.bin / "forge"), "next", "--wait"],
                cwd=repo.path, env=env, stdin=subprocess.DEVNULL,
                stdout=stream, stderr=subprocess.STDOUT,
            )
            return proc, stream, output, trace

        # Wait 1: idle local runner; ETag/304 backoff without repeated local scans, then stop on newer head.
        wait1, stream1, output1, trace1 = start_wait("wait1")
        try:
            _wait_for(lambda: saw_304.exists() and saw_304.read_text("utf-8").count("v1") >= 2,
                      timeout=20, detail=debug_info)
            assert wait1.poll() is None, output1.read_text(encoding="utf-8")
            assert output1.read_text(encoding="utf-8") == ""
            wt1 = [line for line in trace1.read_text("utf-8").splitlines() if "git worktree list" in line]
            assert len(wt1) <= 2, f"wt1={wt1}\n{debug_info()}"
            publish_marker.touch()
            assert wait1.wait(timeout=30) == 0, output1.read_text(encoding="utf-8")
        finally:
            if wait1.poll() is None:
                wait1.kill()
            wait1.wait(timeout=10)
            stream1.close()
        assert f"{item} needs you:\n{reason}" in output1.read_text(encoding="utf-8")
        assert "git fetch" not in trace1.read_text(encoding="utf-8")
        assert not registry.exists() and not runner_lock.exists() and not runner_info.exists()

        # Wait 2: already blocked with idle runner; PR merges at newer_head, first confirmation fails,
        # subsequent open_pulls returns 304, retry confirms merge without git fetch -> "No work is left."
        wait2, stream2, output2, trace2 = start_wait("wait2")
        try:
            _wait_for(lambda: saw_304.exists() and saw_304.read_text("utf-8").count("v2") >= 1,
                      timeout=20, detail=debug_info)
            assert wait2.poll() is None, output2.read_text(encoding="utf-8")
            assert output2.read_text(encoding="utf-8") == ""
            wt2 = [line for line in trace2.read_text("utf-8").splitlines() if "git worktree list" in line]
            assert len(wt2) == 1, f"wt2={wt2}\n{debug_info()}"
            finish_marker.touch()
            # First confirmation fails with 502; wait must stay blocked even across a 304 on open_pulls.
            _wait_for(lambda: confirm_failed.exists() and saw_304.read_text("utf-8").count("v3") >= 1,
                      timeout=20, detail=debug_info)
            assert wait2.poll() is None, output2.read_text(encoding="utf-8")
            assert output2.read_text(encoding="utf-8") == ""
            # Now allow the confirmation retry to succeed with MERGED at newer_head (!= local origin tip).
            allow_confirm.touch()
            assert wait2.wait(timeout=30) == 0, output2.read_text(encoding="utf-8")
        finally:
            if wait2.poll() is None:
                wait2.kill()
            wait2.wait(timeout=10)
            stream2.close()
        assert output2.read_text(encoding="utf-8") == "No work is left.\n"
        assert "git fetch" not in trace2.read_text(encoding="utf-8")
        assert not registry.exists() and not runner_lock.exists() and not runner_info.exists()
        assert not list((repo.path / ".git" / "forge").glob("github-watch-*.sub"))
        assert not list((repo.path / ".git" / "forge").glob("github-waiter-*.sub"))
        assert repo.git("worktree", "list", "--porcelain").count("worktree ") == 1
        return

    with _waiting(repo, tmp_path) as (wait, output):
        if source in ("branch", "stale local branch"):
            state["stop"] = {"question": reason, "at": at}
            publish()
            # Wait mode stays offline and reads local refs updated by a fetch.
            repo.git("fetch", "-q", "origin")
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
