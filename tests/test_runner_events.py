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
import subprocess
import sys
import time
from pathlib import Path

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
                  read_paths: tuple = (), watch_flat: tuple = ()) -> None:
    """Assert `trace_path` captured real Git activity, then all watched logs stay flat for `quiet_seconds`."""
    _wait_for(lambda: trace_path.exists() and trace_path.stat().st_size > 0,
              timeout=timeout, detail=lambda: f"missing or empty Git trace at {trace_path}")
    text = trace_path.read_text(encoding="utf-8", errors="replace")
    assert "trace:" in text, f"Git trace did not record Git activity: {text[:300]!r}"

    tracked = (trace_path, *watch_flat)
    def _sizes() -> tuple[int, ...]:
        return tuple(p.stat().st_size if p.exists() else 0 for p in tracked)

    deadline = time.monotonic() + timeout
    last_sizes = _sizes()
    quiet_since = time.monotonic()
    read_once = False
    while time.monotonic() < deadline:
        if not read_once and time.monotonic() - quiet_since >= quiet_seconds / 2:
            for path in read_paths:
                if path.is_file():
                    path.read_text(encoding="utf-8", errors="replace")
            read_once = True
        current = _sizes()
        if current != last_sizes:
            last_sizes = current
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= quiet_seconds:
            return
        time.sleep(0.1)
    raise AssertionError(f"Activity kept growing ({tracked}); never stayed quiet for {quiet_seconds}s")


