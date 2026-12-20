"""A reworded finding stays dismissed only while its original evidence still applies."""

import pytest

from test_close import blocked, body, env, finding  # noqa: F401
from test_close_keeps_reviews_for_unchanged_branch_diffs import client


STORY = "FORGE-THINREVIEW-1"
APP = "def checkout():\n    coupon = 3\n    return coupon\n"
AUTH = "require_auth = True\n"

# Fresh P0 dismissals are refused; their command-level guard is covered by
# test_owner_decides_at_the_round_limit.py. This table covers P1 evidence carry-forward.


@pytest.mark.parametrize(
    "priority,edit,line,repeat_priority,carried,proof,repair",
    [
        ("P1", APP + "\nlimit = 10\n", 2, "P1", True, "app.py:2", False),
        ("P1", "limit = 10\n\n" + APP, 4, "P1", True, "app.py:2", False),
        ("P1", APP.replace("coupon = 3", "coupon = 0"), 2, "P1", False, "app.py:2", False),
        ("P1", APP + "\nlimit = 10\n", 3, "P1", False, "app.py:2", False),
        ("P1", APP + "    coupon = 3\n", 4, "P1", False, "app.py:2", False),
        ("P1", APP.replace("def checkout", "def refund"), 2, "P1", False, "app.py:2", False),
        ("P1", APP + "\nlimit = 10\n", 2, "P0", False, "app.py:2", False),
        ("P1", APP + "\nlimit = 10\n", 2, "P1", True, "app.py:2", True),
        ("P1", APP + "\nlimit = 10\n", 2, "P1", True, "app.py:3", False),
        ("P1", "limit = 10\n\n" + APP, 4, "P1", True, "auth.py:1", False),
    ],
    ids=["unchanged", "moved", "edited", "new-evidence", "same-text-other-line", "other-area",
         "higher-priority", "repair", "other-proof-line", "other-proof-file"],
)
def test_2_reworded_dismissals_follow_unchanged_evidence(
    env, priority, edit, line, repeat_priority, carried, proof, repair,
):
    client(env, False)
    if repeat_priority == "P0":
        env.use_local_tests()
    changes = {"app.py": APP}
    if proof.startswith("auth.py"):
        changes["auth.py"] = AUTH
    item, where = env.start_task(changes=changes)
    findings = [finding(priority, "Checkout drops the coupon", line=2)]
    if repair:
        findings.append(finding("P1", "Checkout needs a purchase limit", line=3))
    env.reviews(blocked(*findings))
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    reason = f"{proof} Checkout already applies the required check"
    dismissed = env.close(item, "--dismiss", "1", "--because", reason)
    assert dismissed.returncode == int(repair), dismissed.stdout + dismissed.stderr
    if repair:
        assert "Checkout needs a purchase limit" in dismissed.stderr

    env.commit(where, "app.py", edit)
    title = "Coupon is missing from checkout"
    env.reviews(blocked(finding(repeat_priority, title, line=line)))
    result = env.close(item)
    blocks = not carried and repeat_priority == "P0"
    assert result.returncode == int(blocks), result.stdout + result.stderr
    shown = body(env.gh_calls("pr", "edit")[-1])
    if carried:
        assert f"{title} (app.py:{line}): dismissed because {reason}" in shown
    elif blocks:
        assert f"{title} (app.py:{line}): blocks the merge" in shown
    else:
        assert (f"{title} (app.py:{line}): Named follow-up at the round limit; "
                "Gain 4, Work 2, Harm 1") in shown

    if carried and (line == 4 or repair or proof == "app.py:3"):
        if proof.startswith("auth.py"):
            env.commit(where, "auth.py", AUTH.replace("True", "False"))
        else:
            env.commit(where, "app.py", edit.replace("coupon = 3", "coupon = 0"))
        reopened = env.close(item)
        assert reopened.returncode == 0, reopened.stdout + reopened.stderr
        shown = body(env.gh_calls("pr", "edit")[-1])
        assert f"{title} (app.py:{line}): blocks the merge" not in shown
        assert (f"{title} (app.py:{line}): Named follow-up at the round limit; "
                "Gain 4, Work 2, Harm 1") in shown
        if repair:
            assert title not in result.stdout, result.stdout
