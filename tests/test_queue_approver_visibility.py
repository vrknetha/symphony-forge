"""Unassigned approved story parts show Waiting when automatic start cannot verify the approver.

Test-audit:
1. Protect the work queue contract: when an unstarted approved story part is unassigned and
   approval.runner_is_approver() is false (either an older @example.invalid approval commit
   without a GitHub login or another teammate's approval), `forge next --queue` and the board
   queue view (`forge board --json`) show Waiting with a plain-English reason naming `forge assign`
   and `forge task start` instead of Can start now, while preserving explicit assignments and
   manual `forge task start`.
2. Removing or bypassing the approver check in `workqueue._unstarted` would make both queue views
   claim Can start now for parts the runner refuses to start; over-blocking would break explicit
   assignments or manual starts.
3. New; closest `tests/test_work_queue.py::test_1_views_share_the_work_queue` and
   `tests/test_runner_starts_parts_for_the_approver.py::test_1_only_the_approvers_runner_starts_an_unassigned_waiting_part`;
   neither checks how `forge next --queue` and the board queue view display unassigned parts when
   `runner_is_approver()` is false.
4. No test-only production seam; exercises the real CLI commands with only the `gh` boundary fake.
"""
from __future__ import annotations

import json

import pytest

from test_close import STORY_DOC, approve_story, env  # noqa: F401  # pytest fixture
from test_story import setup

STORY = "fix-approval-visibility"
PLAN = STORY_DOC.replace(
    "| T2 | Show a saved basket | A saved basket shows again after sign-in | 2 | "
    "`show.py` | `tests/test_show.py` | T1 | yes |",
    "| T2 | Show a saved basket | A saved basket shows again after sign-in | 2 | "
    "`show.py` | `tests/test_show.py` | — | no |")
EXPECTED_ACTION = (
    "Automatic start cannot verify the approver. "
    "Assign it to yourself with forge assign, or start it manually with forge task start."
)


@pytest.mark.parametrize("case", ["legacy-email", "other-teammate"])
def test_1_queue_shows_waiting_when_approver_cannot_be_verified(env, monkeypatch, case):
    repo = env.repo
    setup(repo, keys=("SHOP",))
    if case == "legacy-email":
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", "approver@example.invalid")
    else:
        env.gh.respond("api", "user", stdout="alice\n")
    approve_story(repo, PLAN, "SHOP")

    # For the approver's own checkout, unassigned unstarted parts remain Can start now.
    approver_queue = repo.forge("next", "--queue")
    assert approver_queue.returncode == 0, approver_queue.stdout + approver_queue.stderr
    assert "[SHOP/T1] · Can start now · Start building." in approver_queue.stdout, approver_queue.stdout
    assert "[SHOP/T2] · Can start now · Start building." in approver_queue.stdout, approver_queue.stdout

    # Switch to another developer's checkout where runner_is_approver() is false.
    if case == "legacy-email":
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", "bob@example.com")
    env.gh.respond("api", "user", stdout="bob\n")

    queued = repo.forge("next", "--queue")
    assert queued.returncode == 0, queued.stdout + queued.stderr
    for part in ("SHOP/T1", "SHOP/T2"):
        assert f"[{part}] · Waiting · {EXPECTED_ACTION}" in queued.stdout, queued.stdout
        assert f"[{part}] · Can start now" not in queued.stdout, queued.stdout

    board_out = repo.forge("board", "--json")
    assert board_out.returncode == 0, board_out.stdout + board_out.stderr
    rows = {row["key"]: row for row in json.loads(board_out.stdout)["queue"]}
    for part in ("SHOP/T1", "SHOP/T2"):
        assert rows[part]["state"] == "Waiting", rows[part]
        assert rows[part]["action"] == EXPECTED_ACTION, rows[part]

    interactive = repo.forge("next")
    assert interactive.returncode == 0, interactive.stdout + interactive.stderr
    assert "Next: forge task start SHOP/T1" in interactive.stdout, interactive.stdout
    assert "Next: forge task start SHOP/T2" in interactive.stdout, interactive.stdout
    assert "Runner's next action: start" not in interactive.stdout, interactive.stdout

    # Explicit assignment makes the assigned part Can start now while leaving unassigned parts Waiting.
    assigned = repo.forge("assign", "SHOP/T1", "bob")
    assert assigned.returncode == 0, assigned.stdout + assigned.stderr
    after_assign = repo.forge("next", "--queue")
    assert after_assign.returncode == 0, after_assign.stdout + after_assign.stderr
    assert "[SHOP/T1] · Can start now · Start building." in after_assign.stdout, after_assign.stdout
    assert f"[SHOP/T2] · Waiting · {EXPECTED_ACTION}" in after_assign.stdout, after_assign.stdout

    board_after = repo.forge("board", "--json")
    assert board_after.returncode == 0, board_after.stdout + board_after.stderr
    rows_after = {row["key"]: row for row in json.loads(board_after.stdout)["queue"]}
    assert rows_after["SHOP/T1"]["state"] == "Can start now", rows_after["SHOP/T1"]
    assert rows_after["SHOP/T2"]["state"] == "Waiting", rows_after["SHOP/T2"]
    assert rows_after["SHOP/T2"]["action"] == EXPECTED_ACTION, rows_after["SHOP/T2"]

    # Manual start still works for the unassigned part.
    started = repo.forge("task", "start", "SHOP/T2")
    assert started.returncode == 0, started.stdout + started.stderr
