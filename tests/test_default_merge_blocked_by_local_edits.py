"""A refused default merge must preserve the index and worktree and explain how to resume."""
import pytest

from test_close import env  # noqa: F401
from test_conflicting_pull_requests_stop_check_waits import _publish_default, client  # noqa: F401
from test_land import ITEM, _fix

STORY = "when-staged-or-unstaged-edits-block-the"


@pytest.mark.parametrize("command,built", [("work", False), ("land", False), ("land", True)],
                         ids=["work", "land-build", "land-close"])
def test_1_blocked_default_merge_preserves_edits_and_names_the_retry(client, command, built):
    environment, _, remote = client
    repo = environment.repo
    repo.git("switch", "fix/upgrade-client")
    for name in ("staged.txt", "unstaged.txt"):
        environment.commit(repo.path, name, "Original\n")
    _publish_default(repo, remote)
    repo.git("switch", "main")
    repo.git("merge", "--ff-only", "fix/upgrade-client")
    where = _fix(environment, worked=built)
    repo.git("switch", "fix/upgrade-client")
    for name in ("staged.txt", "unstaged.txt"):
        environment.commit(repo.path, name, "Default edit\n")
        (where / name).write_text("Local edit\n", encoding="utf-8")
    if built:
        environment.commit(repo.path, "app.py", "print('default')\n")
    _publish_default(repo, remote)
    repo.git("add", "staged.txt", cwd=where)
    head = repo.git("rev-parse", "HEAD", cwd=where)
    index = repo.git("diff", "--cached", cwd=where)
    changes = repo.git("diff", cwd=where)

    result = repo.forge(command, ITEM)

    assert result.returncode == 1, result.stdout + result.stderr
    problem, _, next_step = result.stderr.partition("\nNext: ")
    assert ITEM in problem, result.stdout + result.stderr
    assert "staged.txt" in problem.split()
    assert "unstaged.txt" in problem.split()
    assert "Commit" in next_step and "hand back" in next_step
    assert next_step.strip().endswith(f"forge {command} {ITEM}")
    assert "Traceback" not in result.stdout + result.stderr
    assert repo.git("rev-parse", "HEAD", cwd=where) == head
    assert repo.git("diff", "--cached", cwd=where) == index
    assert repo.git("diff", cwd=where) == changes
