"""A conflicted or unreadable story plan is isolated as its own blocker in workqueue.

Test-audit:
1. Protect per-story plan isolation in `workqueue.start_eligibility`, `workqueue.rows`,
   `work_queue.unfinished`, `nextstep._stories`, `machine._unblocks`, and `task.part_removed`:
   when approved stories have conflicting local vs published plan edits (`Refused`) or unreadable
   plan bytes, and an unapproved story awaiting approval has an inaccessible `plans/` directory
   (triggering `PermissionError` in `Path.is_file()` on POSIX, or unreadable bytes on Windows/root),
   `forge next --queue` derives every displayed story blocker from `workqueue.start_eligibility`,
   exits 0, isolates each broken story (including the unapproved story) as its own `Needs you`
   blocker, lists unrelated approved story parts as `Can start now`, and the background runner
   auto-starts unrelated approved story parts without failing the repo scan — on both new and
   upgraded repos.
2. Removing `path.is_file()` protection in `work_queue.read_doc`, filtering unapproved stories
   before handling plan read failures in `workqueue._start_eligibility`, omitting `by_item[key]`
   in `workqueue._start_eligibility`, or removing isolation in `work_queue.unfinished`,
   `nextstep._stories`, or `machine._unblocks` fails the `forge next --queue` blocker assertions
   or stops the background runner from auto-starting `GOOD-1/ONE`.
3. New; closest `tests/test_started_branches_claim_the_work.py::test_10_conflicting_local_and_published_builder_edits_refuse_without_changing_the_local_plan`
   and `tests/test_work_queue.py::test_3_restart_picks_eligible_work_in_saved_order`; `test_10`
   only checks that plain `forge next` refuses on one conflicted story and `test_3` only runs the
   runner with readable plans.
4. No test-only production seam; exercises the real `forge next --queue`, `forge sync`, and
   `forge lanes` background runner commands with only the existing `gh` and agent test edges.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from test_close import env  # noqa: F401 -- pytest fixture
from test_land import _agent, land  # noqa: F401 -- pytest fixture
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture
    TWO_PART_PLAN,
    _approve,
    _install_multi_gh,
    _runner_exited,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,
)
from test_work_queue import machine_cores

STORY = "isolate-conflicted-story-in-workqueue"

ONE_PART_PLAN = (
    TWO_PART_PLAN
    .replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |\n", "")
    .replace("2. Second part is done.\n", "")
)


def _make_conflicted_plan(repo, folder: Path, key: str, plan: str, tmp_path: Path) -> None:
    """Create diverging local and published edits to plans/<key>.md that fail git merge-file."""
    rel = f"plans/{key}.md"
    no_hooks = tmp_path / "no-hooks"
    no_hooks.mkdir(exist_ok=True)
    published_tree = tmp_path / f"published-{key}"
    repo.git("worktree", "add", "-q", "--detach", str(published_tree), f"origin/story/{key}")
    (published_tree / rel).write_text(
        plan.replace("Risks: none.", "Risks: published guidance differs."), encoding="utf-8",
    )
    repo.git("add", rel, cwd=published_tree)
    repo.git("-c", f"core.hooksPath={no_hooks}", "commit", "-qm", "Published builder edit", cwd=published_tree)
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", f"HEAD:refs/heads/story/{key}",
             cwd=published_tree)
    repo.git("worktree", "remove", "--force", str(published_tree))

    (folder / rel).write_text(
        plan.replace("Risks: none.", "Risks: local guidance differs."), encoding="utf-8",
    )
    repo.git("fetch", "-q", "origin")


def _upgrade_repo(repo, tmp_path: Path) -> None:
    """Simulate a repo upgraded from an earlier Forge pin to the installed release via forge sync."""
    release = repo.forge("--version").stdout.split()[-1]
    toml = repo.path / "forge.toml"
    original = toml.read_text(encoding="utf-8")
    no_hooks = tmp_path / "no-hooks"
    no_hooks.mkdir(exist_ok=True)
    toml.write_text(re.sub(r'version\s*=\s*"[^"]+"', 'version = "v1.0.0"', original), encoding="utf-8")
    repo.git("add", "forge.toml")
    repo.git("-c", f"core.hooksPath={no_hooks}", "commit", "-qm", "Pin earlier release")
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", "main")

    repo.git("switch", "-q", "-c", "fix/upgrade-release")
    toml.write_text(re.sub(r'version\s*=\s*"[^"]+"', f'version = "{release}"', toml.read_text("utf-8")),
                    encoding="utf-8")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    repo.git("add", "-A")
    repo.git("-c", f"core.hooksPath={no_hooks}", "commit", "-qm", f"Upgrade to {release}")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/upgrade-release")
    repo.git("branch", "-q", "-D", "fix/upgrade-release")
    repo.git("-c", f"core.hooksPath={no_hooks}", "push", "-q", "origin", "main")


@pytest.mark.platform
@pytest.mark.parametrize("repo_kind", ["new", "upgraded"])
def test_1_conflicted_or_unreadable_story_plan_is_isolated_from_unrelated_approved_stories(
    land, tmp_path, monkeypatch, claude_payload, runner_cleanup, repo_kind,
):
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    land.gh.respond("api", "user", stdout="alice\n")
    machine_cores(repo, 2)
    _agent(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")

    bad_plan = ONE_PART_PLAN.replace("# Two-part story", "# Conflicted story").replace("`one.txt`", "`bad.txt`")
    bad_folder = _setup_two_part_story(land, key="BAD-1", plan=bad_plan, fresh=True)
    _approve(land, bad_folder, bad_plan, claude_payload, monkeypatch)

    unreadable_plan = (
        ONE_PART_PLAN.replace("# Two-part story", "# Unreadable story").replace("`one.txt`", "`unread.txt`")
    )
    unreadable_folder = _setup_two_part_story(land, key="UNREAD-1", plan=unreadable_plan, fresh=False)
    _approve(land, unreadable_folder, unreadable_plan, claude_payload, monkeypatch)

    # A story awaiting approval whose plans directory becomes inaccessible must also surface its blocker.
    draft_plan = (
        ONE_PART_PLAN
        .replace("# Two-part story", "# Draft story")
        .replace("First part lands, then second part lands.", "Draft story changes before approval.")
        .replace("`one.txt`", "`draft.txt`")
    )
    draft_folder = _setup_two_part_story(land, key="DRAFT-1", plan=draft_plan, fresh=False)

    good_plan = ONE_PART_PLAN.replace("# Two-part story", "# Ready story").replace("`one.txt`", "`good.txt`")
    good_folder = _setup_two_part_story(land, key="GOOD-1", plan=good_plan, fresh=False)
    _approve(land, good_folder, good_plan, claude_payload, monkeypatch)

    if repo_kind == "upgraded":
        _upgrade_repo(repo, tmp_path)

    _make_conflicted_plan(repo, bad_folder, "BAD-1", bad_plan, tmp_path)
    (unreadable_folder / "plans/UNREAD-1.md").write_bytes(b"\xff\xfe\x00not utf-8")

    draft_plans = draft_folder / "plans"
    use_chmod = os.name != "nt" and getattr(os, "geteuid", lambda: 1)() != 0
    if use_chmod:
        draft_plans.chmod(0o000)
    else:
        (draft_plans / "DRAFT-1.md").write_bytes(b"\xff\xfe\x00not utf-8")

    try:
        queued = repo.forge("next", "--queue")
        assert queued.returncode == 0, queued.stdout + queued.stderr
        assert "[BAD-1] · Needs you · Resolve the conflicting edits to the story plan." in queued.stdout, queued.stdout
        assert "[UNREAD-1] · Needs you · Fix the unreadable story plan." in queued.stdout, queued.stdout
        assert "[DRAFT-1] · Needs you · Fix the unreadable story plan." in queued.stdout, queued.stdout
        assert "[GOOD-1/ONE] · Can start now · Start building." in queued.stdout, queued.stdout

        runner_log = repo.path / ".git/forge/runner.log"
        with monkeypatch.context() as run_env:
            run_env.delenv("FORGE_NO_RUNNER")
            started = repo.forge("lanes")
            assert started.returncode == 0, started.stdout + started.stderr
            _wait_for(
                lambda: runner_log.is_file() and "Started GOOD-1/ONE on " in runner_log.read_text("utf-8"),
                timeout=60,
                detail=lambda: runner_log.read_text("utf-8") if runner_log.is_file() else "no runner.log",
            )

        log_text = runner_log.read_text(encoding="utf-8")
        assert "[runner] startable failed:" not in log_text, log_text
        assert repo.git("branch", "--list", "task/GOOD-1-ONE"), log_text
        assert repo.git("branch", "--list", "task/BAD-1-*") == "", log_text
        assert repo.git("branch", "--list", "task/UNREAD-1-*") == "", log_text
        assert repo.git("branch", "--list", "task/DRAFT-1-*") == "", log_text
    finally:
        if use_chmod:
            draft_plans.chmod(0o755)
