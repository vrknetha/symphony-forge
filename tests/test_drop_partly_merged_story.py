"""Owners can drop the remaining parts after the first part merges."""
import json
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_fix_drop import _github, _pr
from test_land import _agent
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN, _approve, _human_merge, _setup_two_part_story, land,
)

STORY = "once-any-part-merges-the-owner-cannot-cl-2"


@pytest.mark.parametrize("previously_held", [False, True], ids=["active", "held"])
def test_1_drop_partly_merged_story_keeps_merged_work_and_stops_remaining_parts(
    land, tmp_path, monkeypatch, claude_payload, previously_held,
):
    key = "SHOP-1"
    plan = TWO_PART_PLAN.replace("2. Second part is done.\n",
                                "2. Second part is done.\n3. Third part is done.\n")
    plan = plan.replace("\nNew moving parts:",
                        "| THREE | Third part | Third change | 3 | `three.txt` | none | ONE | no | |\n"
                        "\nNew moving parts:")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    _agent(land)
    folder = _setup_two_part_story(land, key=key, plan=plan)
    _approve(land, folder, plan, claude_payload, monkeypatch)
    repo = land.repo
    first = repo.forge("task", "start", f"{key}/ONE")
    assert first.returncode == 0, first.stdout + first.stderr
    part = Path(first.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    land.commit(part, "one.txt", "First part shipped\n", "Build the first part")
    branch = f"task/{key}-ONE"
    repo.git("push", "-q", "origin", branch, cwd=part)
    _human_merge(land, tmp_path, branch)
    repo.git("worktree", "remove", str(part))
    repo.git("branch", "-d", branch)
    repo.git("push", "origin", "--delete", branch)
    item = f"{key}/TWO"
    second = repo.forge("task", "start", item)
    assert second.returncode == 0, second.stdout + second.stderr
    part = Path(second.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    task_record = f".factory/stories/{key}/tasks/TWO.json"
    state = json.loads((part / task_record).read_text("utf-8"))
    state["stop"] = {"question": "Choose how to go on.", "tool": "claude"}
    land.commit(part, task_record, json.dumps(state), "Record a stop for the owner")
    repo.write(".git/forge/runner.json", json.dumps({"stopped": [item], "told": {}}))
    prs = _github(repo, [
        _pr("MERGED") | {"number": 7, "headRefName": branch},
        _pr("OPEN") | {"number": 8, "headRefName": f"task/{key}-TWO"},
    ])
    main = repo.git("ls-remote", "origin", "refs/heads/main")
    next_step = repo.forge("next")  # Register the repo so the machine-wide list includes it.
    assert next_step.returncode == 0, next_step.stdout + next_step.stderr

    def owner_views():
        context = repo.forge("hook", "context", input=json.dumps({"hook_event_name": "SessionStart"}))
        assert context.returncode == 0, context.stderr
        lanes = repo.forge("lanes", "--json")
        assert lanes.returncode == 0, lanes.stderr
        return context.stdout, [row["title"] for row in json.loads(lanes.stdout)["needs_you"]]

    context, needs_you = owner_views()
    assert f"{item}: You stopped this item." in context
    assert "Second part" in needs_you
    if previously_held:
        held = repo.forge("story", "drop", key, "--later")
        assert held.returncode == 0, held.stdout + held.stderr
        assert "Held: Two-part story." in owner_views()[0]

    dropped = repo.forge("story", "drop", key, "--because", "The first part is enough")
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    assert f"Dropped plan {key}." in dropped.stdout
    assert repo.git("ls-remote", "origin", "refs/heads/main") == main
    assert repo.git("show", "origin/main:one.txt") == "First part shipped"
    assert {pr["number"]: pr["state"] for pr in json.loads(prs.read_text("utf-8"))} == {
        7: "MERGED", 8: "CLOSED",
    }
    context, needs_you = owner_views()
    stale_lines = [line for line in context.splitlines()
                   if "Held: Two-part story." in line or f"{item}: You stopped this item." in line]
    assert stale_lines + needs_you == []
    for command in [
        ("task", "start", f"{key}/THREE"),
        *((action, f"{key}/TWO") for action in ("work", "close", "land", "merge")),
    ]:
        refused = repo.forge(*command)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert f"{key} is dropped" in refused.stderr, refused.stderr
