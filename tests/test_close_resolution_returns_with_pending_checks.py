"""Recording a choice leaves the check gate to the next runner pass."""
import json

import pytest

from test_close import GREEN, env, run  # noqa: F401
from test_close_waits_for_review_loop_choice import stopped

STORY = "accept-continues-into-close-after-saving"


@pytest.mark.parametrize("choice", ["accept", "more", "split", "switch", "same", "narrow"])
def test_1_resolution_saves_the_choice_while_checks_are_pending(env, choice):
    if choice in ("switch", "same", "narrow"):
        item, where = env.start_fix(stop={"question": "Try again?", "tool": "claude"})
    else:
        item, where = stopped(env, "fix")
    branch = f"fix/{item}"
    # Earlier releases could already have published this code before the stop.
    env.repo.git("push", "-q", "origin", branch, cwd=where)
    env.open_pr("")
    env.checks([run("tests", None, "in_progress"), run("forge-pr-check")])
    published = env.repo.git("rev-parse", f"origin/{branch}", cwd=where)
    reason = "The owner chose how to proceed"

    result = env.close(item, "--resolve", choice, "--reason", reason)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Recorded the human's choice." in result.stdout
    assert "Ready:" not in result.stdout
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    assert head != published
    assert env.repo.git("ls-remote", "origin", f"refs/heads/{branch}", cwd=where).split()[0] == published
    state = json.loads(env.repo.git("show", f"HEAD:.factory/fixes/{item}.json", cwd=where))
    assert state["stop"]["choice"] == choice
    assert state["stop"]["reason"] == reason
    if choice == "switch":
        assert state["tool"] == "codex"
    if choice == "accept":
        assert f"Next: forge land {item}" in result.stdout
        reviewed = len(env.review_calls())
        env.checks(GREEN)
        env.gh.respond("pr", "view", branch, "--json", "url",
                       stdout='{"url": "https://github.com/acme/shop/pull/7"}')
        resumed = env.repo.forge("land", item)
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        assert f"{item} is ready; a human merges" in resumed.stdout
        assert len(env.review_calls()) == reviewed
        assert env.repo.git("merge-base", "--is-ancestor", head, f"origin/{branch}", cwd=where) == ""
