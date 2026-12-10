import pytest

from test_after_another_story_task import OTHER
from test_story import DOC, claude_plan, hook, ready, setup

STORY = "forge-rejects-dependencies-whose-target"


@pytest.mark.parametrize("after", ["TURN-1/T4", "TURN-1"])
def test_1_pending_dependencies_wait_for_the_requested_merges(repo, claude_payload, after):
    setup(repo, keys=("SHOP", "TURN-1"))
    shopper = DOC.replace("| none | no |", f"| {after} | no |")
    shop = ready(repo, "SHOP", shopper)
    assert hook(repo, claude_plan(claude_payload, shopper, cwd=shop)).returncode == 0

    def waits():
        shown = repo.forge("next")
        assert any("SHOP/SAVE" in line and "TURN-1" in line and "merge" in line
                   for line in shown.stdout.splitlines()), shown.stdout + shown.stderr
        assert "Next: forge task start SHOP/SAVE" not in shown.stdout
        refused = repo.forge("task", "start", "SHOP/SAVE")
        assert refused.returncode == 1, refused.stderr
        assert "TURN-1" in refused.stderr and "merge first" in refused.stderr, refused.stderr

    waits()  # The target is on the roadmap and still has no plan.
    turn = ready(repo, "TURN-1", OTHER)
    waits()  # A written and reviewed plan is not a merge.
    assert hook(repo, claude_plan(claude_payload, OTHER, cwd=turn)).returncode == 0

    def merge(part):
        started = repo.forge("task", "start", f"TURN-1/{part}")
        assert started.returncode == 0, started.stderr
        repo.git("merge", "-q", "--no-ff", "-m", f"Merge turn part {part}", f"task/TURN-1-{part}")
        repo.git("push", "-q", "origin", "main")

    merge("T4")
    if after == "TURN-1":
        waits()
        merge("SHOW")

    shown = repo.forge("next")
    assert "Next: forge task start SHOP/SAVE" in shown.stdout, shown.stdout + shown.stderr
    started = repo.forge("task", "start", "SHOP/SAVE")
    assert started.returncode == 0, started.stderr
    assert repo.git("merge-base", "--is-ancestor", "origin/main", "task/SHOP-SAVE") == ""
