"""A dismissed finding stays dismissed while the code its reason cites is unchanged.

Runs the real close command on a repo made by forge init and on the earlier-release adopted
fixture moved to this release. Only Autoreview, GitHub and CI are stubbed.

Test audit: the same command boundary owns dismissal with unchanged evidence
and reopening after a cited edit, including a finding that becomes P0.
The ordinary cases miss escalation. Use the same lifecycle without a production seam.
"""
import pytest

from test_close import blocked, body, env, finding  # noqa: F401 (env is a fixture)
from test_close_keeps_reviews_for_unchanged_branch_diffs import client
from test_score_bar import CASES

STORY = "FIX-DISMISSALS-CARRY-FORWARD"
APP = "".join(f"line{n} = {n}\n" for n in range(1, 21))


@pytest.mark.parametrize("case,priority", [(case, "P1") for case in CASES] + [("init", "P0")],
                         ids=[*CASES, "init-P0"])
def test_1_dismissal_holds_until_its_cited_lines_change(env, case, priority):
    client(env, case != "init")
    item, where = env.start_task(changes={"app.py": APP})
    # Changed cited lines reactivate the finding, including P0.
    coupon = finding("P1", "Saving skips the coupon", line=3)
    coupon["body"] = "Gain 4, Work 1, Harm 2\nSaving skips the coupon."
    env.reviews(blocked(coupon))
    assert env.close(item).returncode == 1
    reason = "app.py:3 the coupon is applied at checkout"
    dismissed = env.close(item, "--dismiss", "1", "--because", reason)
    assert dismissed.returncode == 0, dismissed.stdout + dismissed.stderr

    # A new commit that moves the cited line and edits its neighbours: still dismissed.
    env.commit(where, "app.py", "first = 0\n" + APP.replace("line2 = 2", "line2 = 0").replace("line4 = 4", "line4 = 0"))
    env.reviews(blocked(coupon))
    ready = env.close(item)
    assert ready.returncode == 0, ready.stdout + ready.stderr
    assert "Ready:" in ready.stdout
    assert f"Saving skips the coupon (app.py:3): dismissed because {reason}" in body(
        env.gh_calls("pr", "edit")[-1])

    # A commit that changes the cited line, with its old text still elsewhere: it blocks again.
    changed = APP.replace("line3 = 3", "line3 = 0") + "line3 = 3\n"
    env.commit(where, "app.py", changed)
    if priority == "P0":
        coupon = finding("P0", coupon["title"], line=3)
    env.reviews(blocked(coupon))
    again = env.close(item)
    if priority == "P0":
        assert again.returncode == 1, again.stdout + again.stderr
        assert "Saving skips the coupon" in again.stderr
        return
    assert again.returncode == 0, again.stdout + again.stderr
    assert "Saving skips the coupon" in again.stdout
    assert f"dismissed because {reason}" not in body(env.gh_calls("pr", "edit")[-1])

    # Dismissed again with the same reason: it holds on later commits that leave the new line alone.
    redismissed = env.close(item, "--dismiss", "1", "--because", reason)
    assert redismissed.returncode == 0, redismissed.stdout + redismissed.stderr
    env.commit(where, "app.py", changed + "line21 = 21\n")
    env.reviews(blocked(coupon))
    held = env.close(item)
    assert held.returncode == 0, held.stdout + held.stderr
    assert "Ready:" in held.stdout
