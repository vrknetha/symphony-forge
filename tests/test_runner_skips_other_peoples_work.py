"""Background runner skips other people's remote work and stops cleanly on already-merged duplicates.

Test-audit:
1. Protects two independent contracts from #686:
   (a) the background runner never picks up, checks out, builds, or pushes to another developer's
       remote-only open PR, start tag, or waiting story plan that has no published routine stop;
   (b) `forge close` and `forge land` stop cleanly when a duplicate local branch's item is already
       merged on the default branch instead of merging the default branch into it and causing a
       state-file merge conflict.
2. Any regression in `runner_recovery.partition` ownership filtering (for fixes, start tags, or
   waiting plans) or in `close`/`land` checking `origin/<default>` before `_merge_default` fails
   these tests.
3. Closest existing tests: `tests/test_runner_teammate_recovery.py` (only tests explicitly
   published routine stops) and `tests/test_orphan_runner.py` (only tests recovering the same
   developer's own orphaned work). New file because neither guards rejecting another developer's
   unstopped remote PR/start tag/waiting plan or stopping cleanly on a duplicate merged on default.
4. No production seam needed; exercises real Git clones, bare remote, `forge lanes` background
   runner, `forge close`, and `forge land` with third-party GitHub/worker edge stubs only.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import _end_left
from test_close import CLEAN, env  # noqa: F401 -- pytest fixture import
from test_land import _agent, land  # noqa: F401 -- pytest fixture import
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    TWO_PART_PLAN,
    _approve,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,
)
from test_runner_teammate_recovery import (
    _clone_env,
    _make_clone,
    _patch_multi_gh,
    _publish_stop_on_pr,
    _run_forge,
    _stop_clone_runner,
)
from test_story import approved_constitution

STORY = "runner-skips-other-peoples-work"
pytestmark = pytest.mark.platform


def _git_as(cwd: Path, email: str, name: str, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True,
    ).stdout.strip()


def test_1_runner_skips_teammates_remote_pr_start_tag_and_waiting_plan(land, tmp_path, monkeypatch, claude_payload):
    remote = tmp_path / "remote.git"
    _install_multi_gh(land, tmp_path)
    _patch_multi_gh(land)
    _agent(land, 'merge = "agent"\n')
    approved_constitution(land.repo)
    land.repo.git("push", "-q", "origin", "main")

    # Approved story whose parts are explicitly assigned to sakshi.
    task_key = "TEAMTASK"
    assigned_plan = TWO_PART_PLAN.replace(
        "| ONE | First part | First change | 1 | `one.txt` | none | | no | |",
        "| ONE | First part | First change | 1 | `one.txt` | none | | no | sakshi |",
    ).replace(
        "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |",
        "| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | sakshi |",
    )
    story_folder = _setup_two_part_story(land, key=task_key, plan=assigned_plan)
    _approve(land, story_folder, assigned_plan, claude_payload, monkeypatch)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
    land.repo.git("worktree", "remove", "--force", str(story_folder))
    land.repo.git("branch", "-D", f"story/{task_key}")

    # Teammate (sakshi) clones the repo with her own Git identity and GitHub login.
    clone_b = _make_clone(remote, tmp_path / "clone-sakshi")
    subprocess.run(["git", "config", "user.name", "Sakshi"], cwd=clone_b, check=True)
    subprocess.run(["git", "config", "user.email", "sakshi@example.com"], cwd=clone_b, check=True)
    env_b = _clone_env(os.environ, tmp_path / "cfg-sakshi", tmp_path / "home-sakshi",
                       login="sakshi", runner=False)
    env_b.update(
        GIT_AUTHOR_NAME="Sakshi", GIT_AUTHOR_EMAIL="sakshi@example.com",
        GIT_COMMITTER_NAME="Sakshi", GIT_COMMITTER_EMAIL="sakshi@example.com",
    )

    # 1) Sakshi's open fix PR (no routine stop): exact shape of another developer's active PR.
    open_slug = "teammate-open-pr"
    open_branch = f"fix/{open_slug}"
    started_open = _run_forge(
        land.repo.bin, clone_b, env_b,
        "fix", "start", "Teammate open pull request",
        "--done", "Teammate finishes their own pull request",
        "--slug", open_slug,
    )
    assert started_open.returncode == 0, started_open.stdout + started_open.stderr
    open_tree = tmp_path / f"clone-sakshi-fix-{open_slug}"
    (open_tree / "teammate.txt").write_text("sakshi work\n", encoding="utf-8")
    _git_as(open_tree, "sakshi@example.com", "Sakshi", "add", "teammate.txt")
    _git_as(open_tree, "sakshi@example.com", "Sakshi", "commit", "-q", "-m",
            "Teammate work\n\nProof list:\n- Done when: check: teammate owns this PR")
    _git_as(open_tree, "sakshi@example.com", "Sakshi", "push", "-q", "-u", "origin", open_branch)
    sakshi_open_head = _git_as(open_tree, "sakshi@example.com", "Sakshi", "rev-parse", "HEAD")
    (land.repo.bin / f"pr-fix-{open_slug}.json").write_text(json.dumps({
        "number": 1168,
        "state": "OPEN",
        "author": {"login": "sakshi"},
        "body": "<!-- forge:begin -->\n<!-- forge:end -->",
        "headRefName": open_branch,
        "baseRefName": "main",
        "headRefOid": sakshi_open_head,
        "isCrossRepository": False,
        "url": "https://github.com/acme/client/pull/1168",
    }), encoding="utf-8")

    # 2) Sakshi's freshly started fix (branch + start tag pushed by `fix start`, no PR yet).
    tag_slug = "teammate-start-only"
    tag_branch = f"fix/{tag_slug}"
    started_tag = _run_forge(
        land.repo.bin, clone_b, env_b,
        "fix", "start", "Teammate start-tag fix",
        "--done", "Teammate builds this fix on their own machine",
        "--slug", tag_slug,
    )
    assert started_tag.returncode == 0, started_tag.stdout + started_tag.stderr
    assert subprocess.run(
        ["git", "ls-remote", str(remote), f"refs/tags/forge-start/{tag_branch}"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    # Remove the remote branch head on origin so only refs/tags/forge-start/<branch> remains.
    subprocess.run(["git", "update-ref", "-d", f"refs/heads/{tag_branch}"], cwd=remote, check=True)

    # 3) Sakshi's waiting story plan pushed to origin/story/TEAMPLAN.
    plan_key = "TEAMPLAN"
    plan_branch = f"story/{plan_key}"
    started_story = _run_forge(
        land.repo.bin, clone_b, env_b,
        "story", "new", plan_key, "Teammate story plan",
    )
    assert started_story.returncode == 0, started_story.stdout + started_story.stderr
    plan_tree = tmp_path / f"clone-sakshi-story-{plan_key}"
    (plan_tree / f"plans/{plan_key}.md").write_text(TWO_PART_PLAN, encoding="utf-8")
    _git_as(plan_tree, "sakshi@example.com", "Sakshi", "add", f"plans/{plan_key}.md")
    _git_as(plan_tree, "sakshi@example.com", "Sakshi", "commit", "-q", "-m", "Draft teammate plan")
    _git_as(plan_tree, "sakshi@example.com", "Sakshi", "push", "-q", "-u", "origin", plan_branch)
    sakshi_plan_head = _git_as(plan_tree, "sakshi@example.com", "Sakshi", "rev-parse", "HEAD")

    # 4) Sakshi's explicitly assigned remote task with an open PR carrying a published routine stop.
    task_item = f"{task_key}/ONE"
    task_branch = f"task/{task_key}-ONE"
    started_task = _run_forge(land.repo.bin, clone_b, env_b, "task", "start", task_item)
    assert started_task.returncode == 0, started_task.stdout + started_task.stderr
    task_tree = tmp_path / f"clone-sakshi-{task_key}-ONE"
    (task_tree / "one.txt").write_text("sakshi task work\n", encoding="utf-8")
    _git_as(task_tree, "sakshi@example.com", "Sakshi", "add", "one.txt")
    _git_as(task_tree, "sakshi@example.com", "Sakshi", "commit", "-q", "-m",
            "Sakshi task work\n\nProof list:\n- 1: check: sakshi owns this task")
    _git_as(task_tree, "sakshi@example.com", "Sakshi", "push", "-q", "-u", "origin", task_branch)
    sakshi_task_head = _git_as(task_tree, "sakshi@example.com", "Sakshi", "rev-parse", "HEAD")
    (land.repo.bin / f"pr-task-{task_key}-ONE.json").write_text(json.dumps({
        "number": 1169,
        "state": "OPEN",
        "author": {"login": "sakshi"},
        "body": "<!-- forge:begin -->\n<!-- forge:end -->",
        "headRefName": task_branch,
        "baseRefName": "main",
        "headRefOid": sakshi_task_head,
        "isCrossRepository": False,
        "url": "https://github.com/acme/client/pull/1169",
    }), encoding="utf-8")
    _publish_stop_on_pr(land.repo.bin, task_branch, sakshi_task_head, recipient_login="sakshi")

    # Advance main so Sakshi's open PRs are behind default (the exact trigger that caused commits to be pushed).
    land.commit(land.repo.path, "main-moved.txt", "main advanced\n", "Advance default branch")
    land.repo.git("push", "-q", "origin", "main")

    # Kirti (owner of land.repo, login "kirti", email forge-test@example.com) starts her own fix.
    monkeypatch.setenv("FAKE_GH_LOGIN", "kirti")
    own_slug = "kirti-own-fix"
    own_branch = f"fix/{own_slug}"
    started_own = land.repo.forge(
        "fix", "start", "Kirti's own fix",
        "--done", "Kirti's fix lands cleanly",
        "--slug", own_slug,
    )
    assert started_own.returncode == 0, started_own.stdout + started_own.stderr
    own_tree = tmp_path / f"repo-fix-{own_slug}"
    land.commit(own_tree, "kirti.txt", "kirti work\n",
                "Kirti change\n\nProof list:\n- Done when: check: Kirti's fix lands cleanly")
    land.reviews(CLEAN)

    try:
        with monkeypatch.context() as live:
            live.delenv("FORGE_NO_RUNNER", raising=False)
            live.setenv("FORGE_RUNNER_TICK", "0.05")
            live.setenv("FORGE_RUNNER_PASS", "0.2")
            live.setenv("FORGE_NETWORK_RETRY_WAIT", "0.05")
            assert land.repo.forge("lanes").returncode == 0

        _wait_for(
            lambda: (land.repo.bin / f"merged-fix-{own_slug}").exists() and _runner_exited(tmp_path),
            timeout=60,
            detail=lambda: _runner_log(land),
        )

        # Kirti's own fix merged cleanly.
        merges = [json.loads(line) for line in (land.repo.bin / "merge-order.jsonl").read_text("utf-8").splitlines()]
        assert merges == [own_branch], merges

        # Sakshi's open PR tip on origin is completely untouched, with no worktree on Kirti's machine.
        remote_open_head = subprocess.run(
            ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{open_branch}"],
            capture_output=True, text=True, check=True,
        ).stdout.split()[0]
        assert remote_open_head == sakshi_open_head, (
            f"Runner pushed commits to teammate's PR branch!\n{_runner_log(land)}"
        )
        assert not (tmp_path / f"repo-fix-{open_slug}").exists()
        assert not (land.repo.bin / f"merged-fix-{open_slug}").exists()

        # Sakshi's start-tag fix was never picked up, checked out, pushed, or merged.
        assert subprocess.run(
            ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{tag_branch}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip() == ""
        assert not (tmp_path / f"repo-fix-{tag_slug}").exists()
        assert not (land.repo.bin / f"merged-fix-{tag_slug}").exists()

        # Sakshi's waiting story plan was never checked out or modified by Kirti's runner.
        remote_plan_head = subprocess.run(
            ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{plan_branch}"],
            capture_output=True, text=True, check=True,
        ).stdout.split()[0]
        assert remote_plan_head == sakshi_plan_head
        assert not (tmp_path / f"repo-story-{plan_key}").exists()

        # Sakshi's explicitly assigned remote task was never claimed, checked out, pushed, or merged
        # even with a published routine stop on its PR.
        remote_task_head = subprocess.run(
            ["git", "ls-remote", "--heads", str(remote), f"refs/heads/{task_branch}"],
            capture_output=True, text=True, check=True,
        ).stdout.split()[0]
        assert remote_task_head == sakshi_task_head, (
            f"Runner touched teammate's explicitly assigned task!\n{_runner_log(land)}"
        )
        assert not (tmp_path / f"repo-{task_key}-ONE").exists()
        assert not (land.repo.bin / f"merged-task-{task_key}-ONE").exists()
    finally:
        _stop_clone_runner(tmp_path / "config")
        _end_left(tmp_path)


def test_2_close_and_land_stop_cleanly_when_item_already_merged_on_default(env, tmp_path):
    item, where = env.start_fix({"shared.txt": "duplicate work\n"})
    branch = f"fix/{item}"
    # Simulate another copy of the same fix merging onto origin/main first with conflicting content
    # and its own .factory/fixes/<item>.json state file.
    remote = tmp_path / "remote.git"
    other = _make_clone(remote, tmp_path / "other-clone")
    (other / "shared.txt").write_text("owner's merged work\n", encoding="utf-8")
    state_rel = f".factory/fixes/{item}.json"
    (other / state_rel).parent.mkdir(parents=True, exist_ok=True)
    (other / state_rel).write_text(json.dumps({
        "branch": branch,
        "status": "merged",
        "why": "Owner's copy of the fix",
        "done_when": "Owner merged it first",
        "kind": "fix",
    }, indent=2) + "\n", encoding="utf-8")
    _git_as(other, "owner@example.com", "Owner", "add", "shared.txt", state_rel)
    _git_as(other, "owner@example.com", "Owner", "commit", "-q", "-m", f"Merge owner's {item}")
    _git_as(other, "owner@example.com", "Owner", "push", "-q", "origin", "main")

    # Closing the duplicate copy must stop cleanly without merging origin/main or leaving conflicts.
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert f"{item} is already merged on main." in closed.stdout, closed.stdout
    assert subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=where).returncode != 0
    assert json.loads((where / state_rel).read_text(encoding="utf-8"))["branch"] == branch
    assert not env.repo.git("status", "--porcelain", cwd=where)

    # Landing the duplicate copy also stops cleanly without trying to merge or leaving conflicts.
    landed = env.repo.forge("land", item)
    assert landed.returncode == 0, landed.stdout + landed.stderr
    assert f"{item} is already merged on main." in landed.stdout, landed.stdout
    assert subprocess.run(["git", "rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=where).returncode != 0
    assert json.loads((where / state_rel).read_text(encoding="utf-8"))["branch"] == branch
    assert not env.gh_calls("pr", "merge")