@pytest.mark.platform
@pytest.mark.timeout(300 if sys.platform == "win32" else 150)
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
        # Simulate partial watch exhaustion (ENOSPC): .git/forge succeeds natively while repo root,
        # state_dir and a recursive os.walk of src/forge fail partway through. Retries must not
        # repeat Git, repo-inventory or directory-enumeration scans, and exact native watches must
        # recover while the child is still held before replacing forge.toml.
        hook_dir = tmp_path / "watch-fail"
        hook_dir.mkdir()
        watch_ok = tmp_path / "watch-ok"
        recovered_log = tmp_path / "watch-recovered.log"
        inventory_log = tmp_path / "inventory-reads.log"
        walks_log = tmp_path / "source-walks.log"
        forge_dir_resolved = (land.repo.path / ".git" / "forge").resolve().as_posix()
        src_resolved = (Path(__file__).resolve().parents[1] / "src" / "forge").resolve().as_posix()
        (hook_dir / "sitecustomize.py").write_text(
            "import errno, os, pathlib, sys\n"
            "if hasattr(os, 'getloadavg'):\n"
            "    os.getloadavg = lambda: (0.0,) * 3\n"
            "if any('forge.runner' in arg for arg in sys.orig_argv):\n"
            "    from watchdog.observers import Observer\n"
            "    _real_schedule = Observer.schedule\n"
            "    _real_read_text = pathlib.Path.read_text\n"
            "    _real_rglob = pathlib.Path.rglob\n"
            "    _real_walk = os.walk\n"
            f"    _ok = pathlib.Path({watch_ok.as_posix()!r})\n"
            f"    _rec = pathlib.Path({recovered_log.as_posix()!r})\n"
            f"    _inv = pathlib.Path({inventory_log.as_posix()!r})\n"
            f"    _walks = pathlib.Path({walks_log.as_posix()!r})\n"
            f"    _partial_ok = {forge_dir_resolved!r}\n"
            "    def _counted_walk(top, *args, **kwargs):\n"
            "        with _walks.open('a', encoding='utf-8') as out:\n"
            "            out.write(f'walk:{pathlib.Path(os.fsdecode(top)).resolve().as_posix()}\\n')\n"
            "        return _real_walk(top, *args, **kwargs)\n"
            "    def _fail_schedule(self, handler, path, *args, recursive=False, **kwargs):\n"
            "        resolved = pathlib.Path(os.fsdecode(path)).resolve().as_posix()\n"
            "        if not _ok.exists() and resolved != _partial_ok:\n"
            "            if recursive:\n"
            "                for idx, _ in enumerate(os.walk(path)):\n"
            "                    if idx >= 1:\n"
            "                        break\n"
            "            raise OSError(errno.ENOSPC, 'inotify watch limit reached')\n"
            "        watch = _real_schedule(self, handler, path, *args, recursive=recursive, **kwargs)\n"
            "        with _rec.open('a', encoding='utf-8') as out:\n"
            "            out.write(resolved + '\\n')\n"
            "        return watch\n"
            "    def _counted_read_text(self, *args, **kwargs):\n"
            "        if self.name == 'repos':\n"
            "            with _inv.open('a', encoding='utf-8') as out:\n"
            "                out.write('read\\n')\n"
            "        return _real_read_text(self, *args, **kwargs)\n"
            "    def _counted_rglob(self, pattern, *args, **kwargs):\n"
            "        if pattern == '*.py':\n"
            "            with _walks.open('a', encoding='utf-8') as out:\n"
            "                out.write('rglob\\n')\n"
            "        return _real_rglob(self, pattern, *args, **kwargs)\n"
            "    os.walk = _counted_walk\n"
            "    Observer.schedule = _fail_schedule\n"
            "    pathlib.Path.read_text = _counted_read_text\n"
            "    pathlib.Path.rglob = _counted_rglob\n",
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

        def _lines(path) -> int:
            return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0

        def _recovered_entries() -> set[str]:
            return set(recovered_log.read_text(encoding="utf-8").splitlines()) if recovered_log.exists() else set()

        try:
            assert land.repo.forge("lanes").returncode == 0
            _wait_for((bin_dir / "started-repo-fix-limit-one").exists, timeout=60, detail=log)
            _wait_for(lambda: "Could not watch" in log(), timeout=30, detail=log)
            _wait_for(lambda: _lines(inventory_log) > 0 and _lines(walks_log) > 0, timeout=15, detail=log)
            # Partial registration: .git/forge succeeded natively while repo root and src/forge failed.
            repo_resolved = land.repo.path.resolve().as_posix()
            state_resolved = (tmp_path / "config" / "forge").resolve().as_posix()
            initial_entries = _recovered_entries()
            assert forge_dir_resolved in initial_entries
            assert repo_resolved not in initial_entries and src_resolved not in initial_entries

            # Subscription retries run every 1s inside wait() for non-recursive files only; Git,
            # repo-inventory reads and directory walks (os.walk + rglob) must stay flat across retries.
            _quiet_window(git_trace, quiet_seconds=2.5, timeout=15.0,
                          watch_flat=(inventory_log, walks_log))
            inv_settled = _lines(inventory_log)
            walks_settled = _lines(walks_log)

            # Start a second fix without touching any watched file; it must stay unstarted while
            # watched inputs remain unchanged across subscription retries.
            monkeypatch.setenv("FORGE_NO_RUNNER", "1")
            monkeypatch.delenv("GIT_TRACE", raising=False)
            second = land.repo.forge("fix", "start", "Watch limit two", "--done", "Recovered",
                                     "--slug", "limit-two")
            assert second.returncode == 0, second.stdout + second.stderr
            second_started = bin_dir / "started-repo-fix-limit-two"
            second_lock = land.repo.path / ".git" / "forge" / "land-limit-two.lock"
            _quiet_window(git_trace, quiet_seconds=1.5, timeout=15.0,
                          watch_flat=(inventory_log, walks_log))
            assert not second_started.exists() and not second_lock.exists(), log()
            assert _lines(inventory_log) == inv_settled
            assert _lines(walks_log) == walks_settled

            # Allow native watch registration to succeed while limit-one is STILL held open, and
            # require exact directory entries (never substring matches against .git/forge).
            watch_ok.touch()
            _wait_for(
                lambda: {repo_resolved, state_resolved, src_resolved} <= _recovered_entries(),
                timeout=15, detail=lambda: f"recovered={_recovered_entries()}\n{log()}",
            )
            assert not second_started.exists() and not second_lock.exists(), log()

            # Trigger a file replacement through the recovered native subscription and verify wake.
            replacement = land.repo.path / "forge.toml.tmp"
            replacement.write_text(toml.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            os.replace(replacement, toml)
            _wait_for(
                lambda: second_started.exists() or (second_lock.exists() and not _lock_is_free(second_lock)),
                timeout=60, detail=log,
            )
            (bin_dir / "go-all").touch()
            _wait_for(lambda: (bin_dir / "merged-fix-limit-two").exists() and _runner_exited(tmp_path),
                      timeout=180 if sys.platform == "win32" else 90, detail=log)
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
                  timeout=180 if sys.platform == "win32" else 90, detail=log)
    finally:
        go_all.touch()

    assert two_started.exists(), log()
    assert (bin_dir / f"merged-task-{STORY}-ONE").exists(), log()
    assert (bin_dir / f"merged-task-{STORY}-TWO").exists(), log()
    assert (bin_dir / "merged-fix-watch-wake").exists(), log()


@pytest.mark.platform
def test_2_runner_events_shim_preserves_windows_tidy_retries(tmp_path):
    # Test-audit:
    # 1. Protects legacy two-argument Windows retry behavior on forge.runner_events.tidy_finished,
    #    canonical refusal when pending_fn is omitted on Windows, POSIX single-pass behavior, and
    #    shared object identity with forge.adapters.runner_events.
    # 2. Regression: aliasing sys.modules['forge.runner_events'] to the adapter caused two-arg
    #    tidy_finished(tidy_fn, top) on Windows to skip retries silently.
    # 3. Closest existing test: tests/test_runner_events.py::test_1_runner_wakes_on_either_event,
    #    which runs full runner wake flows on POSIX/native OS and cannot simulate the legacy two-arg
    #    Windows retry contract. New cross-platform subprocess test using the existing pattern from
    #    tests/test_slack_files.py::test_6_private_binary_write_preserves_crlf_and_prunes_retention.
    # 4. No production seam needed; calls the public root shim and canonical adapter directly.
    source = Path(__file__).resolve().parents[1] / "src"
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(source), os.environ.get("PYTHONPATH", ""))),
    }
    script = """
import os, sys, time
from pathlib import Path
from forge import recovery, runner_events
from forge.adapters import runner_events as canonical

for attr in ("EventWaiter", "_stat_sig", "apply_arrived", "next_deadline", "schedule_remote_check"):
    assert getattr(runner_events, attr) is getattr(canonical, attr), attr

root = Path(sys.argv[1])
saved_name = os.name
saved_sleep = time.sleep
saved_pending = recovery.pending_cleanups
sleeps = []
time.sleep = lambda delay: sleeps.append(delay)

try:
    os.name = "posix"
    tidy_calls = []
    pending_calls = []
    recovery.pending_cleanups = lambda top: (pending_calls.append(top) or {"X": {}})
    runner_events.tidy_finished(lambda top: tidy_calls.append(top) or 0, root)
    assert tidy_calls == [root] and pending_calls == [] and sleeps == []

    os.name = "nt"
    tidy_calls.clear()
    pending_calls.clear()
    responses = iter([{"X": {}}, {}])
    recovery.pending_cleanups = lambda top: (pending_calls.append(top), next(responses))[1]
    runner_events.tidy_finished(lambda top: tidy_calls.append(top) or 0, root)
    assert tidy_calls == [root, root], tidy_calls
    assert pending_calls == [root, root], pending_calls
    assert sleeps == [0.1], sleeps

    sleeps.clear()
    tidy_calls.clear()
    try:
        canonical.tidy_finished(lambda top: tidy_calls.append(top) or 0, root)
        raise AssertionError("canonical tidy_finished accepted missing pending_fn on Windows")
    except ValueError as exc:
        assert "pending_fn" in str(exc), exc
    assert tidy_calls == [root], tidy_calls

    sleeps.clear()
    tidy_calls.clear()
    explicit_calls = []
    explicit_responses = iter([{"X": {}}, {}])
    canonical.tidy_finished(
        lambda top: tidy_calls.append(top) or 0,
        root,
        pending_fn=lambda top: (explicit_calls.append(top), next(explicit_responses))[1],
    )
    assert tidy_calls == [root, root], tidy_calls
    assert explicit_calls == [root, root], explicit_calls
    assert sleeps == [0.1], sleeps
finally:
    os.name = saved_name
    time.sleep = saved_sleep
    recovery.pending_cleanups = saved_pending
"""
    res = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        env=env, capture_output=True, text=True, timeout=15,
    )
    assert res.returncode == 0, res.stderr
