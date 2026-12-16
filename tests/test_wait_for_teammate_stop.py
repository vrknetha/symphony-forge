from __future__ import annotations

import json
import sys

import pytest

from conftest import _install
from test_runner_moves_approved_work_to_merge import (
    _runner_exited,
    _wait_for,
    runner_cleanup,  # noqa: F401 -- pytest fixture cleans up background runner
)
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
            version = repo.forge("--version").stdout.split()[-1]
            repo.write("forge.toml", f'version = "{version}"\n')
            head = peer.git("rev-parse", "HEAD")
            stop = {"head": head, "kind": "owner", "reason": reason,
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
        sys.stdout.write('HTTP/2 200\\nETag: "pulls-v3"\\n\\n' + json.dumps(unrelated) + "\\n")
        sys.exit(0)
    if (here / "publish-stop").exists():
        stopped = {{**base, "body": {stop_body!r}}}
        sys.stdout.write('HTTP/2 200\\nETag: "pulls-v2"\\n\\n' + json.dumps(stopped) + "\\n" + json.dumps(unrelated) + "\\n")
        sys.exit(0)
    if inm == '"pulls-v1"':
        with open(here / "saw-304", "a", encoding="utf-8") as seen:
            seen.write("304\\n")
        sys.stdout.write('HTTP/2 304\\nETag: "pulls-v1"\\n\\n')
        sys.exit(0)
    sys.stdout.write('HTTP/2 200\\nETag: "pulls-v1"\\n\\n' + json.dumps(base) + "\\n" + json.dumps(unrelated) + "\\n")
    sys.exit(0)
if args[:2] == ["pr", "list"]:
    sys.exit(1)
sys.exit(1)
''')
            with monkeypatch.context() as runner_env:
                runner_env.delenv("FORGE_NO_RUNNER", raising=False)
                runner_env.setenv("FORGE_RUNNER_PASS", "0.1")
                assert repo.forge("lanes").returncode == 0
            def debug_info():
                log = repo.path / ".git" / "forge" / "runner.log"
                gh_log = repo.bin / "gh-calls.jsonl"
                cfg = tmp_path / "config" / "forge"
                cfg_files = sorted(p.name for p in cfg.iterdir()) if cfg.is_dir() else []
                repos_txt = (cfg / "repos").read_text("utf-8") if (cfg / "repos").exists() else "<missing>"
                toml_txt = (repo.path / "forge.toml").read_text("utf-8") if (repo.path / "forge.toml").exists() else "<missing>"
                waiters = list((repo.path / ".git" / "forge").glob("github-waiter-*.sub"))
                return (f"waiters={waiters}\ncfg_files={cfg_files}\nrepos={repos_txt!r}\nforge.toml={toml_txt!r}\n"
                        f"runner.log:\n{log.read_text('utf-8') if log.exists() else '<missing>'}\n"
                        f"gh-calls:\n{gh_log.read_text('utf-8') if gh_log.exists() else '<missing>'}")

            # Wait until the shared watcher has polled, saved the ETag, and received two 304s without waking --wait.
            _wait_for(lambda: saw_304.exists() and saw_304.read_text("utf-8").count("304") >= 2,
                      timeout=20, detail=debug_info)
            assert wait.poll() is None, output.read_text(encoding="utf-8")
            assert output.read_text(encoding="utf-8") == ""
            trace_lines = (tmp_path / "wait-git.log").read_text(encoding="utf-8").splitlines()
            wt_lines = [line for line in trace_lines if "git worktree list" in line]
            assert len(wt_lines) <= 2, f"wt_lines={wt_lines}\n{debug_info()}"
            # Publish the blocking stop on GitHub; the shared watcher delivers it to --wait with no git fetch.
            publish_marker.touch()
            assert wait.wait(timeout=30) == 0, output.read_text(encoding="utf-8")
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
    if source == "shared watcher":
        _wait_for(lambda: _runner_exited(tmp_path), timeout=30)
        # Finish the last relevant remote item while an unrelated open PR remains; --wait reports no work left.
        finish_marker.touch()
        peer.git("checkout", "main")
        peer.git("merge", "--no-ff", "-m", "Merge ONE", branch)
        peer.git("push", "-q", "origin", "main")
        peer.git("push", "-q", "origin", "--delete", branch)
        repo.git("fetch", "-q", "--prune", "origin")
        # Clear any merge notice first, then confirm unrelated open PRs do not block the no-work return.
        merged_notice = repo.forge("next", "--wait", timeout=15)
        assert merged_notice.returncode == 0, merged_notice.stderr
        assert "Merged SHOP-1/ONE." in merged_notice.stdout, merged_notice.stdout
        idle = repo.forge("next", "--wait", timeout=15)
        assert idle.returncode == 0, idle.stderr
        assert idle.stdout == "No work is left.\n", idle.stdout
