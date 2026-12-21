"""A clean update during CI keeps the stacked part's earlier conflict resolution."""

import subprocess

import pytest

from test_close import env  # noqa: F401 -- shared close fixture
from test_close_replays_after_parent_review_commits import parent_merged_after_part_picked_up_its_review_commits
from test_reviewchoice_skip import _default_moves_during_checks

STORY = "close-replays-stacked-story-parts-after"


@pytest.mark.platform
def test_1_close_merges_unrelated_ci_update_into_resolved_part(env, tmp_path, monkeypatch):
    repo, part = parent_merged_after_part_picked_up_its_review_commits(env, False, "one-pickup")
    writer = repo.path.parent / "default-writer"
    env.commit(writer, "use.py", "B_VALUE = 2\n")
    repo.git("push", "-q", "origin", "main", cwd=writer)
    repo.git("fetch", "-q", "origin")
    merge = subprocess.run(["git", "merge", "--no-edit", "origin/main"], cwd=part, capture_output=True)
    assert merge.returncode == 1 and repo.git("diff", "--name-only", "--diff-filter=U", cwd=part) == "use.py"
    resolved = env.commit(part, "use.py", "B_VALUE = 3\n", "Combine both changes")
    during = tmp_path / "during-checks"
    during.mkdir()
    _default_moves_during_checks(env, during, part, False, monkeypatch)

    closed = env.close("STACK/B")

    assert closed.returncode == 0, closed.stdout + closed.stderr
    incoming = (during / "default-head").read_text("utf-8").strip()
    head = repo.git("rev-parse", "origin/task/STACK-B")
    repo.git("merge-base", "--is-ancestor", resolved, head)
    assert incoming in repo.git("log", "--first-parent", "--merges", "--format=%P", f"{resolved}..{head}").split()
    assert repo.git("show", f"{head}:use.py") == "B_VALUE = 3"
