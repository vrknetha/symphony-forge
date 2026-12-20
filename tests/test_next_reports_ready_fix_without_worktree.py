"""`forge next` discovers and reports a ready fix on a second clone with no local fix worktree."""
from datetime import datetime, timedelta, timezone

import pytest

from test_board_counts import board, client, clock, configure, github, ready_pr, rows
from test_close import env  # noqa: F401 -- pytest fixture imported for test_1_next_reports_ready_fix_without_local_worktree
from test_story import worktree

pytestmark = pytest.mark.platform

STORY = "review-finding-left-open-by-forge-board-2"


def test_1_next_reports_ready_fix_without_local_worktree(env, monkeypatch):
    client(env, False)
    configure(env, "agent")
    now = datetime.now(timezone.utc)
    clock(monkeypatch, now)

    started = env.repo.forge("fix", "start", "Shelve a basket", "--done", "A basket can wait", "--slug", "shelf")
    assert started.returncode == 0, started.stdout + started.stderr
    folder = worktree(env.repo, "fix/shelf")
    env.commit(folder, "shelf.py", "print('shelf')\n")
    closed = env.close("shelf")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    shelf_pr = ready_pr(env, "shelf", "fix/shelf", number=10)
    github(env, [shelf_pr])
    clock(monkeypatch, now := now + timedelta(minutes=2))

    # Machine B clones origin: fetched remote branch origin/fix/shelf, no local fix worktree.
    remote = env.repo.git("remote", "get-url", "origin")
    machine_b = env.tmp / "machine-b"
    env.repo.git("clone", "-q", remote, str(machine_b))
    machine_a = env.repo.path
    env.repo.path = machine_b

    assert "fix/shelf" not in env.repo.git("worktree", "list", "--porcelain")
    assert env.repo.git("rev-parse", "--verify", "refs/remotes/origin/fix/shelf")

    agent_board = board(env.repo)
    agent_row = rows(agent_board)["shelf"]
    agent_next = env.repo.forge("next")
    assert agent_next.returncode == 0, agent_next.stdout + agent_next.stderr
    agent_queue = env.repo.forge("next", "--queue")
    assert agent_queue.returncode == 0, agent_queue.stdout + agent_queue.stderr
    assert agent_row["state"] == "ready to merge"
    assert agent_row["next"]["command"] == "forge merge shelf"
    assert "The fix shelf is ready to merge." in agent_next.stdout, agent_next.stdout
    assert "Next: forge merge shelf" in agent_next.stdout, agent_next.stdout
    assert "1 Shelve a basket [shelf] · Can start now · Merge the changes." in agent_next.stdout, agent_next.stdout
    assert "1 Shelve a basket [shelf] · Can start now · Merge the changes." in agent_queue.stdout, agent_queue.stdout
    assert "Wait for the checks to finish." not in agent_next.stdout, agent_next.stdout
    assert "Wait for the checks to finish." not in agent_queue.stdout, agent_queue.stdout
    assert agent_board["queue"][0]["state"] == "Can start now", agent_board["queue"]
    assert agent_board["queue"][0]["action"] == "Merge the changes.", agent_board["queue"]

    # Human merge mode: both board and next report the ready fix with its pull request link.
    env.repo.path = machine_a
    configure(env, "human")
    clock(monkeypatch, now := now + timedelta(minutes=2))
    env.repo.path = machine_b
    env.repo.git("fetch", "-q", "origin")
    env.repo.git("merge", "-q", "--ff-only", "origin/main")
    human_board = board(env.repo)
    human_row = rows(human_board)["shelf"]
    human_next = env.repo.forge("next")
    assert human_next.returncode == 0, human_next.stdout + human_next.stderr
    human_queue = env.repo.forge("next", "--queue")
    assert human_queue.returncode == 0, human_queue.stdout + human_queue.stderr
    assert human_row["state"] == "ready to merge"
    assert f"The fix shelf is ready to merge: {shelf_pr['url']}" in human_next.stdout, human_next.stdout
    assert f"Next: merge {shelf_pr['url']}, then forge next" in human_next.stdout, human_next.stdout
    assert "1 Shelve a basket [shelf] · Needs you · Merge the pull request." in human_next.stdout, human_next.stdout
    assert "1 Shelve a basket [shelf] · Needs you · Merge the pull request." in human_queue.stdout, human_queue.stdout
    assert "Wait for the checks to finish." not in human_next.stdout, human_next.stdout
    assert "Wait for the checks to finish." not in human_queue.stdout, human_queue.stdout
    assert human_board["queue"][0]["state"] == "Needs you", human_board["queue"]
    assert human_board["queue"][0]["action"] == "Merge the pull request.", human_board["queue"]

    # An open PR payload without url still carries the shared clean record; next must match board.
    pr_no_url = {k: v for k, v in shelf_pr.items() if k != "url"}
    github(env, [pr_no_url])
    clock(monkeypatch, now := now + timedelta(minutes=2))
    no_url_board = board(env.repo)
    no_url_row = rows(no_url_board)["shelf"]
    no_url_next = env.repo.forge("next")
    assert no_url_next.returncode == 0, no_url_next.stdout + no_url_next.stderr
    no_url_queue = env.repo.forge("next", "--queue")
    assert no_url_queue.returncode == 0, no_url_queue.stdout + no_url_queue.stderr
    assert no_url_row["state"] == "ready to merge"
    assert "The fix shelf is ready to merge." in no_url_next.stdout, no_url_next.stdout
    assert "Next: merge its pull request, then forge next" in no_url_next.stdout, no_url_next.stdout
    assert "has no checkout on this machine" not in no_url_next.stdout, no_url_next.stdout
    assert "1 Shelve a basket [shelf] · Needs you · Merge the pull request." in no_url_next.stdout, no_url_next.stdout
    assert "1 Shelve a basket [shelf] · Needs you · Merge the pull request." in no_url_queue.stdout, no_url_queue.stdout
    assert no_url_board["queue"][0]["state"] == "Needs you", no_url_board["queue"]
    assert no_url_board["queue"][0]["action"] == "Merge the pull request.", no_url_board["queue"]

    # Green PR checks also stay ready in forge next preview, forge next --queue and board --json.
    pr_green = {
        **shelf_pr,
        "commits": {"nodes": [{"commit": {
            "oid": shelf_pr["headRefOid"],
            "statusCheckRollup": {"contexts": {"nodes": [
                {"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"__typename": "StatusContext", "context": "forge-pr-check", "state": "SUCCESS"},
            ]}},
        }}]},
    }
    github(env, [pr_green])
    clock(monkeypatch, now := now + timedelta(minutes=2))
    green_board = board(env.repo)
    green_next = env.repo.forge("next")
    assert green_next.returncode == 0, green_next.stdout + green_next.stderr
    green_queue = env.repo.forge("next", "--queue")
    assert green_queue.returncode == 0, green_queue.stdout + green_queue.stderr
    assert rows(green_board)["shelf"]["state"] == "ready to merge"
    assert "1 Shelve a basket [shelf] · Needs you · Merge the pull request." in green_next.stdout, green_next.stdout
    assert "1 Shelve a basket [shelf] · Needs you · Merge the pull request." in green_queue.stdout, green_queue.stdout
    assert green_board["queue"][0]["state"] == "Needs you", green_board["queue"]
    assert green_board["queue"][0]["action"] == "Merge the pull request.", green_board["queue"]
