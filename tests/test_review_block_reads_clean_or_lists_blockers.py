"""The pull request's review block: a clean review says so in one line and folds its dismissed and
advisory findings away; a blocked one lists its open blocking findings plainly first."""
from test_close import blocked, body, env, finding  # noqa: F401 - command-level fixture

import pytest

STORY = "the-pull-request-body-lists-dismissed-an"
BEGIN = "<!-- forge:begin -->\n"


def test_1_clean_review_opens_with_one_line_and_folds_the_rest(env):
    env.use_local_tests()
    item, _ = env.start_task()
    env.reviews(blocked(finding("P1", "Greeting is missing"), finding("P2", "Simpler: drop the cache"),
                        finding("P3", "Simpler (existing): one helper")))
    assert env.close(item).returncode == 1
    env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)
    closed = env.close(item, "--dismiss", "1", "--because", "app.py:1 the greeting is here")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    review = body(env.gh_calls("pr", "edit")[-1]).split(BEGIN, 1)[1]
    head, folded = review.split("<details>", 1)
    assert "## Verification\n\nReview: clean, 1 dismissed, 2 advice.\n\nLocal tests: passed." in head
    assert folded.startswith("\n<summary>Forge run details</summary>\n")
    folded = folded.split("</details>", 1)[0]
    # Each finding names its --dismiss number in text, never as an ordered list GitHub renumbers.
    assert folded.split("## Dismissed and advisory findings\n\n", 1)[1] == (
        "- Finding 1 (P1): Greeting is missing (app.py:1): dismissed because app.py:1 the greeting is here; "
        "Gain 4, Work 2, Harm 1\n"
        "\nLived with:\n"
        "- Finding 2 (P2): Simpler: drop the cache (app.py:1): Gain 2, Work 1, Harm 1\n"
        "- Finding 3 (P3): Simpler (existing): one helper (app.py:1): Gain 2, Work 1, Harm 1\n\n")


@pytest.mark.platform
def test_2_blocked_review_lists_open_blocking_findings_first(env):
    env.use_local_tests()
    item, _ = env.start_task()
    env.reviews(blocked(finding("P2", "Simpler: drop the cache"), finding("P1", "Greeting is missing")))
    assert env.close(item).returncode == 1
    review = body(env.gh_calls("pr", "create")[-1]).split(BEGIN, 1)[1]
    assert review.partition("## Verification\n\n")[2].startswith("The review found serious problems.\n\n"
                             "- Finding 2 (P1): Greeting is missing (app.py:1): blocks the merge; "
                             "Gain 4, Work 2, Harm 1\n")
    assert ("Lived with:\n- Finding 1 (P2): Simpler: drop the cache (app.py:1): "
            "Gain 2, Work 1, Harm 1") in review.split("<details>", 1)[1]
    assert "Review: clean" not in review
