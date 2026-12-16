"""forge close <item> --show prints the saved review in full and runs nothing."""
import json
import sys

import pytest
import conftest
from test_close import blocked, env, finding  # noqa: F401

STORY = "FORGE-FINDINGS-1"


def _facts(env, where, branch):
    # The item's own checkout has its own FETCH_HEAD; the remote branch head moves on any push.
    fetch = (where / env.repo.git("rev-parse", "--git-path", "FETCH_HEAD", cwd=where))
    return (len(env.review_calls()), len(env.gh.calls()), env.repo.git("rev-parse", "HEAD", cwd=where),
            env.repo.git("status", "--porcelain", cwd=where),
            fetch.stat().st_mtime_ns if fetch.exists() else None,
            env.repo.git("ls-remote", "origin", branch, cwd=where))


def _block(number, priority, title, state, body):
    return f"{number}. {priority} {title} (app.py:1)\n{state}\n{body}"


@pytest.mark.parametrize("kind", ["task", "fix"])
def test_1_close_show_prints_saved_findings_in_full_and_runs_nothing(env, kind):
    marker = env.tmp / "tests-ran"
    conftest._install(env.repo.bin, "client-tests", f'''#!{sys.executable}
with open({json.dumps(marker.as_posix())}, "a", encoding="utf-8") as out:
    out.write("ran\\n")
''')
    settings = (env.repo.path / "forge.toml").read_text("utf-8")
    env.commit(env.repo.path, "forge.toml", settings + '\ntest = "client-tests"\ntest_place = "local"\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_task() if kind == "task" else env.start_fix()

    missing = env.repo.forge("close", item, "--show", cwd=where)
    assert missing.returncode != 0
    assert f"This checkout has no saved review of {item}." in missing.stderr
    assert "Next:" in missing.stderr

    # The same ordinary finding is open on a part and a named follow-up on a fix.
    p1 = finding("P1", "The greeting is missing")
    p1["body"] = "\n\n".join(f"Paragraph {n}: " + "the greeting has no text. " * 6 for n in range(40))
    assert p1["body"].count("\n") >= 40 and len(p1["body"]) > 4000
    p2 = finding("P2", "The greeting is plain")
    p2["body"] = "Gain 2, Work 1, Harm 1\nShort note."
    env.reviews(blocked(p1, p2))
    close = env.close(item)
    assert close.returncode == (1 if kind == "task" else 0), close.stdout + close.stderr

    # A later local commit: a push by --show would move the remote branch past its last close.
    env.commit(where, "later.py", "value = 1\n")
    branch = env.repo.git("branch", "--show-current", cwd=where)
    lines = marker.read_text("utf-8").count("\n")
    before = _facts(env, where, branch)
    state = "Open: blocks the merge." if kind == "task" else "Follow-up: Named follow-up at the round limit."
    first = _block(1, "P1", p1["title"], state, p1["body"])
    second = _block(2, "P2", p2["title"], "Open: does not block the merge.", p2["body"])
    shown = env.repo.forge("close", item, "--show", cwd=where)
    assert shown.returncode == 0, shown.stdout + shown.stderr
    review_status = "blocked" if kind == "task" else "clean"
    assert shown.stdout.startswith(f"Review: {review_status}.\n")
    assert first in shown.stdout and second in shown.stdout
    assert shown.stdout.index(first) < shown.stdout.index(second)
    assert marker.read_text("utf-8").count("\n") == lines
    assert _facts(env, where, branch) == before

    if kind == "fix":
        return
    dismissed = env.close(item, "--dismiss", "1", "--because", "app.py:1 the greeting exists")
    assert dismissed.returncode in (0, 1), dismissed.stdout + dismissed.stderr
    shown = env.repo.forge("close", item, "--show", cwd=where)
    done = _block(1, "P1", p1["title"], "Dismissed: app.py:1 the greeting exists.", p1["body"])
    # The clean review then records the advice as lived with; the state is shown with its own body.
    later = _block(2, "P2", p2["title"], "Dismissed: known: below the bar (live with).", p2["body"])
    assert shown.stdout.startswith("Review: clean.\n")
    assert done in shown.stdout and later in shown.stdout
