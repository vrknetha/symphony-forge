"""Close must distinguish a stopped build from an intentional record edit."""

import pytest

from test_close import STORY_DOC, env  # noqa: F401
from test_start_sorts_ideas import _back, _checkout, _fix, _offer, _signed_off, intake, land  # noqa: F401

STORY = "FIX-CLOSE-REQUIRES-SCOPED-WORK"


@pytest.mark.parametrize("kind,scope,change,dirty", [
    ("task", "app.py", "plans/result.md", None),
    ("task", "tests/test_app.py", "plans/result.md", "uncommitted.py"),
    ("fix", "tests/test_app.py", "plans/result.md", "plans/result.md"),
    ("fix", "plans/result.md", "plans/result.md", None),
    ("fix", "docs/result.md", "docs/result.md", None),
], ids=["clean-task", "dirty-task", "dirty-fix", "records-fix", "docs-fix"])
def test_1_close_requires_committed_work_for_code_scope(env, kind, scope, change, dirty):
    if kind == "task":
        item, where = env.start_approved_task(
            STORY_DOC.replace("`app.py`", f"`{scope}`"), changes={change: "# Build notes\n"})
    else:
        item, where = env.start_fix(
            changes={change: "# Result\n"}, scope=[scope], done_when=f"The result is in {change}")
    if dirty:
        (where / dirty).write_text("# Uncommitted work\n", encoding="utf-8")

    done = env.close(item)

    if scope == change:
        assert done.returncode == 0, done.stdout + done.stderr
        assert f"Ready: {item} has a clean review and green checks." in done.stdout
    else:
        assert done.returncode != 0, done.stdout + done.stderr
        detail = " The worktree has uncommitted changes." if dirty else ""
        assert f"The branch holds no work.{detail}\nNext: forge work {item}" in done.stderr


def test_2_close_uses_the_test_scope_from_fix_intake(intake):
    repo, top, _, _, _, env = intake
    _signed_off(intake)
    offered = _offer(intake, "Check the welcome message")
    started = _back(intake, offered, _fix("Check the welcome message") + "\nFile: tests/test_welcome.py")
    assert started.returncode == 0, started.stdout + started.stderr
    item = "check-the-welcome-message"
    where = _checkout(repo, top, f"fix/{item}")
    env.commit(where, "plans/result.md", "# Build notes\n")

    done = repo.forge("close", item, cwd=top)

    assert done.returncode != 0, done.stdout + done.stderr
    assert f"The branch holds no work.\nNext: forge work {item}" in done.stderr
