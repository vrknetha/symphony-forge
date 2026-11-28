"""A plan stop parks one story until its owner chooses how to continue.

Test audit: protects the story-plan read-limit stop, its one owner notice, and resume after the
owner's choice while another story continues. A regression could keep rereading a stopped story,
hide its choice from the owner, or hold unrelated plans. Closest:
test_runner_stops_one_item_and_tells_the_owner covers other runner stops but not story cold reads.
New; closest test_runner_stops_one_item_and_tells_the_owner; proves plan-specific stop and resume.
The reader and writer are stubbed at their tool edges; no production seam is needed.
"""
from __future__ import annotations

STORY = "FORGE-PLANQUEUE-1"
# Done-when 3: a story planning stop parks only that story until the owner chooses how to continue.
# The runner sends one notice, does not repeat the read on wake, and resumes at the next round.
# This keeps a stopped plan from blocking a different story.

import json
import os
from pathlib import Path

import pytest

from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _mark_installed_before,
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
    "   Gain 4, Work 1, Harm 2\n"
)


@pytest.mark.platform
def test_3_runner_stops_only_a_plan_at_its_limit_and_resumes_on_the_owners_choice(
    land, tmp_path, monkeypatch, claude_payload
):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\ncold_read_rounds = 2\n')
    _mark_installed_before(tmp_path)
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
    _reader_sequence(bin_dir, first_folder, [READ_NOTE, READ_NOTE2])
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
        limit_notices = [" ".join(args) for args in notices if "The first plan needs an outcome" in " ".join(args)]
        ready_notices = [" ".join(args) for args in notices if "The second plan can be approved" in " ".join(args)]
        assert len(limit_notices) == 1, notices
        assert "The task does not say how a saved basket is confirmed" in limit_notices[0]
        assert all(choice in limit_notices[0].lower() for choice in ("accept", "more", "split"))
        assert len(ready_notices) == 1, notices
        assert "ready" in ready_notices[0].lower()

    # A new runner process parks the stopped story and leaves the ready story alone.
    before = _runner_pids(tmp_path)
    woke_again = land.repo.forge("next")
    assert woke_again.returncode == 0, woke_again.stdout + woke_again.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before), timeout=20)
    parked_runner = _runner_pids(tmp_path)[-1]
    _wait_for(lambda: not _process_running(parked_runner) and _runner_exited(tmp_path))
    assert _reader_count(bin_dir, first_folder) == 2
    assert len(_notices(notice_log)) == len(notices)
    # The owner's recorded choice starts the next read round.
    _reader_sequence(bin_dir, first_folder, [READ_NOTE, READ_NOTE2, "No findings.\n"])
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    choice = land.repo.forge(
        "read", "LIMIT", "--resolve", "more", "--reason", "The owner wants one more read", cwd=first_folder
    )
    assert choice.returncode == 0, choice.stdout + choice.stderr
    monkeypatch.delenv("FORGE_NO_RUNNER")
    before = _runner_pids(tmp_path)
    next_wake = land.repo.forge("next")
    assert next_wake.returncode == 0, next_wake.stdout + next_wake.stderr
    _wait_for(lambda: len(_runner_pids(tmp_path)) > len(before), timeout=20)
    _wait_for(lambda: _reader_count(bin_dir, first_folder) == 3, timeout=60)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    assert _reader_count(bin_dir, first_folder) == 3
    first_notes = (first_folder / "plans/LIMIT.read.md").read_text("utf-8")
    assert "## Round 3" in first_notes and "No findings." in first_notes
    if os.name != "nt":
        resumed_notices = _notices(notice_log)
        resumed_first = [" ".join(args) for args in resumed_notices
                         if "The first plan needs an outcome" in " ".join(args)]
        assert len(resumed_first) == 2, resumed_notices
        assert "ready" in resumed_first[-1].lower()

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
