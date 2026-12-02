"""Owners can drop the remaining parts after the first part merges."""
import json
from pathlib import Path

from test_close import env  # noqa: F401
from test_fix_drop import _github, _pr
from test_land import _agent
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN, _approve, _human_merge, _setup_two_part_story, land,
)

STORY = "once-any-part-merges-the-owner-cannot-cl"


def test_1_drop_partly_merged_story_keeps_merged_work_and_stops_remaining_parts(
    land, tmp_path, monkeypatch, claude_payload,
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
    second = repo.forge("task", "start", f"{key}/TWO")
    assert second.returncode == 0, second.stdout + second.stderr
    prs = _github(repo, [
        _pr("MERGED") | {"number": 7, "headRefName": branch},
        _pr("OPEN") | {"number": 8, "headRefName": f"task/{key}-TWO"},
    ])
    main = repo.git("ls-remote", "origin", "refs/heads/main")

    dropped = repo.forge("story", "drop", key, "--because", "The first part is enough")
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    assert f"Dropped plan {key}." in dropped.stdout
    assert repo.git("ls-remote", "origin", "refs/heads/main") == main
    assert repo.git("show", "origin/main:one.txt") == "First part shipped"
    assert {pr["number"]: pr["state"] for pr in json.loads(prs.read_text("utf-8"))} == {
        7: "MERGED", 8: "CLOSED",
    }
    for command in [
        ("task", "start", f"{key}/THREE"),
        *((action, f"{key}/TWO") for action in ("work", "close", "land", "merge")),
    ]:
        refused = repo.forge(*command)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert f"{key} is dropped" in refused.stderr, refused.stderr
