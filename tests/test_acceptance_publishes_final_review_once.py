"""Accepting review findings publishes the final records in one branch update."""
import stat
from pathlib import Path

import pytest

from test_close import blocked, body, env, finding  # noqa: F401
from test_two_round_limit import client

STORY = "review-findings-split-from-close-pushes"


@pytest.mark.platform
@pytest.mark.parametrize("previous", [False], ids=["new"])
def test_1_acceptance_publishes_once_after_final_review_records(env, previous):
    client(env, previous)
    config = (env.repo.path / "forge.toml").read_text("utf-8")
    env.commit(env.repo.path, "forge.toml", "task_review_rounds = 1\n" + config)
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix()
    defect = finding("P0", "Greeting needs more detail")
    defect["body"] = "Gain 5, Work 1, Harm 4\nCase: normal use - Readers miss the detail."
    env.reviews(blocked(defect), blocked(defect))
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert "Next: forge work" in first.stderr
    env.commit(where, "app.py", "print('hello again')\n", "Repair the greeting")
    stopped = env.close(item)
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert "reached the round limit" in stopped.stderr
    env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)

    # Observe branch updates from recording acceptance through the next close.
    updates = env.tmp / "accepted-heads"
    hook = Path(env.repo.git("remote", "get-url", "origin")) / "hooks" / "post-receive"
    hook.write_text(f'#!/bin/sh\ncat >> "{updates.as_posix()}"\n', encoding="utf-8")
    hook.chmod(hook.stat().st_mode | stat.S_IEXEC)
    reason = "Keep this greeting for now"

    accepted = env.close(item, "--resolve", "accept", "--reason", reason)

    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    accepted = env.close(item)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
    heads = [line.split()[1] for line in updates.read_text("utf-8").splitlines()
             if line.split()[2] == f"refs/heads/fix/{item}"]
    assert len(heads) == 1, heads
    assert heads == [env.repo.git("rev-parse", "HEAD", cwd=where)]
    published = body(env.gh_calls("pr", "edit")[-1])
    assert "Review: clean, 1 dismissed" in published
    assert f"Human accepted the remaining finding: {reason}" in published
    for field in (".check_runs[]", ".statuses[]"):
        calls = env.gh_calls("api", "--paginate", "--jq", field)
        # Close also looks once at the code it pushed earlier, before it pushes its records on top.
        own = env.repo.git("rev-list", "-n", "4", heads[0], cwd=where).split()
        assert any(f"/commits/{heads[0]}/" in call[-1] for call in calls)
        assert all(any(f"/commits/{sha}/" in call[-1] for sha in own) for call in calls)
