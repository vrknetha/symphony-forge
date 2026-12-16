"""Command regressions for removal of finished items' Antigravity data.

Merge, drop and upgrade sync each own a distinct trigger. Existing cleanup
tests check worktrees and existing upgrade tests check generated files.
Neither detects retained Antigravity data. No production test seam is needed.
"""
import hashlib
import os

import pytest

from test_close import env  # noqa: F401
from test_doctor_fix import _prs
from test_merge_refreshes_behind_base import _client, _github_moves_default

STORY = "forge-leaves-antigravity-data-on-disk-af"
pytestmark = pytest.mark.platform


def _key(path):
    return hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:12]


def _save(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("Antigravity data\n", encoding="utf-8")
    return path


def _artifacts(repo, data, item, checkout):
    return (
        _save(data / "review" / item / "1" / "copy.txt"),
        _save(data / "read" / item / "copy.txt"),
        _save(data / "full" / _key(checkout) / "session.txt"),
        _save(repo / ".git" / "forge" / ("work-" + item.replace("/", "-") + ".log")),
    )


@pytest.mark.parametrize("command", ["merge", "drop"])
def test_1_merge_or_drop_removes_only_finished_antigravity_data(env, tmp_path, command):
    _client(env, tmp_path, False)
    item, where = env.start_fix()
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    if command == "merge":
        _github_moves_default(env, False, "CLEAN")
        (env.repo.bin / "default-moved").write_text(
            env.repo.git("rev-parse", "origin/main"), encoding="utf-8")
    else:
        env.gh.respond("pr", "close", "7", "--comment", "This change is no longer needed")
    data = tmp_path / "data" / "forge" / "antigravity" / _key(env.repo.path)
    finished = _artifacts(env.repo.path, data, item, where)
    shared = _save(data / "read-profile" / "session.txt")
    other = _save(data / "review" / "other-fix" / "1" / "copy.txt")

    result = (env.repo.forge("merge", item) if command == "merge" else
              env.repo.forge("fix", "drop", item, "--because", "This change is no longer needed"))

    assert result.returncode == 0, result.stdout + result.stderr
    assert [path for path in finished if path.exists()] == []
    assert shared.is_file() and other.is_file()


def test_2_upgrade_sync_removes_old_data_and_keeps_open_items_and_shared_profiles(
        env, tmp_path, monkeypatch):
    repo = env.repo
    current = (repo.path / "forge.toml").read_text("utf-8")
    version = repo.forge("--version").stdout.split()[-1]
    env.commit(repo.path, "forge.toml", current.replace(version, "v1.0.0"), "Pin the old release")
    stale, stale_tree = env.start("merged-fix", "fix/merged-fix", ".factory/fixes/merged-fix.json",
                                 {"kind": "fix", "why": "Old work", "done_when": "Old work is done"}, {})
    repo.git("merge", "--ff-only", "fix/merged-fix")
    repo.git("push", "-q", "origin", "main")
    _, part_tree = env.start_task()
    repo.git("push", "-q", "origin", "task/SHOP-T1", cwd=part_tree)
    repo.git("worktree", "remove", str(part_tree))
    repo.git("branch", "-D", "task/SHOP-T1")
    item, where = env.start_fix()
    env.commit(where, "forge.toml", current, "Pin the new release")
    data = tmp_path / "data" / "forge" / "antigravity" / _key(repo.path)
    finished = (*_artifacts(repo.path, data, "old-fix", tmp_path / "removed-worktree"),
                *_artifacts(repo.path, data, stale, stale_tree))
    opened = _artifacts(repo.path, data, item, where)
    part_folder = repo.path.parent / f"{repo.path.name}-SHOP-T1"
    part_profile = _save(data / "full" / _key(part_folder) / "session.txt")
    shared = _save(data / "read-profile" / "session.txt")
    box = _save(data / "full" / "0123456789ab" / "session.txt")
    monkeypatch.setenv("FORGE_BOX_AGY_PROFILE", str(box.parent))

    result = repo.forge("sync", cwd=where)

    assert result.returncode == 0, result.stdout + result.stderr
    assert all(path.is_file() for path in (*opened, part_profile, shared, box))
    assert [path for path in finished if path.exists()] == []


def test_3_doctor_cleans_external_merges_and_the_story_after_its_last_part(env, tmp_path):
    repo = env.repo
    data = tmp_path / "data" / "forge" / "antigravity" / _key(repo.path)
    story_folder = repo.path.parent / f"{repo.path.name}-story-SHOP"
    parent = _artifacts(repo.path, data, "SHOP", story_folder)
    for part, finished in (("T1", False), ("T2", True)):
        item, tree = env.start_task(part, {f"{part}.txt": "Part shipped\n"})
        branch = f"task/SHOP-{part}"
        artifacts = _artifacts(repo.path, data, item, tree)
        head = repo.git("rev-parse", branch)
        repo.git("merge", "--squash", branch)
        repo.git("commit", "-qm", f"Merge {part}")
        repo.git("push", "-q", "origin", "main")
        _prs(env.gh, (branch, head, "MERGED"))

        result = repo.forge("doctor")

        assert not tree.exists(), result.stdout + result.stderr
        assert [path for path in artifacts if path.exists()] == []
        assert [path for path in parent if path.exists()] == ([] if finished else list(parent))


def test_4_story_drop_removes_a_parts_profile_after_its_worktree_is_gone(env, tmp_path):
    repo = env.repo
    env.start("SHOP", "story/SHOP", ".factory/stories/SHOP/story.json", {"status": "planning"}, {})
    _, where = env.start_task()
    branch = "task/SHOP-T1"
    repo.git("worktree", "remove", str(where))
    part_folder = repo.path.parent / f"{repo.path.name}-SHOP-T1"
    data = tmp_path / "data" / "forge" / "antigravity" / _key(repo.path)
    profile = _save(data / "full" / _key(part_folder) / "session.txt")

    result = repo.forge("story", "drop", "SHOP", "--because", "The work is no longer needed")

    assert result.returncode == 0, result.stdout + result.stderr
    assert repo.git("branch", "--list", branch)
    assert not profile.exists()
