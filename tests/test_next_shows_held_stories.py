"""Show held stories and their release step in forge next."""

import pytest

from test_close import env  # noqa: F401
from test_fix_drop import _start
from test_runner_moves_approved_work_to_merge import _setup_two_part_story, land  # noqa: F401
from test_story_hold import _start_one

STORY = "FORGE-STORYHOLD-1"


@pytest.mark.platform
def test_2_next_shows_held_story_without_its_parts(land, tmp_path, monkeypatch, claude_payload):
    repo = land.repo
    _, part = _start_one(land, tmp_path, monkeypatch, claude_payload)
    land.commit(part, "one.txt", "Story work\n", "Change the first file")
    fix = _start(repo, "other-work")
    land.commit(fix, "one.txt", "Fix work\n", "Change the same file")

    before = repo.forge("next")
    assert before.returncode == 0, before.stdout + before.stderr
    assert any(f"{STORY}/ONE" in line and "change the same files" in line
               for line in before.stdout.splitlines()), before.stdout

    held = repo.forge("story", "drop", STORY, "--later")
    assert held.returncode == 0, held.stdout + held.stderr
    upcoming = repo.forge("next")
    assert upcoming.returncode == 0, upcoming.stdout + upcoming.stderr
    block = f"Two-part story is held for later.\nNext: forge story drop {STORY} --undo"
    assert upcoming.stdout.count(block) == 1, upcoming.stdout
    assert f"{STORY}/" not in upcoming.stdout, upcoming.stdout

    _setup_two_part_story(land, key="OTHER")
    dropped = repo.forge("story", "drop", "OTHER", "--because", "Drop the plan")
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    upcoming = repo.forge("next")
    assert upcoming.returncode == 0, upcoming.stdout + upcoming.stderr
    assert upcoming.stdout.count("Two-part story is held for later.") == 1, upcoming.stdout
    assert "Next: forge story drop OTHER --undo" not in upcoming.stdout, upcoming.stdout
