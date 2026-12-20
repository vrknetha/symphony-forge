"""The next command still reports live work when Git lists a deleted checkout."""
import shutil

import pytest

from test_doctor_fix import _client

STORY = "FIX-NEXT-DELETED-WORKTREE-1"


@pytest.mark.platform
def test_1_next_skips_deleted_worktree(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    _client(repo)
    started = repo.forge("fix", "start", "Keep the live fix visible",
                         "--done", "Show the fix", "--slug", "live-fix")
    assert started.returncode == 0, started.stdout + started.stderr
    deleted = tmp_path / "deleted-worktree"
    repo.git("worktree", "add", "-qb", "fix/deleted-fix", str(deleted))
    shutil.rmtree(deleted)
    assert any(line.startswith("prunable ") for line in
               repo.git("worktree", "list", "--porcelain").splitlines())

    result = repo.forge("next")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "live-fix" in result.stdout
    assert "deleted-fix" not in result.stdout
