"""An interrupted chat checkout must disappear while healthy work stays visible."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_doctor_fix import _client
from test_runner_moves_approved_work_to_merge import _wait_for

STORY = "FIX-A-HALF-MADE-TEMPORARY-CHECKOUT-WITH-AN-U"


@pytest.fixture
def healthy_repo(repo, tmp_path, monkeypatch):
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    _client(repo)
    started = repo.forge("fix", "start", "Keep healthy work visible",
                         "--done", "Show healthy work", "--slug", "healthy-fix")
    assert started.returncode == 0, started.stdout + started.stderr
    return repo


@pytest.mark.platform
@pytest.mark.parametrize("command", [("next",), ("hook", "handoff"), ("runner",)])
def test_1_recovers_abandoned_chat_checkout(healthy_repo, tmp_path, command):
    repo = healthy_repo
    if command == ("runner",):
        registered = repo.forge("next")
        assert registered.returncode == 0, registered.stdout + registered.stderr
    abandoned = tmp_path / "forge-chats-interrupted" / "item"
    repo.git("worktree", "add", "--no-checkout", "--detach", abandoned.as_posix(), "HEAD")
    admin = repo.path / ".git/worktrees/item"
    (admin / "HEAD").unlink()
    initializing = admin / "locked"
    initializing.write_text("initializing", encoding="utf-8")
    old = time.time() - 3600
    os.utime(initializing, (old, old))

    if command == ("runner",):
        source = Path(__file__).resolve().parents[1] / "src"
        entry = f"import sys; sys.path.insert(0, {str(source)!r}); from forge.runner import main; sys.exit(main())"
        log = repo.path / ".git/forge/runner.log"
        with subprocess.Popen([sys.executable, "-c", entry], cwd=repo.path) as process:
            try:
                _wait_for(lambda: log.exists() and "[healthy-fix]" in log.read_text(encoding="utf-8"),
                          timeout=30)
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
    else:
        result = repo.forge(*command)
        assert result.returncode == 0, result.stdout + result.stderr
        report = (result.stdout if command == ("next",) else
                  (repo.path / ".git/forge/handoff.md").read_text(encoding="utf-8"))
        assert "healthy-fix" in report
    assert not abandoned.exists()
    assert not admin.exists()


@pytest.mark.platform
def test_2_next_lists_healthy_work_when_chat_checkout_is_unreadable(healthy_repo):
    # Git created the initialization lock but stopped before writing gitdir.
    admin = healthy_repo.path / ".git/worktrees/item"
    admin.mkdir(parents=True)
    lock = admin / "locked"
    lock.write_text("initializing", encoding="utf-8")

    result = healthy_repo.forge("next")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "healthy-fix" in result.stdout
    assert lock.read_text(encoding="utf-8") == "initializing"
