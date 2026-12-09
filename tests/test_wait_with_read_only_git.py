import os

import pytest

from test_runner_wait_for_stop import _start_fix


STORY = "review-findings-split-from-forge-runview"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0,
                    reason="Requires POSIX directory permissions")
def test_1_wait_delivers_a_saved_stop_with_read_only_git(repo):
    _start_fix(repo, "saved-fix")
    _start_fix(repo, "next-fix")
    record = repo.write(".git/forge/runner.json", '{"stopped": ["saved-fix"]}')
    guard = record.with_suffix(".guard")
    guard.touch()
    guard.chmod(0o400)
    record.parent.chmod(0o500)
    try:
        result = repo.forge("next", "--wait", timeout=15)
        record.parent.chmod(0o700)
        repo.write(".git/forge/runner.json", '{"stopped": ["saved-fix", "next-fix"]}')
        record.parent.chmod(0o500)
        resumed = repo.forge("next", "--wait", timeout=15)
    finally:
        record.parent.chmod(0o700)
        guard.chmod(0o600)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "saved-fix needs you:",
        "You stopped this item.",
        "Next: forge land saved-fix",
    ]
    assert resumed.returncode == 0, resumed.stderr
    assert resumed.stdout.splitlines() == [
        "next-fix needs you:",
        "You stopped this item.",
        "Next: forge land next-fix",
    ]
