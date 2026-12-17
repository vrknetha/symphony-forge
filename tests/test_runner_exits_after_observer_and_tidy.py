"""The background runner exits cleanly after a wedged observer close or a tidied pending cleanup.

Test-audit: protects runner shutdown and exit after merging when (1) watchdog's Observer.unschedule_all
blocks during EventWaiter.close (as on Windows when DirectoryChangeReader.stop races CancelIoEx with
ReadDirectoryChangesExW), and (2) scan_repo schedules a pending-cleanup retry that doctor.tidy_finished
immediately resolves in the same pass. Closest existing test is
tests/test_runner_events.py::test_1_runner_wakes_on_either_event, which does not deterministically
block Observer.unschedule_all or force a scan_repo-then-tidy_finished pending cleanup transition.
No production seam.
"""
from __future__ import annotations

import os
import sys

import pytest

from test_close import env  # noqa: F401 -- pytest fixture
from test_land import _agent, land  # noqa: F401 -- pytest fixture
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture
    _idle_macos_memory,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,
)

STORY = "FIX-THE-SCHEDULED-FORGE-NEXT-FORGE-NEXT-YML"


@pytest.mark.platform
@pytest.mark.parametrize("case", ["blocked_observer_close", "tidy_clears_pending_retry"])
def test_1_runner_exits_after_observer_close_and_tidy_cleanup(case, land, tmp_path, monkeypatch):
    _install_multi_gh(land, tmp_path)
    _agent(land)
    _idle_macos_memory(land.repo)
    bin_dir = land.repo.bin
    hook_dir = tmp_path / "runner-hook"
    hook_dir.mkdir()
    hook_log = tmp_path / "hook.log"

    if case == "blocked_observer_close":
        slug = "blocked-close"
        (hook_dir / "sitecustomize.py").write_text(
            "import os, pathlib, sys, threading\n"
            "if hasattr(os, 'getloadavg'):\n"
            "    os.getloadavg = lambda: (0.0,) * 3\n"
            "if any('forge.runner' in arg for arg in sys.orig_argv):\n"
            "    from watchdog.observers import Observer\n"
            f"    _log = pathlib.Path({hook_log.as_posix()!r})\n"
            "    def _wedged_unschedule_all(self):\n"
            "        with _log.open('a', encoding='utf-8') as out:\n"
            "            out.write('unschedule_all_blocked\\n')\n"
            "        threading.Event().wait()\n"
            "    Observer.unschedule_all = _wedged_unschedule_all\n",
            encoding="utf-8",
        )
    else:
        slug = "tidy-retry"
        move_marker = tmp_path / "move-failed-once"
        finish_marker = tmp_path / "finish-failed-once"
        (hook_dir / "sitecustomize.py").write_text(
            "import os, pathlib, subprocess, sys\n"
            "if hasattr(os, 'getloadavg'):\n"
            "    os.getloadavg = lambda: (0.0,) * 3\n"
            f"_log = pathlib.Path({hook_log.as_posix()!r})\n"
            f"_move_once = pathlib.Path({move_marker.as_posix()!r})\n"
            f"_finish_once = pathlib.Path({finish_marker.as_posix()!r})\n"
            "try:\n"
            "    import forge.worktree_recovery as _wr\n"
            "except ModuleNotFoundError:\n"
            "    _wr = None\n"
            "if _wr is not None:\n"
            "    _real_move = _wr._move_worktree\n"
            "    _real_finish = _wr.finish_pending\n"
            "    if any('forge.runner' in arg for arg in sys.orig_argv):\n"
            "        def _patched_finish(top, record, *, report=None):\n"
            "            if not _finish_once.exists():\n"
            "                _finish_once.touch()\n"
            "                with _log.open('a', encoding='utf-8') as out:\n"
            "                    out.write('finish_pending_deferred\\n')\n"
            "                return False\n"
            "            ok = _real_finish(top, record, report=report)\n"
            "            with _log.open('a', encoding='utf-8') as out:\n"
            "                out.write(f'finish_pending_real:{ok}\\n')\n"
            "            return ok\n"
            "        _wr.finish_pending = _patched_finish\n"
            "    else:\n"
            "        def _patched_move(main, src, dst):\n"
            "            if not _move_once.exists():\n"
            "                _move_once.touch()\n"
            "                with _log.open('a', encoding='utf-8') as out:\n"
            "                    out.write('move_denied\\n')\n"
            "                return subprocess.CompletedProcess(\n"
            "                    ['git', 'worktree', 'move'], 1, stdout='', stderr='fatal: failed to move: Permission denied\\n',\n"
            "                )\n"
            "            return _real_move(main, src, dst)\n"
            "        _wr._move_worktree = _patched_move\n",
            encoding="utf-8",
        )
        monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "3600")

    monkeypatch.setenv("PYTHONPATH", str(hook_dir) + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.setenv("FORGE_RUNNER_TICK", "3600")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "3600")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    started = land.repo.forge("fix", "start", f"Runner exit {slug}", "--done", "Exits cleanly", "--slug", slug)
    assert started.returncode == 0, started.stdout + started.stderr
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    assert land.repo.forge("lanes").returncode == 0
    _wait_for(
        lambda: (bin_dir / f"merged-fix-{slug}").exists() and _runner_exited(tmp_path),
        timeout=45 if sys.platform == "win32" else 25,
        detail=lambda: _runner_log(land),
    )

    events = hook_log.read_text(encoding="utf-8").splitlines() if hook_log.exists() else []
    if case == "blocked_observer_close":
        assert "unschedule_all_blocked" in events, events
    else:
        assert "move_denied" in events, events
        assert "finish_pending_deferred" in events, events
        assert "finish_pending_real:True" in events, events
        assert not (tmp_path / f"repo-fix-{slug}").exists()
