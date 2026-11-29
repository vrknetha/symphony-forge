"""A plan reaching its read limit proceeds while other stories keep moving.

Test audit: protects the story-plan read-limit handoff and makes sure it does not hold another
story. A regression could leave an eligible plan waiting for an owner choice or repeat its read.
Closest: test_runner_stops_one_item_and_tells_the_owner covers other runner stops but not story
cold reads. Extend this test to prove the plan-specific read-limit behavior. The reader and writer
are stubbed at their tool edges; no production seam is needed.
"""
from __future__ import annotations

STORY = "FORGE-PLANQUEUE-1"
# Done-when 3: the runner sends one notice when a plan is ready and leaves it alone on wake.
# A writer's question parks only its own story until the owner answers.

import json
import os
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _install_process_tracker,
    _runner_exited,
    _wait_for,
    runner_cleanup,
)
from test_runner_plans_a_story_to_approval import (
    READ_NOTE,
    _process_running,
    _plan_stub,
    _reader_count,
    _runner_pids,
    _reader_sequence,
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices
from test_story import approved_constitution

READ_NOTE2 = (
    "2. Blocking: The task does not say how a saved basket is confirmed.\n"
    "   Case: after saving - The person cannot tell whether the basket was stored.\n"
    "   Gain 4, Work 1, Harm 5\n"
)


@pytest.mark.platform
def test_3_runner_sends_a_plan_to_approval_at_its_read_limit(
    land, tmp_path, monkeypatch, claude_payload
):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\ncold_read_rounds = 2\n')
    notice_log = _install_notifier(land)
    bin_dir = _plan_stub(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")

    first = land.repo.forge("story", "new", "LIMIT", "The first plan needs an outcome")
    second = land.repo.forge("story", "new", "READY", "The second plan can be approved")
    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr
    first_folder = tmp_path / "repo-story-LIMIT"
    second_folder = tmp_path / "repo-story-READY"
    high_harm_note = READ_NOTE.replace("Gain 4, Work 1, Harm 2", "Gain 4, Work 1, Harm 5")
    _reader_sequence(bin_dir, first_folder, [high_harm_note, READ_NOTE2])
    _reader_sequence(bin_dir, second_folder, ["No findings.\n"])

    before = _runner_pids(tmp_path)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    woke = land.repo.forge("next")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before), timeout=20)
    _wait_for(lambda: _reader_count(bin_dir, first_folder) == 2 and
              _reader_count(bin_dir, second_folder) == 1, timeout=90)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=90)

    for folder in (first_folder, second_folder):
        assert (folder / "plans" / f"{folder.name.removeprefix('repo-story-')}.read.md").is_file()
    assert _reader_count(bin_dir, first_folder) == 2
    assert _reader_count(bin_dir, second_folder) == 1

    notices = _notices(notice_log)
    if os.name == "nt":
        assert notices == []
    else:
        first_notices = [" ".join(args) for args in notices if "The first plan needs an outcome" in " ".join(args)]
        ready_notices = [" ".join(args) for args in notices if "The second plan can be approved" in " ".join(args)]
        assert len(first_notices) == 1, notices
        assert "ready" in first_notices[0].lower()
        assert len(ready_notices) == 1, notices
        assert "ready" in ready_notices[0].lower()

    # A new runner process leaves both completed reads alone while approval waits.
    before = _runner_pids(tmp_path)
    woke_again = land.repo.forge("next")
    assert woke_again.returncode == 0, woke_again.stdout + woke_again.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before), timeout=20)
    idle_runner = _runner_pids(tmp_path)[-1]
    _wait_for(lambda: not _process_running(idle_runner) and _runner_exited(tmp_path))
    assert _reader_count(bin_dir, first_folder) == 2
    assert len(_notices(notice_log)) == len(notices)
    first_notes = (first_folder / "plans/LIMIT.read.md").read_text("utf-8")
    assert "## Round 2" in first_notes
    assert "Disposition: keep - must prove all: add a test that proves it" in first_notes

    # A writer question parks only its own story. A committed human answer lets it reach a read.
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    asked = land.repo.forge("story", "new", "ASK", "The writer needs one owner answer")
    assert asked.returncode == 0, asked.stdout + asked.stderr
    asked_folder = tmp_path / "repo-story-ASK"
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "Question: Which measure should the plan use?\n")
    before_turns = len((bin_dir / "plan-turns.jsonl").read_text("utf-8").splitlines())
    before = _runner_pids(tmp_path)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    asked_wake = land.repo.forge("next")
    assert asked_wake.returncode == 0, asked_wake.stdout + asked_wake.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before), timeout=20)
    _wait_for(lambda: len((bin_dir / "plan-turns.jsonl").read_text("utf-8").splitlines())
              > before_turns, timeout=60)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    asked_plan_path = asked_folder / "plans/ASK.md"
    asked_plan = asked_plan_path.read_text("utf-8")
    assert "### Question for the owner" in asked_plan
    assert _reader_count(bin_dir, asked_folder) == 0
    if os.name != "nt":
        asked_notices = [" ".join(args) for args in _notices(notice_log)
                         if "The writer needs one owner answer" in " ".join(args)]
        assert len(asked_notices) == 1, _notices(notice_log)
        assert "Which measure should the plan use?" in asked_notices[0]

    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    asked_plan_path.write_text(
        asked_plan.replace("### Question for the owner", "### Owner's answer")
        + "\nThe owner chose a measure the reader can check.\n",
        encoding="utf-8",
    )
    land.repo.git("add", "plans/ASK.md", cwd=asked_folder)
    land.repo.git("commit", "-q", "-m", "Record the owner's answer", cwd=asked_folder)
    monkeypatch.delenv("STUB_CLAUDE_RESULT")
    before = _runner_pids(tmp_path)
    monkeypatch.delenv("FORGE_NO_RUNNER")
    answered_wake = land.repo.forge("next")
    assert answered_wake.returncode == 0, answered_wake.stdout + answered_wake.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before), timeout=20)
    _wait_for(lambda: _reader_count(bin_dir, asked_folder) == 1, timeout=60)
    _wait_for(lambda: (asked_folder / "plans/ASK.read.md").is_file(), timeout=60)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    assert _reader_count(bin_dir, asked_folder) == 1
    assert (asked_folder / "plans/ASK.read.md").is_file()
    plan_turns = [entry for entry in map(json.loads, (bin_dir / "plan-turns.jsonl").read_text("utf-8").splitlines())
                  if entry["cwd"] == str(asked_folder)]
    assert [turn["step"] for turn in plan_turns] == [
        "Write the plan for ASK.", "Write the plan for ASK.",
    ], plan_turns
    assert "### Owner's answer" in plan_turns[1]["plan_before"]
    finished_plan = asked_plan_path.read_text("utf-8")
    assert "<!--" not in finished_plan and "<Evidence," not in finished_plan
    subjects = land.repo.git("log", "--reverse", "--format=%s", cwd=asked_folder).splitlines()
    answer_commit = subjects.index("Record the owner's answer")
    rewrite_commit = next(
        index for index, subject in enumerate(subjects)
        if index > answer_commit and subject == "Write the plan for ASK"
    )
    read_commit = next(
        index for index, subject in enumerate(subjects)
        if index > rewrite_commit and "cold read of plans/ASK.md" in subject
    )
    assert answer_commit < rewrite_commit < read_commit, subjects
