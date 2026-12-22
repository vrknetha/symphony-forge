import os
from pathlib import Path

import pytest

from test_runner_wait_for_stop import _start_fix, _waiting


STORY = "review-findings-split-from-forge-runview"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                    reason="Requires POSIX directory permissions")
def test_1_wait_delivers_a_saved_stop_with_read_only_git(repo, tmp_path):
    _start_fix(repo, "saved-fix")
    _start_fix(repo, "next-fix")
    record = repo.write(".git/forge/runner.json", '{"stopped": ["saved-fix"]}')
    guard = record.with_suffix(".guard")
    guard.touch()
    guard.chmod(0o400)
    record.parent.chmod(0o500)
    try:
        result = repo.forge("next", "--wait", timeout=15)
        with _waiting(repo, tmp_path) as (wait, output):
            record.parent.chmod(0o700)
            next_record = '{"stopped": ["saved-fix", "next-fix"]}'
            # The guard remains read-only while the writer updates the record.
            repo.write(".git/forge/runner.new", next_record).replace(record)
            record.parent.chmod(0o500)
            assert wait.wait(timeout=15) == 0, output.read_text(encoding="utf-8")
        assert record.read_text(encoding="utf-8") == next_record
    finally:
        record.parent.chmod(0o700)
        guard.chmod(0o600)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "saved-fix needs you:",
        "You stopped this item.",
        "Next: forge land saved-fix",
    ]
    assert output.read_text(encoding="utf-8").splitlines() == [
        "next-fix needs you:",
        "You stopped this item.",
        "Next: forge land next-fix",
    ]


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                    reason="Requires POSIX directory permissions")
def test_2_wait_follows_git_refs_in_a_fresh_read_only_checkout(repo, tmp_path):
    _start_fix(repo, "pending-fix")
    listener = repo.at(tmp_path / "listener")
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(listener.path))
    git_dir = listener.path / ".git"
    assert not (git_dir / "forge").exists()
    merged = listener.git("rev-parse", "origin/fix/pending-fix")
    git_dir.chmod(0o500)
    try:
        first = listener.forge("next", "--wait", timeout=15)
        assert first.returncode == 0, first.stderr
        assert "pending-fix needs you:" in first.stdout
        with _waiting(listener, tmp_path) as (wait, output):
            listener.git("update-ref", "refs/remotes/origin/main", merged)
            assert wait.wait(timeout=15) == 0, output.read_text(encoding="utf-8")
        assert output.read_text(encoding="utf-8") == "Merged pending-fix.\n"
        drained = listener.forge("next", "--wait", timeout=15)
        assert drained.returncode == 0, drained.stderr
        assert drained.stdout == "No work is left.\n"
        assert not (git_dir / "forge").exists()
    finally:
        git_dir.chmod(0o700)


def test_3_git_status_inspection_never_takes_optional_index_lock(repo, monkeypatch):
    """Read-only worktree status scans never refresh the index or race concurrent commits."""
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "1")
    _start_fix(repo, "scan-fix")
    fix_tree = repo.path.parent / f"{repo.path.name}-fix-scan-fix"
    tracked = fix_tree / ".factory" / "fixes" / "scan-fix.json"
    index = Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=fix_tree))

    old_mtime = index.stat().st_mtime - 10
    os.utime(index, (old_mtime, old_mtime))
    tracked_stat = tracked.stat()
    # Bump tracked mtime without changing contents so Git would otherwise refresh index via index.lock.
    os.utime(tracked, (tracked_stat.st_atime + 10, tracked_stat.st_mtime + 10))
    before = (index.stat().st_ino, index.stat().st_mtime_ns)

    listed = repo.forge("next")
    assert listed.returncode == 0, listed.stderr
    assert (index.stat().st_ino, index.stat().st_mtime_ns) == before

    queued = repo.forge("next", "--queue")
    assert queued.returncode == 0, queued.stderr
    assert (index.stat().st_ino, index.stat().st_mtime_ns) == before
