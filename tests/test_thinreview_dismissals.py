"""A reworded finding stays dismissed only while its original evidence still applies."""

import pytest

from test_close import blocked, body, env, finding  # noqa: F401
from test_close_keeps_reviews_for_unchanged_branch_diffs import client


STORY = "FORGE-THINREVIEW-1"
APP = "def checkout():\n    coupon = 3\n    return coupon\n"


@pytest.mark.parametrize(
    "priority,edit,line,repeat_priority,carried",
    [
        ("P1", APP + "\nlimit = 10\n", 2, "P1", True),
        ("P1", "limit = 10\n\n" + APP, 4, "P1", True),
        ("P1", APP.replace("coupon = 3", "coupon = 0"), 2, "P1", False),
        ("P1", APP + "\nlimit = 10\n", 3, "P1", False),
        ("P1", APP + "    coupon = 3\n", 4, "P1", False),
        ("P1", APP.replace("def checkout", "def refund"), 2, "P1", False),
        ("P0", "limit = 10\n\n" + APP, 4, "P0", False),
        ("P0", APP + "\nlimit = 10\n", 2, "P0", True),
        ("P1", APP + "\nlimit = 10\n", 2, "P0", False),
    ],
    ids=["unchanged", "moved", "edited", "new-evidence", "same-text-other-line", "other-area",
         "p0-moved", "p0-same", "higher-priority"],
)
def test_2_reworded_dismissals_follow_unchanged_evidence(env, priority, edit, line, repeat_priority, carried):
    client(env, False)
    item, where = env.start_task(changes={"app.py": APP})
    env.reviews(blocked(finding(priority, "Checkout drops the coupon", line=2)))
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    reason = "app.py:2 Checkout already sets the coupon"
    dismissed = env.close(item, "--dismiss", "1", "--because", reason)
    assert dismissed.returncode == 0, dismissed.stdout + dismissed.stderr

    env.commit(where, "app.py", edit)
    title = "Coupon is missing from checkout"
    env.reviews(blocked(finding(repeat_priority, title, line=line)))
    result = env.close(item)
    assert result.returncode == (0 if carried else 1), result.stdout + result.stderr
    shown = body(env.gh_calls("pr", "edit")[-1])
    outcome = f"dismissed because {reason}" if carried else "blocks the merge"
    assert f"{title} (app.py:{line}): {outcome}" in shown

    if line == 4 and carried:
        env.commit(where, "app.py", edit.replace("coupon = 3", "coupon = 0"))
        reopened = env.close(item)
        assert reopened.returncode == 1, reopened.stdout + reopened.stderr
        assert f"{title} (app.py:{line}): blocks the merge" in body(env.gh_calls("pr", "edit")[-1])
