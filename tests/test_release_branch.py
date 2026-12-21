"""Release a tested default commit and keep production separate from daily work.

Audit:
1. Protect the default-branch opt-in, atomic command release, and real push hook at their CLI/Git
   boundaries; a production pull request must not finish daily work.
2. A release without exact proof, a non-fast-forward, a changed expected tip, a tag collision, or
   one rejected atomic ref must leave the other ref alone; work and runner invocations must not
   publish production.
3. Closest coverage is tests/test_close_incoming_release.py,
   tests/test_testplace_fullrun.py::test_5_release_and_signoff_wait_for_a_green_full_run, and
   tests/test_githooks.py::test_21_pre_push. This file adds the command and opt-in cases those
   tests do not cover; test_githooks owns manual real pushes.
4. No production seam is needed; the tests use the Forge command, Git hooks, a bare remote, and the
   existing GitHub CLI stub.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_close import GREEN, env as close_env  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_process_tracker,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,
)  # noqa: F401

STORY = "FORGE-RELEASEBRANCH-1"


def _install_pre_push(repo) -> None:
    hook = repo.path / ".git" / "hooks" / "pre-push"
    hook.write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" '
                    f'"{(repo.bin / "forge").as_posix()}" hook pre-push "$@"\n',
                    encoding="utf-8")
    hook.chmod(0o755)


def _no_hooks(repo) -> Path:
    folder = repo.path.parent / "no-hooks"
    folder.mkdir(exist_ok=True)
    repo.git("config", "core.hooksPath", str(folder))
    return folder


def _enable_release(repo, branch: str = "production", *, merge_agent: bool = False,
                    repo_name: str = "client") -> str:
    """Make an opted-in repo with an existing production ref, then install its real push hook."""
    base = repo.git("rev-parse", "HEAD")
    _no_hooks(repo)
    repo.git("push", "-q", "origin", f"{base}:refs/heads/{branch}")
    version = repo.forge("--version").stdout.split()[-1]
    settings = (f'version = "{version}"\nrepo = "{repo_name}"\n'
                f'release_branch = "{branch}"\n'
                'checks = ["tests", "forge-pr-check"]\n'
                + ('merge = "agent"\n' if merge_agent else ''))
    repo.write("forge.toml", settings)
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Opt in to a production branch")
    repo.git("push", "-q", "origin", "HEAD:refs/heads/main")
    repo.git("config", "--unset", "core.hooksPath")
    _install_pre_push(repo)
    return repo.git("rev-parse", "HEAD")


def _set_status(gh, sha: str, state: str | None, *, companion: str | None = None) -> None:
    statuses = [] if state is None else [{"context": "forge-full-suite", "state": state}]
    if companion is not None:
        statuses.append({"context": "forge-companion-suite", "state": companion})
    gh.respond("api", f"repos/{{owner}}/{{repo}}/commits/{sha}/statuses",
               stdout=json.dumps(statuses))


def _remote(repo, ref: str) -> str | None:
    result = subprocess.run(["git", "ls-remote", "--refs", "origin", ref], cwd=repo.path,
                            capture_output=True, text=True, encoding="utf-8", check=True)
    return result.stdout.split()[0] if result.stdout.split() else None


def _write_update(repo, reject: str | None) -> Path:
    remote = Path(repo.git("remote", "get-url", "origin"))
    hook = remote / "hooks" / "update"
    hook.write_text("#!/bin/sh\n"
                    f"[ \"$1\" = {json.dumps(reject or '')} ] && exit 1\n"
                    "exit 0\n", encoding="utf-8")
    hook.chmod(0o755)
    return hook


def _nightly(gh, branch: str, conclusion: str) -> None:
    endpoint = "repos/{owner}/{repo}/actions/workflows/forge.yml/runs"
    runs = [] if conclusion == "none" else [{
        "id": 77, "display_title": f"{branch} full run", "name": "Full test suite",
        "head_branch": branch, "event": "schedule", "conclusion": conclusion,
        "created_at": "2026-11-30T10:00:00Z", "html_url": "https://github.com/acme/shop/actions/runs/77",
    }]
    for event in ("schedule", "workflow_dispatch"):
        gh.respond("api", endpoint, "--method", "GET", "--raw-field", f"event={event}",
                   "--raw-field", f"branch={branch}", "--raw-field", "per_page=20",
                   stdout=json.dumps({"workflow_runs": runs if event == "schedule" else []}))


def _ready_task(work, task: str = "T1") -> tuple[str, str]:
    repo, gh = work.repo, work.gh
    item, _ = work.start_task(task)
    work.open_pr("")
    work.checks(GREEN)
    closed = work.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    branch = f"task/SHOP-{task}"
    head = repo.git("rev-parse", f"origin/{branch}")
    pr = {"number": 7, "state": "OPEN", "baseRefName": "develop", "headRefName": branch,
          "headRefOid": head, "mergedAt": None, "body": "", "isDraft": False,
          "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "title": "Save a basket"}
    gh.respond("pr", "list", "--head", stdout=json.dumps([pr]))
    gh.respond("pr", "view", branch, "--json",
               "number,state,baseRefName,headRefName,headRefOid,title,isDraft,body",
               stdout=json.dumps(pr))
    gh.respond("pr", "view", "7", "--json", "state", "--jq", ".state", stdout="OPEN")
    return item, branch


@pytest.mark.platform
def test_1_daily_work_follows_the_default_branch_and_the_setting_is_checked(close_env, monkeypatch):
    work = close_env
    repo, gh = work.repo, work.gh
    settings = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", settings + 'release_branch = "main"\nmerge = "agent"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Keep production on main")
    repo.git("push", "-q", "origin", "main")
    repo.git("branch", "-m", "develop")
    repo.git("push", "-q", "-u", "origin", "develop")
    remote = Path(repo.git("remote", "get-url", "origin"))
    subprocess.run(["git", "--git-dir", str(remote), "symbolic-ref", "HEAD",
                    "refs/heads/develop"], check=True, capture_output=True)
    repo.git("remote", "set-head", "origin", "develop")

    item, folder = work.start_fix()
    branch = f"fix/{item}"
    head = repo.git("rev-parse", "HEAD", cwd=folder)
    production_pr = {"number": 18, "state": "MERGED", "baseRefName": "main",
                     "headRefName": branch, "headRefOid": head, "mergedAt": "2026-11-30T10:00:00Z",
                     "body": "", "isDraft": False}
    # No default-branch pull request exists yet. A merged production pull request must not finish it.
    gh.respond("pr", "list", "--head", stdout=json.dumps([production_pr]))
    closed = work.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    head = repo.git("rev-parse", f"origin/{branch}")
    production_pr["headRefOid"] = head
    created = gh.calls("pr", "create")
    assert created and "--base" in created[-1] and created[-1][created[-1].index("--base") + 1] == "develop"
    base = repo.git("rev-parse", "origin/develop")
    pull_check = repo.forge("hook", "pr-check", "--base", base, "--head", head,
                            "--branch", branch)
    assert pull_check.returncode == 0, pull_check.stdout + pull_check.stderr
    assert f"forge-pr-check passed for {branch}." in pull_check.stdout

    # Land reads the same GitHub pull request list. Keep the production PR and expose the open
    # default-branch PR created by close; land must continue through that one.
    default_pr = {"number": 7, "state": "OPEN", "baseRefName": "develop",
                  "headRefName": branch, "headRefOid": head, "mergedAt": None,
                  "body": "", "isDraft": False, "mergeable": "MERGEABLE",
                  "mergeStateStatus": "CLEAN", "title": "Fix the login typo"}
    gh.respond("pr", "list", "--head", stdout=json.dumps([production_pr, default_pr]))
    gh.respond("pr", "view", branch, "--json",
               "number,state,baseRefName,headRefName,headRefOid,title,isDraft,body",
               stdout=json.dumps(default_pr))
    gh.respond("pr", "merge", "7")
    gh.respond("pr", "view", "7", "--json", "state", "--jq", ".state", stdout="MERGED")
    land = repo.forge("land", item)
    assert land.returncode == 0, land.stdout + land.stderr
    assert "Merging" in land.stdout
    assert gh.calls("pr", "merge", "7")

    # A full run and the nightly merge hold follow develop, the real bare-remote default branch.
    current = (repo.path / "forge.toml").read_text("utf-8")
    command = f'"{Path(sys.executable).as_posix()}" -c "pass"'
    repo.write("forge.toml", current + f"test = {json.dumps(command)}\n")
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Set the full test command")
    repo.git("push", "-q", "origin", "develop")
    tested = repo.git("rev-parse", "HEAD")
    gh.respond("api", "--method", "POST", stdout="{}")
    full_run = repo.forge("test", "--full")
    assert full_run.returncode == 0, full_run.stdout + full_run.stderr
    assert gh.calls("api", path=f"statuses/{tested}")
    posts = gh.calls("api", "--method", "POST", path=f"statuses/{tested}")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    monkeypatch.setenv("FORGE_GROUP", "1")
    scheduled = repo.forge("test", "--full")
    assert scheduled.returncode == 0, scheduled.stdout + scheduled.stderr
    assert gh.calls("api", "--method", "POST", path=f"statuses/{tested}") == posts
    monkeypatch.delenv("GITHUB_EVENT_NAME")
    monkeypatch.delenv("GITHUB_RUN_ID")
    monkeypatch.delenv("FORGE_GROUP")
    next_step = repo.forge("next")
    assert next_step.returncode == 0, next_step.stdout + next_step.stderr

    # The main nightly result is failed while develop passes; only develop is queried for the hold.
    item, _ = _ready_task(work)
    _nightly(gh, "main", "failure")
    _nightly(gh, "develop", "success")
    gh.respond("pr", "merge", "7", exit=1, stderr="GitHub refused this merge")
    main_failed = repo.forge("merge", item)
    assert main_failed.returncode != 0
    assert "full run" not in main_failed.stderr.lower()
    nightly_calls = gh.calls("api", path="actions/workflows/forge.yml/runs")
    assert any("branch=develop" in " ".join(call) for call in nightly_calls)
    assert not any("branch=main" in " ".join(call) for call in nightly_calls)

    # Then main passes while develop fails: the develop run holds the merge.
    _nightly(gh, "main", "success")
    _nightly(gh, "develop", "failure")
    develop_failed = repo.forge("merge", item)
    assert develop_failed.returncode != 0
    assert "develop full run" in develop_failed.stderr
    assert not any("branch=main" in " ".join(call)
                   for call in gh.calls("api", path="actions/workflows/forge.yml/runs"))

    # The command path refuses a same-branch setting and a missing production branch with a repair.
    for configured, problem in (("develop", "different branch"), ("missing-production", "does not exist")):
        current = (repo.path / "forge.toml").read_text("utf-8")
        changed = "\n".join(
            f'release_branch = "{configured}"' if line.startswith("release_branch = ") else line
            for line in current.splitlines()) + "\n"
        repo.write("forge.toml", changed)
        repo.git("add", "forge.toml")
        repo.git("commit", "-q", "-m", "Check the release branch setting")
        repo.git("push", "-q", "origin", "HEAD:refs/heads/develop")
        repo.git("fetch", "-q", "origin", "develop")
        refused = repo.forge("release", "v1.4.0")
        assert refused.returncode != 0
        assert configured in refused.stderr and problem in refused.stderr
        assert "set release_branch" in refused.stderr

    # An unset setting keeps the established manual tag path.
    current = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("forge.toml", current.replace('release_branch = "missing-production"\n', ""))
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Keep the one-branch release path")
    repo.git("push", "-q", "origin", "HEAD:refs/heads/develop")
    unset = repo.forge("release", "v1.4.0")
    assert unset.returncode != 0
    assert "uses one branch" in unset.stderr and "git push origin v1.4.0" in unset.stderr


@pytest.mark.platform
def test_2_release_fast_forwards_the_release_branch_and_pushes_it_with_the_tag(repo, gh, tmp_path):
    base = _enable_release(repo)
    first = repo.git("rev-parse", "HEAD")
    _set_status(gh, first, "success")
    released = repo.forge("release", "v1.4.0")
    assert released.returncode == 0, released.stdout + released.stderr
    assert _remote(repo, "refs/heads/production") == first
    tag_object = _remote(repo, "refs/tags/v1.4.0")
    assert tag_object
    assert repo.git("rev-parse", f"{tag_object}^{{commit}}") == first

    retry = repo.forge("release", "v1.4.0")
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert "already released" in retry.stdout

    # Missing and failed exact-commit proof leave both refs untouched.
    repo.write("daily.txt", "daily work\n")
    repo.git("add", "daily.txt")
    repo.git("commit", "-q", "-m", "Continue work on main")
    second = repo.git("rev-parse", "HEAD")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin",
             "HEAD:refs/heads/main")
    before = _remote(repo, "refs/heads/production")
    missing = repo.forge("release", "v1.4.1")
    assert missing.returncode != 0 and "has no green full test run" in missing.stderr
    assert _remote(repo, "refs/heads/production") == before
    assert _remote(repo, "refs/tags/v1.4.1") is None
    _set_status(gh, second, "failure")
    failed = repo.forge("release", "v1.4.1")
    assert failed.returncode != 0 and "full test run" in failed.stderr
    assert _remote(repo, "refs/heads/production") == before
    assert _remote(repo, "refs/tags/v1.4.1") is None

    # Move production between Forge's snapshot and its actual push. The local pre-push hook sees
    # that its expected old value changed and refuses both refs. A retry may publish the tag alone.
    _set_status(gh, second, "success")
    hook = repo.path / ".git" / "hooks" / "pre-push"
    original_hook = hook.read_text("utf-8")
    remote = Path(repo.git("remote", "get-url", "origin"))
    hook.write_text(f'#!/bin/sh\ngit --git-dir="{remote.as_posix()}" update-ref '
                    f'refs/heads/production {second}\nexec "{Path(sys.executable).as_posix()}" '
                    f'"{(repo.bin / "forge").as_posix()}" hook pre-push "$@"\n', encoding="utf-8")
    hook.chmod(0o755)
    moved = repo.forge("release", "v1.4.1")
    assert moved.returncode != 0 and "changed before Forge could publish" in moved.stderr
    assert _remote(repo, "refs/heads/production") == second
    assert _remote(repo, "refs/tags/v1.4.1") is None
    hook.write_text(original_hook, encoding="utf-8")
    hook.chmod(0o755)
    tag_only = repo.forge("release", "v1.4.1")
    assert tag_only.returncode == 0, tag_only.stdout + tag_only.stderr
    assert _remote(repo, "refs/heads/production") == second
    assert _remote(repo, "refs/tags/v1.4.1")

    # A server rejection of the tag ref must reject the atomic branch advance too. After the
    # failed attempt, removing the rejection lets the same tag finish the release.
    repo.write("daily.txt", "more daily work\n")
    repo.git("add", "daily.txt")
    repo.git("commit", "-q", "-m", "Continue work again")
    third = repo.git("rev-parse", "HEAD")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin",
             "HEAD:refs/heads/main")
    _set_status(gh, third, "success")
    update_hook = _write_update(repo, "refs/tags/v1.4.2")
    rejected = repo.forge("release", "v1.4.2")
    assert rejected.returncode != 0
    assert _remote(repo, "refs/heads/production") == second
    assert _remote(repo, "refs/tags/v1.4.2") is None
    update_hook.unlink()
    retried = repo.forge("release", "v1.4.2")
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert _remote(repo, "refs/heads/production") == third
    assert _remote(repo, "refs/tags/v1.4.2")

    # An unrelated tag collision stays intact and does not move production.
    repo.write("daily.txt", "latest daily work\n")
    repo.git("add", "daily.txt")
    repo.git("commit", "-q", "-m", "Make the next default commit")
    fourth = repo.git("rev-parse", "HEAD")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin",
             "HEAD:refs/heads/main")
    repo.git("tag", "-a", "v1.4.3", "-m", "Unrelated tag", second)
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin",
             "refs/tags/v1.4.3")
    _set_status(gh, fourth, "success")
    collision = repo.forge("release", "v1.4.3")
    assert collision.returncode != 0 and "already exists" in collision.stderr
    assert _remote(repo, "refs/heads/production") == third
    assert _remote(repo, "refs/tags/v1.4.3")

    # Make production diverge from the default branch. It cannot be rewritten to release fourth.
    writer = tmp_path / "production-writer"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(writer))
    repo.git("checkout", "-q", "production", cwd=writer)
    (writer / "production-only.txt").write_text("production change\n", encoding="utf-8")
    repo.git("add", "production-only.txt", cwd=writer)
    repo.git("commit", "-q", "-m", "Move production separately", cwd=writer)
    divergent = repo.git("rev-parse", "HEAD", cwd=writer)
    repo.git("push", "-q", "origin", "production", cwd=writer)
    _set_status(gh, fourth, "success")
    non_fast_forward = repo.forge("release", "v1.4.4")
    assert non_fast_forward.returncode != 0 and "cannot move forward" in non_fast_forward.stderr
    assert _remote(repo, "refs/heads/production") == divergent
    assert _remote(repo, "refs/tags/v1.4.4") is None


@pytest.mark.platform
def test_3_push_hook_and_agent_merge_cannot_skip_the_release_checks(repo, gh, monkeypatch, tmp_path):
    target = _enable_release(repo, merge_agent=True)
    _set_status(gh, target, "success")

    # The manual production branch push and version tag both pass the same exact-commit gate.
    advanced = subprocess.run(["git", "push", "origin", f"{target}:refs/heads/production"],
                              cwd=repo.path, capture_output=True, text=True, encoding="utf-8")
    assert advanced.returncode == 0, advanced.stderr
    assert _remote(repo, "refs/heads/production") == target
    repo.git("tag", "-a", "v2.0.0", "-m", "Release", target)
    tagged = subprocess.run(["git", "push", "origin", "refs/tags/v2.0.0"], cwd=repo.path,
                            capture_output=True, text=True, encoding="utf-8")
    assert tagged.returncode == 0, tagged.stderr
    tagged_ref = _remote(repo, "refs/tags/v2.0.0")

    # A failed exact full run cannot be replaced by a 403 from branch protection.
    repo.write("not-tested.txt", "not included in the release\n")
    repo.git("add", "not-tested.txt")
    repo.git("commit", "-q", "-m", "Advance the daily branch")
    newest = repo.git("rev-parse", "HEAD")
    repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin",
             "HEAD:refs/heads/main")
    _set_status(gh, newest, "failure")
    gh.respond("api", "repos/{owner}/{repo}/branches/production/protection", exit=1,
               stderr="HTTP 403: branch protection is unavailable")
    repo.git("tag", "-a", "v2.0.1", "-m", "Failed full run", newest)
    failed_proof = subprocess.run(["git", "push", "origin",
                                  "refs/heads/main:refs/heads/production",
                                  "refs/tags/v2.0.1"],
                                  cwd=repo.path, capture_output=True, text=True, encoding="utf-8")
    assert failed_proof.returncode != 0 and "full test run" in failed_proof.stderr
    assert _remote(repo, "refs/heads/production") == target
    assert _remote(repo, "refs/tags/v2.0.1") is None
    assert not gh.calls("api", path="branches/production/protection")

    # A version tag may identify a green commit already on production after develop has moved.
    _set_status(gh, target, "success")
    repo.git("tag", "-a", "v2.0.5", "-m", "Tag the published production commit", target)
    production_tag = subprocess.run(["git", "push", "origin", "refs/tags/v2.0.5"],
                                    cwd=repo.path, capture_output=True, text=True, encoding="utf-8")
    assert production_tag.returncode == 0, production_tag.stderr
    assert _remote(repo, "refs/tags/v2.0.5")

    # Production refs cannot be deleted or rewritten through the hook.
    deleted = subprocess.run(["git", "push", "origin", ":refs/heads/production"],
                             cwd=repo.path, capture_output=True, text=True, encoding="utf-8")
    assert deleted.returncode != 0
    assert _remote(repo, "refs/heads/production") == target

    # Green proof on another branch does not make that branch a release of the default tip.
    repo.git("switch", "-q", "-c", "wrong-green-branch")
    repo.write("wrong-branch.txt", "not on main\n")
    repo.git("add", "wrong-branch.txt")
    repo.git("commit", "-q", "-m", "Change the wrong branch")
    wrong = repo.git("rev-parse", "HEAD")
    _set_status(gh, wrong, "success")
    refused = subprocess.run(["git", "push", "origin", "HEAD:refs/heads/production"],
                             cwd=repo.path, capture_output=True, text=True, encoding="utf-8")
    assert refused.returncode != 0 and "latest commit on main" in refused.stderr
    assert _remote(repo, "refs/heads/production") == target

    repo.git("tag", "-f", "-a", "v2.0.0", "-m", "Rewrite the published tag", wrong)
    rewritten = subprocess.run(["git", "push", "--force", "origin", "refs/tags/v2.0.0"],
                               cwd=repo.path, capture_output=True, text=True, encoding="utf-8")
    assert rewritten.returncode != 0
    assert _remote(repo, "refs/tags/v2.0.0") == tagged_ref

    # Neither worker nor runner may use the command, even when the repo allows agent merges.
    for name in ("FORGE_WORKER", "FORGE_RUNNER"):
        monkeypatch.setenv(name, "1")
        blocked = repo.forge("release", "v2.0.2")
        assert blocked.returncode != 0 and "Only the owner" in blocked.stderr
        assert _remote(repo, "refs/heads/production") == target
        assert _remote(repo, "refs/tags/v2.0.2") is None
        monkeypatch.delenv(name)

    # Daily coordination does not call or suggest a release. Release admission never asks the
    # branch-protection API for proof; only the commit's full-suite status is evidence.
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    monkeypatch.delenv("FORGE_RUNNER", raising=False)
    next_step = repo.forge("next")
    assert next_step.returncode == 0, next_step.stdout + next_step.stderr
    assert "forge release" not in next_step.stdout
    assert not gh.calls("api", path="branches/production/protection")
    assert gh.calls("api", path=f"commits/{target}/statuses")

    # A normally woken runner exits on an empty queue and leaves production refs alone.
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    runner = SimpleNamespace(repo=repo)
    _install_process_tracker(runner, tmp_path)
    lanes = repo.forge("lanes")
    assert lanes.returncode == 0, lanes.stdout + lanes.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45,
              detail=lambda: _runner_log(runner))
    assert "forge release" not in _runner_log(runner)
    assert _remote(repo, "refs/heads/production") == target
    assert _remote(repo, "refs/tags/v2.0.2") is None
