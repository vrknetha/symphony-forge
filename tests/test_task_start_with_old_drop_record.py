"""A lone conflict in an old part drop record does not block task start."""
import json

import pytest

from test_tasks_inherit_the_upgraded_forge_release import _open_story

STORY = "a-conflict-in-an-old-forge-part-drop-rec"


@pytest.mark.platform
@pytest.mark.parametrize("newer_side", ["story", "default"])
def test_1_task_start_keeps_the_newer_drop_record(repo, gh, tmp_path, newer_side):
    folder, _ = _open_story(repo, gh, tmp_path, conflict=True)
    # These commits model records from earlier Forge releases.
    fixture_hooks = f"core.hooksPath={tmp_path / 'record-fixture-hooks'}"
    path = ".factory/stories/BOARD/tasks/OLD.json"
    records = {}
    for side, checkout in (("story", folder), ("default", repo.path)):
        record = {"status": "dropped", "drop": {
            "at": f"2026-09-{26 if side == newer_side else 25}T10:00:00+00:00",
            "because": f"The {side} reason",
        }}
        records[side] = record
        file = checkout / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(record), encoding="utf-8")
        repo.git("add", path, cwd=checkout)
        repo.git("-c", fixture_hooks, "commit", "-qm", f"Record the {side} drop", cwd=checkout)
    repo.git("-c", fixture_hooks, "push", "-q", "origin", "fix/upgrade:main")

    blocked = repo.forge("task", "start", "BOARD/PAGE")
    assert blocked.returncode == 1 and "Resolve the merge conflicts" in blocked.stderr
    assert set(repo.git("diff", "--name-only", "--diff-filter=U", cwd=folder).splitlines()) == {
        "README.md", path,
    }
    assert repo.git("branch", "--list", "task/BOARD-PAGE") == ""

    # Make the code files agree and leave the same drop record conflict.
    repo.git("merge", "--abort", cwd=folder)
    (folder / "README.md").write_text("The upgraded readme\n", encoding="utf-8")
    repo.git("commit", "-qam", "Agree on the readme", cwd=folder)

    started = repo.forge("task", "start", "BOARD/PAGE")
    assert started.returncode == 0, started.stdout + started.stderr
    assert repo.git("branch", "--format=%(refname:short)", "--list", "task/BOARD-PAGE") == "task/BOARD-PAGE"
    assert repo.git("merge-base", "story/BOARD", "origin/main") == repo.git("rev-parse", "origin/main")
    assert json.loads(repo.git("show", f"story/BOARD:{path}")) == records[newer_side]
