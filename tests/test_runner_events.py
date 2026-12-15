"""The runner wakes from native file events or child exits without periodic local scans.

Test-audit: protects Done-when 1 (quiet Git trace across former scan intervals while a child is
held open, immediate wake on atomic replacement of a watched file, and immediate wake on child
exit without touching watched files, with FORGE_RUNNER_TICK and FORGE_RUNNER_PASS beyond the test
timeout). Closest existing test is tests/test_runner_keeps_work_moving.py::test_2_runner_checks_for_work_and_reloads_changed_code,
which relies on short tick/pass intervals and never asserts a quiet Git trace. No production seam.
"""
from __future__ import annotations

import os
import time

import pytest

from test_close import env  # noqa: F401 -- pytest fixture
from test_land import _agent, land  # noqa: F401 -- pytest fixture
from test_lanes_agents import hold_agents
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture
    TWO_PART_PLAN,
    _approve,
    _idle_macos_memory,
    _install_multi_gh,
    _lock_is_free,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,
)

STORY = "FORGE-RUNNER-EVENTS-1"


def _quiet_window(trace_path, *, quiet_seconds: float = 2.5, timeout: float = 15.0) -> None:
    """Wait until `trace_path` has zero growth for `quiet_seconds` continuously."""
    deadline = time.monotonic() + timeout
    last_size = trace_path.stat().st_size if trace_path.exists() else 0
    quiet_since = time.monotonic()
    while time.monotonic() < deadline:
        current = trace_path.stat().st_size if trace_path.exists() else 0
        if current != last_size:
            last_size = current
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= quiet_seconds:
            return
        time.sleep(0.1)
    raise AssertionError(f"Git trace kept growing; never stayed quiet for {quiet_seconds}s")


@pytest.mark.platform
def test_1_runner_wakes_on_either_event(land, tmp_path, monkeypatch, claude_payload):
    _install_multi_gh(land, tmp_path)
    _agent(land)
    hold_agents(land)
    _idle_macos_memory(land.repo)
    (land.repo.bin / "sitecustomize.py").write_text("import os\nos.getloadavg = lambda: (0.0,) * 3\n", "utf-8")

    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")

    # Old tick and pass intervals are far beyond the test timeout.
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "3600")
    git_trace = tmp_path / "git-trace.log"
    monkeypatch.setenv("GIT_TRACE", git_trace.as_posix())
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    bin_dir = land.repo.bin
    one_started = bin_dir / f"started-repo-{STORY}-ONE"
    two_started = bin_dir / f"started-repo-{STORY}-TWO"
    watch_started = bin_dir / "started-repo-fix-watch-wake"

    def log() -> str:
        return _runner_log(land)

    try:
        assert land.repo.forge("lanes").returncode == 0
        _wait_for(one_started.exists, timeout=60, detail=log)

        # 1. Hold ONE open and verify Git stays quiet across former 2s scan intervals.
        _quiet_window(git_trace, quiet_seconds=2.5, timeout=15.0)

        # 2. Start a second item without waking the runner, then wake by atomically replacing forge.toml.
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        started = land.repo.forge("fix", "start", "Watch wake", "--done", "Woke on file replace",
                                  "--slug", "watch-wake")
        assert started.returncode == 0, started.stdout + started.stderr
        watch_lock = land.repo.path / ".git" / "forge" / "land-watch-wake.lock"
        assert not watch_started.exists() and not watch_lock.exists()

        toml = land.repo.path / "forge.toml"
        replacement = land.repo.path / "forge.toml.tmp"
        replacement.write_text(toml.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        os.replace(replacement, toml)
        _wait_for(
            lambda: watch_started.exists() or (watch_lock.exists() and not _lock_is_free(watch_lock)),
            timeout=30, detail=log,
        )

        # 3. Release the held children via an unwatched file; child exit wakes the runner to start TWO.
        (bin_dir / "go-all").touch()
        _wait_for(lambda: (bin_dir / f"merged-task-{STORY}-TWO").exists() and _runner_exited(tmp_path),
                  timeout=90, detail=log)
    finally:
        (bin_dir / "go-all").touch()

    assert two_started.exists(), log()
    assert (bin_dir / f"merged-task-{STORY}-ONE").exists(), log()
    assert (bin_dir / f"merged-task-{STORY}-TWO").exists(), log()
    assert (bin_dir / "merged-fix-watch-wake").exists(), log()
