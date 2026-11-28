from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from conftest import ROOT
from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (  # noqa: F401
    TWO_PART_PLAN, _approve, _human_merge, _install_multi_gh, _lock_is_free,
    _runner_exited, _runner_lock, _runner_log, _setup_two_part_story, _wait_for, runner_cleanup,
)

STORY = "FORGE-RUNNER-2"


@pytest.mark.platform
@pytest.mark.parametrize("approval_days", [3, 8])
def test_1_runner_takes_recent_work(approval_days, land, tmp_path, monkeypatch, claude_payload, fake_clock):
    _install_multi_gh(land, tmp_path)
    _agent(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    now = datetime.now(timezone.utc)
    folder = _setup_two_part_story(land, key=STORY)
    monkeypatch.setenv("FORGE_NOW", (now - timedelta(days=approval_days)).isoformat())
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    if approval_days == 8:
        monkeypatch.setenv("FORGE_NOW", (now - timedelta(days=1)).isoformat())
        assert land.repo.forge("task", "start", f"{STORY}/ONE").returncode == 0
        assert land.repo.forge("land", f"{STORY}/ONE").returncode == 0

    monkeypatch.setenv("FORGE_NOW", (now - timedelta(days=3)).isoformat())
    assert land.repo.forge("fix", "start", "Recent fix", "--done", "Build recent fix",
                           "--slug", "recent-fix").returncode == 0
    monkeypatch.delenv("FORGE_NOW")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert land.repo.forge("lanes").returncode == 0

    _wait_for(lambda: _runner_exited(tmp_path))
    assert (land.repo.bin / f"merged-task-{STORY}-TWO").exists(), _runner_log(land)
    assert (land.repo.bin / "merged-fix-recent-fix").exists(), _runner_log(land)


@pytest.mark.platform
def test_2_runner_checks_for_work_and_reloads_changed_code(land, tmp_path, monkeypatch, claude_payload):
    source = tmp_path / "source"
    shutil.copytree(ROOT / "src" / "forge", source / "forge", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / ".codex" / "skills" / "test-audit",
                    tmp_path / ".codex" / "skills" / "test-audit")
    _install_multi_gh(land, tmp_path, source=source)
    _agent(land, 'merge = "human"\n')
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    folder = _setup_two_part_story(land, key=STORY)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    assert land.repo.forge("fix", "start", "Owner stop", "--done", "Owner resumes",
                           "--slug", "owner-stop").returncode == 0
    assert land.repo.forge("stop", "owner-stop").returncode == 0
    # Simulate an existing install so the old runner reaches the polling gap.
    legacy = tmp_path / "config" / "forge" / "runner-installed-at"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    stamp = "2020-01-01T00:00:00+00:00\n"
    legacy.write_text(stamp, encoding="utf-8")

    monkeypatch.delenv("FORGE_NO_RUNNER")
    code = (f"import sys; sys.path.insert(0, {source.as_posix()!r}); "
            "from forge.cli import main; raise SystemExit(main())")
    command = subprocess.run([sys.executable, "-c", code, "lanes"], cwd=land.repo.path,
                             capture_output=True, text=True, timeout=30)
    assert command.returncode == 0, command.stderr

    def log():
        return _runner_log(land)

    _wait_for(lambda: f"{STORY}/ONE is ready; a human merges" in log(), detail=log)
    _human_merge(land, tmp_path, f"task/{STORY}-ONE")
    _wait_for(lambda: f"{STORY}/TWO is ready; a human merges" in log(), timeout=20, detail=log)

    info = tmp_path / "config" / "forge" / "runner.json"
    old_pid = json.loads(info.read_text("utf-8"))["pid"]
    code_file = source / "forge" / "runner.py"
    modified = max(path.stat().st_mtime for path in (source / "forge").rglob("*.py")) + 5
    os.utime(code_file, (modified, modified))

    def replaced():
        try:
            pid = json.loads(info.read_text("utf-8"))["pid"]
        except (OSError, ValueError):
            return False
        return pid != old_pid and not _lock_is_free(_runner_lock(tmp_path))

    _wait_for(replaced, timeout=15, detail=log)
    _human_merge(land, tmp_path, f"task/{STORY}-TWO")
    _wait_for(lambda: _runner_exited(tmp_path))
    assert (tmp_path / "repo-fix-owner-stop").exists()
    assert legacy.read_text("utf-8") == stamp
