"""A merged pull request wins over a stale task or fix worktree in `forge next`.

Exercises src/forge/nextstep.py through the real command, including an unavailable open list.
"""

import json
import os
import re
import shlex

from test_story import DOC, setup

import pytest

pytestmark = pytest.mark.platform

STORY = "forge-next-lists-already-merged-fixes-an"


def test_1_next_names_merged_items_and_their_worktree_cleanup(repo, gh):
    setup(repo)
    repo.write("plans/SHOP.md", DOC)
    repo.write(".factory/stories/SHOP/story.json", json.dumps({"status": "approved", "title":
                                                               "Shoppers can save a basket"}))
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Approve basket story")
    repo.git("push", "-q", "origin", "main")

    task = repo.path.parent / "repo task SHOP SAVE"
    repo.git("worktree", "add", "-q", "-b", "task/SHOP-SAVE", str(task), "main")
    (task / ".factory" / "stories" / "SHOP" / "tasks").mkdir(parents=True)
    (task / ".factory" / "stories" / "SHOP" / "tasks" / "SAVE.json").write_text(
        json.dumps({"branch": "task/SHOP-SAVE", "status": "waiting for checks"}), encoding="utf-8")

    fix = repo.path.parent / "repo fix tidy up"
    repo.git("worktree", "add", "-q", "-b", "fix/tidy-up", str(fix), "main")
    (fix / ".factory" / "fixes").mkdir(parents=True)
    (fix / ".factory" / "fixes" / "tidy-up.json").write_text(
        json.dumps({"branch": "fix/tidy-up", "status": "waiting for checks"}), encoding="utf-8")

    gh.respond("pr", "list", "--state", "merged", stdout=json.dumps([
        {"headRefName": "task/SHOP-SAVE"}, {"headRefName": "fix/tidy-up"}]))
    result = repo.forge("next")

    assert result.returncode == 0, result.stderr
    assert "SHOP/SAVE is merged" in result.stdout
    assert "The fix tidy-up is merged" in result.stdout
    quote = (lambda path: str(path) if re.fullmatch(r"[a-zA-Z0-9_@%+=:,./-]+", str(path))
             else f'"{path}"' if os.name == "nt" else shlex.quote(str(path)))
    cleanup = {line for line in result.stdout.splitlines() if line.startswith("Next: git worktree remove ")}
    assert cleanup == {f"Next: git worktree remove {quote(task)}", f"Next: git worktree remove {quote(fix)}"}
    assert "waiting for its checks" not in result.stdout

    moved = repo.path.parent / "moved tidy up"
    repo.git("worktree", "move", str(fix), str(moved))
    repo.git("worktree", "remove", "--force", str(moved))
    moved.mkdir()
    pending = ".git/forge/recovery/tidy-up/pending.json"
    record = {
        "item": "tidy-up", "branch": "fix/tidy-up", "head": repo.git("rev-parse", "fix/tidy-up"),
        "original_path": fix.as_posix(), "moved_path": moved.as_posix(), "saved_copy": None,
    }
    repo.write(pending, json.dumps(record))
    result = repo.forge("next")
    assert result.returncode == 0, result.stderr
    assert [line for line in result.stdout.splitlines() if line.startswith("The fix tidy-up ")] == [
        "The fix tidy-up is merged. Its cleanup is still pending."]
    assert "forge work tidy-up" not in result.stdout
    assert moved.is_dir()

    queue = repo.forge("next", "--queue")
    assert queue.returncode == 0, queue.stderr
    assert queue.stdout.count("[tidy-up]") == 1, queue.stdout
    assert "Merged · Finish cleaning up the checkout." in queue.stdout

    # Windows can require administrator rights for directory symlinks.
    if os.name != "nt":
        forge_dir = repo.path / ".git" / "forge"
        real_forge_dir = repo.path / ".git" / "forge-data"
        forge_dir.rename(real_forge_dir)
        forge_dir.symlink_to(real_forge_dir.name, target_is_directory=True)
        saved_copy = forge_dir / "recovery" / "tidy-up" / "saved-copy"
        saved_copy.write_text("recoverable local change", encoding="utf-8")
        repo.write(pending, json.dumps({**record, "saved_copy": saved_copy.name}))
        result = repo.forge("next")
        assert result.returncode == 0, result.stderr
        assert "The fix tidy-up is merged. Its cleanup is still pending." in result.stdout
        assert "forge work tidy-up" not in result.stdout

    repo.write(pending, json.dumps({**record, "saved_copy": "../outside"}))
    result = repo.forge("next")
    assert result.returncode == 0, result.stderr
    assert "The fix tidy-up must wait. Check the saved cleanup record before you continue." in result.stdout
    assert "forge work tidy-up" not in result.stdout
    assert moved.is_dir()
