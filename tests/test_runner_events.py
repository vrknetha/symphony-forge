"""The runner wakes from native file events or child exits without periodic local scans.

Test-audit: protects Done-when 1 (non-empty GIT_TRACE staying quiet across short former tick/pass
intervals while a child is held open and watched files are read, immediate wake on atomic file
replacement and child exit with FORGE_RUNNER_TICK and FORGE_RUNNER_PASS beyond timeout, and
bounded recovery when filesystem watch registration fails with ENOSPC). Closest existing test is
tests/test_runner_keeps_work_moving.py::test_2_runner_checks_for_work_and_reloads_changed_code,
which never asserts a quiet Git trace or failed watch subscriptions. No production seam.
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


def _quiet_window(trace_path, *, quiet_seconds: float = 1.5, timeout: float = 15.0,
                  read_paths: tuple = ()) -> None:
    """Assert `trace_path` captured real Git activity, then had zero growth for `quiet_seconds`."""
    _wait_for(lambda: trace_path.exists() and trace_path.stat().st_size > 0,
              timeout=timeout, detail=lambda: f"missing or empty Git trace at {trace_path}")
    text = trace_path.read_text(encoding="utf-8", errors="replace")
    assert "trace:" in text, f"Git trace did not record Git activity: {text[:300]!r}"

    deadline = time.monotonic() + timeout
    last_size = trace_path.stat().st_size
    quiet_since = time.monotonic()
    read_once = False
    while time.monotonic() < deadline:
        if not read_once and time.monotonic() - quiet_since >= quiet_seconds / 2:
            for path in read_paths:
                if path.is_file():
                    path.read_text(encoding="utf-8", errors="replace")
            read_once = True
        current = trace_path.stat().st_size
        if current != last_size:
            last_size = current
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= quiet_seconds:
            return
        time.sleep(0.1)
    raise AssertionError(f"Git trace kept growing; never stayed quiet for {quiet_seconds}s")


@pytest.mark.platform
@pytest.mark.parametrize("mode", ["events", "watch_limit"])
def test_1_runner_wakes_on_either_event(mode, land, tmp_path, monkeypatch, claude_payload):
    _install_multi_gh(land, tmp_path)
    _agent(land)
    hold_agents(land)
    _idle_macos_memory(land.repo)
    bin_dir = land.repo.bin

    def log() -> str:
        return _runner_log(land)

    if mode == "watch_limit":
        # Simulate Linux inotify watch exhaustion (ENOSPC) on schedule(): the runner must surface
        # the failure, keep Git quiet during subscription retries (no periodic repo scans), and
        # still wake when a watched input actually changes, then recover once watches free up.
        hook_dir = tmp_path / "watch-fail"
        hook_dir.mkdir()
        watch_ok = tmp_path / "watch-ok"
        (hook_dir / "sitecustomize.py").write_text(
            "import errno, os, pathlib, sys\n"
            "if hasattr(os, 'getloadavg'):\n"
            "    os.getloadavg = lambda: (0.0,) * 3\n"
            "if any('forge.runner' in arg for arg in sys.orig_argv):\n"
            "    from watchdog.observers import Observer\n"
            "    _real_schedule = Observer.schedule\n"
            f"    _ok = pathlib.Path({watch_ok.as_posix()!r})\n"
            "    def _fail_schedule(self, *args, **kwargs):\n"
            "        if not _ok.exists():\n"
            "            raise OSError(errno.ENOSPC, 'inotify watch limit reached')\n"
            "        return _real_schedule(self, *args, **kwargs)\n"
            "    Observer.schedule = _fail_schedule\n",
            encoding="utf-8",
        )
        git_trace = tmp_path / "watch-limit-git-trace.log"
        monkeypatch.setenv("PYTHONPATH", str(hook_dir) + os.pathsep + os.environ.get("PYTHONPATH", ""))
        monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
        monkeypatch.setenv("FORGE_RUNNER_PASS", "3600")
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        started = land.repo.forge("fix", "start", "Watch limit", "--done", "Still wakes",
                                  "--slug", "limit-one")
        assert started.returncode == 0, started.stdout + started.stderr
        monkeypatch.setenv("GIT_TRACE", git_trace.as_posix())
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        toml = land.repo.path / "forge.toml"
        try:
            assert land.repo.forge("lanes").returncode == 0
            _wait_for((bin_dir / "started-repo-fix-limit-one").exists, timeout=60, detail=log)
            _wait_for(lambda: "Could not watch" in log(), timeout=30, detail=log)

            # Subscription retries run every 1s while watches are exhausted; Git must stay quiet
            # across multiple retry intervals (no periodic local repo scans).
            _quiet_window(git_trace, quiet_seconds=2.5, timeout=15.0)

            # Start a second fix without touching any watched file; it must stay unstarted while
            # watched inputs remain unchanged across subscription retries.
            monkeypatch.setenv("FORGE_NO_RUNNER", "1")
            monkeypatch.delenv("GIT_TRACE", raising=False)
            second = land.repo.forge("fix", "start", "Watch limit two", "--done", "Recovered",
                                     "--slug", "limit-two")
            assert second.returncode == 0, second.stdout + second.stderr
            second_started = bin_dir / "started-repo-fix-limit-two"
            second_lock = land.repo.path / ".git" / "forge" / "land-limit-two.lock"
            _quiet_window(git_trace, quiet_seconds=1.5, timeout=15.0)
            assert not second_started.exists() and not second_lock.exists(), log()

            # Trigger an actual watched input change (atomic forge.toml replace) while watches are
            # still failing; comparing the affected input must wake the runner and start limit-two.
            replacement = land.repo.path / "forge.toml.tmp"
            replacement.write_text(toml.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            os.replace(replacement, toml)
            _wait_for(
                lambda: second_started.exists() or (second_lock.exists() and not _lock_is_free(second_lock)),
                timeout=60, detail=log,
            )
            # Allow watch registration to recover before finishing.
            watch_ok.touch()
            (bin_dir / "go-all").touch()
            _wait_for(lambda: (bin_dir / "merged-fix-limit-two").exists() and _runner_exited(tmp_path),
                      timeout=90, detail=log)
        finally:
            watch_ok.touch()
            (bin_dir / "go-all").touch()
        assert "Could not watch" in log()
        assert (bin_dir / "merged-fix-limit-one").exists(), log()
        assert (bin_dir / "merged-fix-limit-two").exists(), log()
        return

    (bin_dir / "sitecustomize.py").write_text(
        "import os\nif hasattr(os, 'getloadavg'):\n    os.getloadavg = lambda: (0.0,) * 3\n",
        encoding="utf-8",
    )

    # Phase 1: short former scan intervals (tick 0.05s, pass 0.2s) must NOT cause periodic Git scans
    # while a child is held open, and reading watched files must not wake a quiet runner.
    git_trace = tmp_path / "git-trace.log"
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    quiet_fix = land.repo.forge("fix", "start", "Quiet trace", "--done", "Stays quiet",
                                "--slug", "quiet-trace")
    assert quiet_fix.returncode == 0, quiet_fix.stdout + quiet_fix.stderr
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.2")
    monkeypatch.setenv("GIT_TRACE", git_trace.as_posix())
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    repos_file = tmp_path / "config" / "forge" / "repos"
    toml = land.repo.path / "forge.toml"
    go_all = bin_dir / "go-all"
    try:
        assert land.repo.forge("lanes").returncode == 0
        _wait_for((bin_dir / "started-repo-fix-quiet-trace").exists, timeout=60, detail=log)
        _quiet_window(git_trace, quiet_seconds=1.5, timeout=15.0, read_paths=(repos_file, toml))
        go_all.touch()
        _wait_for(lambda: (bin_dir / "merged-fix-quiet-trace").exists() and _runner_exited(tmp_path),
                  timeout=60, detail=log)
        go_all.unlink(missing_ok=True)

        # Phase 2: with former tick and pass far beyond timeout, atomic replacement of a watched
        # file and child exit each wake the runner immediately.
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        monkeypatch.delenv("GIT_TRACE", raising=False)
        land.repo.git("pull", "--ff-only", "-q", "origin", "main")
        folder = _setup_two_part_story(land, key=STORY)
        _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
        monkeypatch.delenv("CLAUDECODE", raising=False)
        monkeypatch.setenv("CODEX_THREAD_ID", "thr-test-coordinator")
        monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
        monkeypatch.setenv("FORGE_RUNNER_PASS", "3600")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

        one_started = bin_dir / f"started-repo-{STORY}-ONE"
        two_started = bin_dir / f"started-repo-{STORY}-TWO"
        watch_started = bin_dir / "started-repo-fix-watch-wake"

        assert land.repo.forge("lanes").returncode == 0
        _wait_for(one_started.exists, timeout=60, detail=log)

        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        started = land.repo.forge("fix", "start", "Watch wake", "--done", "Woke on file replace",
                                  "--slug", "watch-wake")
        assert started.returncode == 0, started.stdout + started.stderr
        watch_lock = land.repo.path / ".git" / "forge" / "land-watch-wake.lock"
        assert not watch_started.exists() and not watch_lock.exists()

        replacement = land.repo.path / "forge.toml.tmp"
        replacement.write_text(toml.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        os.replace(replacement, toml)
        _wait_for(
            lambda: watch_started.exists() or (watch_lock.exists() and not _lock_is_free(watch_lock)),
            timeout=60, detail=log,
        )

        # Release held children via an unwatched file; child exit wakes the runner to start TWO.
        go_all.touch()
        _wait_for(lambda: (bin_dir / f"merged-task-{STORY}-TWO").exists() and _runner_exited(tmp_path),
                  timeout=90, detail=log)
    finally:
        go_all.touch()

    assert two_started.exists(), log()
    assert (bin_dir / f"merged-task-{STORY}-ONE").exists(), log()
    assert (bin_dir / f"merged-task-{STORY}-TWO").exists(), log()
    assert (bin_dir / "merged-fix-watch-wake").exists(), log()
