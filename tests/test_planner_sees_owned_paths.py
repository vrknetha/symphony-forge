"""The first plan turn sees paths owned by another story before it writes tasks.

Test audit: the runner approval test checks the plan lifecycle. This test catches
a writer prompt that omits real task ownership or lists a part that never started.
The provider stub captures the prompt. No test-only production seam is needed.
"""
import json

import pytest

from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_process_tracker,
    _runner_exited,
    _wait_for,
    runner_cleanup,  # noqa: F401
)
from test_runner_plans_a_story_to_approval import _plan_stub, _reader_sequence
from test_story import approved_constitution, worktree
from test_task import story

STORY = "FIX-FORGE-CHECKS-FOR-FILE-OVERLAPS-WITHIN-A"


@pytest.mark.platform
def test_1_writer_sees_paths_owned_by_started_parts(land, tmp_path, monkeypatch):
    repo = land.repo
    approved_constitution(repo)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\n')
    bin_dir = _plan_stub(land)
    turns = bin_dir / "plan-turns.jsonl"
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")

    story(repo)
    started = repo.forge("task", "start", "BOARD/API")
    assert started.returncode == 0, started.stdout + started.stderr
    made = repo.forge("story", "new", "PLAN", "Change small basket screen spacing")
    assert made.returncode == 0, made.stdout + made.stderr
    _reader_sequence(bin_dir, worktree(repo, "story/PLAN"), ["No findings."])

    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    woke = repo.forge("next")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(turns.is_file, timeout=45)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)

    first = json.loads(turns.read_text("utf-8").splitlines()[0])
    assert first["step"] == "Write the plan for PLAN."
    assert "BOARD/API: src/api/**" in first["prompt"]
    assert "web/words.py" not in first["prompt"]
