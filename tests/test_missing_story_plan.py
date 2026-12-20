"""Real Git and Forge prove rollback and the recovery path for a missing plan."""

import pytest

from test_intakes_join_existing_story import (  # noqa: F401
    intake, land, env, _signed_off, _offer, _back, _plan, approved_constitution,
)
from test_start_sorts_ideas import _land_setup

pytestmark = pytest.mark.platform

STORY = "forge-creates-the-story-branch-and-workt"


def test_1_failed_plan_write_removes_the_new_branch_and_worktree(intake):
    repo, top, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)
    blocked = top / "plans/SAVE.md/keep.txt"
    blocked.parent.mkdir(parents=True)
    blocked.write_text("Keep this file.", encoding="utf-8")
    _land_setup(repo, top, "block-plan-write")

    before = repo.git("worktree", "list", "--porcelain", cwd=top)
    failed = _back(intake, _offer(intake, "Save baskets"), _plan())

    assert failed.returncode != 0
    assert repo.git("branch", "--list", "story/SAVE", cwd=top) == ""
    assert repo.git("worktree", "list", "--porcelain", cwd=top) == before
    assert "could not save the plan" in failed.stderr
    assert "Traceback" not in failed.stderr


@pytest.mark.parametrize("checked_out", [True, False], ids=["worktree", "branch"])
def test_2_missing_plan_reports_safe_drop(intake, checked_out):
    repo, top, owner, *_ = intake
    _signed_off(intake)
    approved_constitution(repo, where=top)
    offered = _offer(intake, "Save baskets")
    folder = top.parent / "orphan-story"
    if checked_out:
        repo.git("worktree", "add", "-b", "story/SAVE", str(folder), "main", cwd=top)
    else:
        repo.git("branch", "story/SAVE", "main", cwd=top)

    next_step = repo.forge("next", cwd=top)
    assert next_step.returncode == 0, next_step.stderr
    started = owner.forge("start", "Save baskets", cwd=top)
    assert started.returncode != 0
    handed_back = _back(intake, offered, _plan())
    assert handed_back.returncode != 0
    for message in (next_step.stdout, started.stderr, handed_back.stderr):
        assert "Story SAVE has no plan." in message
        assert 'forge story drop SAVE --because "The plan is missing"' in message
        assert "Traceback" not in message

    drop = ("story", "drop", "SAVE", "--because", "The plan is missing")
    if checked_out:
        local = folder / "local-notes.txt"
        local.write_text("Keep my notes.", encoding="utf-8")
        refused = repo.forge(*drop, cwd=top)
        assert refused.returncode != 0
        assert local.read_text(encoding="utf-8") == "Keep my notes."
        assert repo.git("branch", "--list", "story/SAVE", cwd=top)
        local.unlink()

    dropped = repo.forge(*drop, cwd=top)
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    assert repo.git("branch", "--list", "story/SAVE", cwd=top) == ""
    assert not folder.exists()
    assert _offer(intake, "Save baskets")["role"] == "explorer"
