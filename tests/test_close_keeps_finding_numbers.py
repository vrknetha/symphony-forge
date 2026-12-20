"""Close keeps finding numbers and confirms the dismissals it saves."""

from test_close import blocked, body, env, finding  # noqa: F401
from test_close_keeps_reviews_for_unchanged_branch_diffs import client

STORY = "close-keeps-finding-numbers"


def test_1_close_keeps_finding_numbers_and_confirms_dismissals(env):
    client(env, False)
    base = "old\n" + "pass\n" * 20 + "tail\n"
    env.commit(env.repo.path, "app.py", base)
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_task(changes={"app.py": base.replace("old", "new").replace("tail", "branch")})
    safe = finding("P1", "Already safe", line=22)
    dropped = finding("P1", "Fixed in the next round", line=21)
    remains = finding("P1", "Still missing", line=20)
    env.reviews(blocked(safe, dropped, remains))
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert "3. P1, blocks the merge. Still missing" in first.stdout

    env.commit(env.repo.path, "app.py", base.replace("old", "new"))
    env.repo.git("push", "-q", "origin", "main")
    env.repo.git("fetch", "-q", "origin", cwd=where)
    env.repo.git("merge", "-q", "--no-edit", "origin/main", cwd=where)
    env.reviews(blocked(remains, finding("P2", "Optional cleanup"), safe))
    result = env.close(item, "--dismiss", "1", "--because", "app.py:22 The branch already handles this")
    assert result.returncode == 0, result.stdout + result.stderr
    shown = env.repo.forge("close", item, "--show", cwd=where)
    summary = body(env.gh_calls("pr", "edit")[-1])
    assert (
        "Dismissal recorded for finding 1. Already safe" in result.stdout,
        "3. P1 Still missing" in shown.stdout,
        "Finding 4 (P2): Optional cleanup" in summary,
    ) == (True, True, True), result.stdout + shown.stdout + summary.split("## How it went")[0]

    stale = env.close(item, "--dismiss", "2", "--because", "app.py:21 The branch handles this")
    assert "Each --dismiss needs an open finding number" in stale.stderr
    again = env.close(item, "--dismiss", "3", "--because", "app.py:20 The branch handles this")
    assert again.returncode == 0, again.stdout + again.stderr
    assert "Dismissal recorded for finding 3. Still missing" in again.stdout
