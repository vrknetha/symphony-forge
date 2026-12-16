"""The next review's brief carries the coordinator's earlier rulings and dismissals, with their
reasons, so a reviewer raises them again only with new evidence."""
from __future__ import annotations

from test_close import CLEAN, blocked, body, env, finding  # noqa: F401 (env is a fixture)

STORY = "reviewers-reverse-the-coordinator-s-earl"
RULING = "Ruling: greet in English only - the Done-when names no other language"
DISMISSED = "app.py:1 the greeting is here"


def test_1_rulings_and_dismissals_reach_the_second_review(env):
    config = (env.repo.path / "forge.toml").read_text("utf-8")
    env.commit(env.repo.path, "forge.toml", "task_review_rounds = 2\n" + config)
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_task()
    env.reviews(blocked(finding("P1", "Greeting is missing")),
                blocked({**finding("P1", "Saving corrupts the basket"),
                         "body": "Gain 4, Work 1, Harm 2\nSaving corrupts the basket."}))
    assert env.close(item).returncode == 1
    assert env.close(item, "--dismiss", "1", "--because", DISMISSED).returncode == 0
    env.commit(where, "app.py", "print('hello again')\n",
               message=f"Say hello again\n\n{RULING}\n")
    reviewed = env.close(item)
    assert reviewed.returncode == 0, reviewed.stdout + reviewed.stderr
    prompt = env.prompt()
    assert RULING in prompt
    assert f"Greeting is missing (app.py): dismissed because {DISMISSED}" in prompt
    assert "only with new evidence" in prompt
    shown = body(env.gh_calls("pr", "edit")[-1])
    assert ("Saving corrupts the basket (app.py:1): Named follow-up at the round limit; "
            "Gain 4, Work 1, Harm 2") in shown
    assert len(env.review_calls()) == 2
