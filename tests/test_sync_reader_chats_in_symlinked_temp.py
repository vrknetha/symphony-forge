"""Sync recovers earlier reader chats through a symlinked temporary folder.

The closest sync test covers a missing checkout, not a temporary worktree
whose path has two spellings or reader and worker chat files outside it.
This test uses real Git worktrees and the sync command with no production seam.
"""

import json

import pytest

from test_setup import _on_a_branch_with_forge_toml
from test_story import new_story

STORY = "sync-reader-chats-in-symlinked-temp"


@pytest.mark.platform
def test_1_sync_recovers_reader_chats_and_skips_notes_outside_the_worktree(
        repo, tmp_path, monkeypatch):
    actual = tmp_path / "temporary"
    actual.mkdir()
    alias = tmp_path / "temporary link"
    outside = tmp_path / "outside.read.md"
    outside.write_text("Keep these notes.\n", encoding="utf-8")
    try:
        alias.symlink_to(actual, target_is_directory=True)
        probe = tmp_path / "file link"
        probe.symlink_to(outside)
    except OSError:
        pytest.skip("File or directory symlinks are unavailable on this host")
    for name in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(name, alias.as_posix())

    records = repo.path / ".git/forge/threads/read"
    records.mkdir(parents=True)
    for key in ("ALIEN", "LOCAL", "REMOTE"):
        owner = new_story(repo, key)
        (records / f"{key}.json").write_text(json.dumps({
            "checkout": owner.as_posix(), "conversation": f"{key.lower()}-chat",
        }), encoding="utf-8")
        if key == "LOCAL":
            repo.git("worktree", "remove", "--force", owner.as_posix())
        else:
            notes = owner / "plans" / f"{key}.read.md"
            notes.unlink(missing_ok=True)
            notes.symlink_to(outside)

    worker_states = {
        "fix/worker": ".factory/fixes/worker.json",
        "task/LOCAL-WORK": ".factory/stories/LOCAL/tasks/WORK.json",
    }
    outside_tasks = tmp_path / "other tasks"
    outside_tasks.mkdir()
    outside_task = outside_tasks / "WORK.json"
    outside_task.write_bytes(outside.read_bytes())
    for branch, rel in worker_states.items():
        owner = tmp_path / branch.replace("/", "-")
        repo.git("worktree", "add", "-qb", branch, owner.as_posix())
        state = owner / rel
        if branch.startswith("fix/"):
            state.parent.mkdir(parents=True)
            state.symlink_to(outside)
            legacy = records.parent / "fix/worker.json"
        else:
            state.parent.parent.mkdir(parents=True)
            state.parent.symlink_to(outside_tasks, target_is_directory=True)
            legacy = records.parent / "task/LOCAL/WORK.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"checkout": owner.as_posix()}), encoding="utf-8")

    _on_a_branch_with_forge_toml(repo)
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert "conversation: local-chat" in repo.git(
        "show", "story/LOCAL:plans/LOCAL.read.md")
    warnings = [line for line in synced.stdout.splitlines() if line.startswith("Warning:")]
    for key in ("ALIEN", "REMOTE"):
        assert sum(f"plans/{key}.read.md leads outside this repo" in line for line in warnings) == 1
        assert (records / f"{key}.json").is_file()
    for rel in worker_states.values():
        assert sum(f"{rel} leads outside this repo" in line for line in warnings) == 1
    assert outside.read_text(encoding="utf-8") == "Keep these notes.\n"
    assert outside_task.read_text(encoding="utf-8") == "Keep these notes.\n"
