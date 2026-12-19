"""Needs you clears an answered review question on a machine with a stale PR snapshot.

Forge commands and git create and answer the round-limit stop; only GitHub and the reviewer are
stubs. The assertion reads the real board command's JSON output.
"""
from test_board_counts import board, rows
from test_board_needs_you import published, share
from test_close import STORY_DOC, env  # noqa: F401
from test_hotspot_stop import rounds

STORY = "FIX-FORGE-CAN-SAY-AN-ITEM-IS-READY-DESPITE-A"


def test_3_needs_you_clears_recorded_review_choice_with_stale_pull_request(env, tmp_path):
    # This scenario keeps a blocked pull request snapshot to test stale cross-machine reads.
    env.use_local_tests()
    item, where = env.start_approved_task(STORY_DOC)
    stopped = rounds(env, item, where, ["src/a.py", "src/a.py"])
    assert "One more round, split or accept?" in stopped.stderr

    branch = "task/SHOP-T1"
    prs = {}
    share(env, prs, item, 1, branch)
    stale_pr = dict(prs[item])
    stale_head = stale_pr["headRefOid"]

    chosen = env.close(item, "--resolve", "more", "--reason", "The owner chose another round")
    assert chosen.returncode == 0, chosen.stdout + chosen.stderr

    machine_b = tmp_path / "needs-after-answer-machine"
    remote = env.repo.git("remote", "get-url", "origin")
    env.repo.git("clone", "-q", remote, str(machine_b))
    env.repo.path = machine_b
    remote_head = env.repo.git("rev-parse", f"refs/remotes/origin/{branch}")
    assert remote_head != stale_head

    # Keep both the old pull-request head and its old body, as a delayed GitHub snapshot can.
    prs[item] = stale_pr
    published(env, prs)
    data = board(env.repo)
    row = rows(data)[item]

    assert not any(entry["id"] == item for entry in data["team"]["needs_you"])
    assert row["needs_person"] is False
    assert "round limit" not in (row["waits_on"] or "").lower()
