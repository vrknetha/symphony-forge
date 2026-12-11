import json

import pytest

from test_after_another_story_task import OTHER
from test_story import DOC, claude_plan, hook, new_story, ready, setup

STORY = "forge-rejects-dependencies-whose-target"


@pytest.mark.parametrize(("after", "pending"), [
    ("TURN-1/T4", "roadmap"),
    ("TURN-1", "roadmap"),
    ("TURN-1/T4", "read draft"),
    ("TURN-1/T4", "new roadmap entry"),
    ("TURN-1", "new roadmap entry"),
])
def test_1_pending_dependencies_wait_for_the_requested_merges(repo, claude_payload, after, pending):
    setup(repo, keys=("SHOP", "TURN-1") if pending == "roadmap" else ("SHOP",))
    turn = ready(repo, "TURN-1", OTHER.replace("T4", "FIRST")) if pending == "read draft" else None
    shop = new_story(repo, "SHOP")
    if pending == "new roadmap entry":
        repo.write("plans/roadmap.json", json.dumps({"items": [{"key": "SHOP"}, {"key": "TURN-1"}]}))
        repo.git("add", "plans/roadmap.json")
        repo.git("commit", "-qm", "Add TURN-1 to the roadmap after SHOP branched")
        repo.git("push", "-q", "origin", "main")
    shopper = DOC.replace("| none | no |", f"| {after} | no |")
    repo.at(shop).write("plans/SHOP.md", shopper)
    read = repo.forge("read", "SHOP", cwd=shop)
    assert read.returncode == 0, read.stdout + read.stderr
    assert hook(repo, claude_plan(claude_payload, shopper, cwd=shop)).returncode == 0

    def waits():
        shown = repo.forge("next")
        assert any("SHOP/SAVE" in line and "TURN-1" in line and "merge" in line
                   for line in shown.stdout.splitlines()), shown.stdout + shown.stderr
        assert "Next: forge task start SHOP/SAVE" not in shown.stdout
        refused = repo.forge("task", "start", "SHOP/SAVE")
        assert refused.returncode == 1, refused.stderr
        assert "TURN-1" in refused.stderr and "merge first" in refused.stderr, refused.stderr

    waits()  # The target plan is missing or its draft has not named the part yet.
    if turn is None:
        turn = ready(repo, "TURN-1", OTHER)
    else:
        repo.at(turn).write("plans/TURN-1.md", OTHER)
        read = repo.forge("read", "TURN-1")
        assert read.returncode == 0, read.stdout + read.stderr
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
