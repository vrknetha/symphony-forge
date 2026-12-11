import json
import os

import pytest

from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _human_merge, _install_multi_gh, _runner_exited, _runner_log, _wait_for,
    runner_cleanup,  # noqa: F401
)
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier, _notices

STORY = "FORGE-LANDOUTCOME-1"
ITEM = "runner-result"
BRANCH = f"fix/{ITEM}"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("case", ["wait", "owner", "merged", "cleanup", "dirty_cleanup", "missing"])
def test_1_runner_uses_land_outcomes_with_different_command_output(case, land, tmp_path, monkeypatch):
    _install_multi_gh(land, tmp_path)
    policy = "agent" if case == "merged" else "human"
    _agent(land, f'merge = "{policy}"\n')
    notice_log = _install_notifier(land)
    started = land.repo.forge("fix", "start", "Runner result", "--done", "The result is handled",
                             "--slug", ITEM)
    assert started.returncode == 0, started.stderr
    tree = tmp_path / f"repo-fix-{ITEM}"
    merged_marker = land.repo.bin / f"merged-fix-{ITEM}"
    if case in {"cleanup", "dirty_cleanup"}:
        ready = land.repo.forge("land", ITEM)
        assert ready.returncode == 0, ready.stdout + ready.stderr
        _human_merge(land, tmp_path, BRANCH)
        if case == "dirty_cleanup":
            (tree / "local.txt").write_text("Keep my local edits", encoding="utf-8")
        assert tree.exists()
    if case in {"owner", "missing"}:
        monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")

    with (land.repo.bin / "sitecustomize.py").open("a", encoding="utf-8") as startup:
        startup.write(f"""
import atexit, builtins, json, os, sys
from pathlib import Path
if sys.argv[1:] == ['land', {ITEM!r}] and os.environ.get('FORGE_RUNNER'):
    print('Child output was replaced.', flush=True)
    builtins.print = lambda *args, **kwargs: None
    if {case == "missing"!r}:
        sys.stdout.write("Stopped: {ITEM} needs you.\\nNext: forge merge {ITEM}\\n")
        if request := os.environ.get('_FORGE_LAND_RESULT'):
            result = Path(json.loads(request)[0])
            previous = Path({json.dumps((tmp_path / "earlier-result.json").as_posix())})
            def lose_result():
                if previous.exists():
                    result.write_bytes(previous.read_bytes())
                elif result.exists():
                    result.replace(previous)
            atexit.register(lose_result)
""")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0.1")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    assert land.repo.forge("lanes").returncode == 0

    def notices():
        return "\n".join(" ".join(notice) for notice in _notices(notice_log))

    if case == "wait":
        _wait_for(lambda: "https://github.com/" in notices(), timeout=45)
        assert not merged_marker.exists()
        _human_merge(land, tmp_path, BRANCH)
    _wait_for(lambda: _runner_exited(tmp_path), timeout=90, detail=lambda: _runner_log(land))
    log = _runner_log(land)
    assert "Child output was replaced." in log
    assert merged_marker.exists() == (case in {"wait", "merged", "cleanup", "dirty_cleanup"})
    assert tree.exists() == (case in {"owner", "missing", "dirty_cleanup"})
    summary = [notice for notice in _notices(notice_log) if "Forge runner done" in " ".join(notice)]
    count = 1 if case in {"wait", "merged"} else 0
    if os.name != "nt":  # Windows has item notices only.
        assert any(f"{count} merged." in " ".join(notice) for notice in summary), log
    if case == "owner":
        assert "The worker stopped with exit code 3" in notices()
        assert log.count("Child output was replaced.") == 1
    if case == "missing":
        assert (tmp_path / "earlier-result.json").is_file()
        assert log.count("Child output was replaced.") == 3
    if case == "dirty_cleanup":
        assert (tree / "local.txt").read_text(encoding="utf-8") == "Keep my local edits"
