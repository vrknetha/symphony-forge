"""A coordinator can unblock the staged commit while the worker's round stays open."""
import pytest

from test_board_status_and_times import OLD, _live_work_lock, _records
from test_githooks import commit, hooked, start_fix

pytestmark = pytest.mark.platform
STORY = "the-commit-hook-refuses-the-sixth-code-f"


def test_1_coordinator_unblocks_the_same_staged_commit_during_work(repo, monkeypatch):
    hooked(repo)
    fix, folder = start_fix(repo, "Rename the user model")
    _records(repo, "events.jsonl", [{"event": "run start", "id": "running-work",
                                    "item": fix, "kind": "work", "round": 1, "at": OLD}])
    _live_work_lock(repo, fix)

    files = [f"src/f{n}.py" for n in range(6)]
    with monkeypatch.context() as worker:
        worker.setenv("FORGE_WORKER", "1")
        refused = commit(folder, *files)
    assert refused.returncode != 0
    assert "changes 6 code files, over the limit of 5" in refused.stderr
    staged_tree = repo.git("write-tree", cwd=folder)

    allowed = repo.forge("fix", "allow-large", "The rename needs all six files", cwd=folder)
    assert allowed.returncode == 0, allowed.stderr
    assert "may now go over the fix limit." in allowed.stdout
    assert repo.git("diff", "--cached", "--name-only", cwd=folder).splitlines() == files
    assert repo.git("diff", "--cached", "--quiet", staged_tree, "--", *files, cwd=folder) == ""

    with monkeypatch.context() as worker:
        worker.setenv("FORGE_WORKER", "1")
        repo.git("commit", "-m", "Rename the user model", cwd=folder)
    assert repo.git("diff", "--name-only", "HEAD^", "HEAD", cwd=folder).splitlines() == files
