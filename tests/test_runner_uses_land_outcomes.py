import json
import os
import subprocess
import sys
from pathlib import Path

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
BASE = "base-result"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("case", [
    "wait", "owner", "merged", "cleanup", "dirty_cleanup", "missing",
    "open_merge", "git_network", "git_refusal", "stopped_dependency", "dropped_dependency", "cleanup_refused",
    "worker_busy",
])
def test_1_runner_uses_land_outcomes_with_different_command_output(case, land, tmp_path, monkeypatch):
    _install_multi_gh(land, tmp_path)
    policy = "agent" if case in {"merged", "cleanup_refused", "worker_busy"} else "human"
    _agent(land, f'merge = "{policy}"\n')
    notice_log = _install_notifier(land)
    waits_for_base = case in {"stopped_dependency", "dropped_dependency"}
    parent = []
    start_at = land.repo.path
    teammate = tmp_path / "teammate"
    if waits_for_base:
        started = land.repo.forge("fix", "start", "Base result", "--done", "The base is ready",
                                  "--slug", BASE)
        assert started.returncode == 0, started.stdout + started.stderr
        base_tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
        base_record = base_tree / f".factory/fixes/{BASE}.json"
        base_record.write_text(json.dumps({**json.loads(base_record.read_text("utf-8")), "scope": [f"{BASE}.txt"]}), "utf-8")
        if case == "dropped_dependency":
            land.repo.git("commit", "-qam", "Record base-result scope", cwd=base_tree)
        parent = ["--parent", f"fix/{BASE}"]
        start_at = tmp_path / f"repo-fix-{BASE}"
        if case == "dropped_dependency":
            # The other clone tracks only the default and base branches.
            land.repo.git("clone", str(tmp_path / "remote.git"), str(teammate))
            land.repo.git("config", "--replace-all", "remote.origin.fetch",
                          "+refs/heads/main:refs/remotes/origin/main", cwd=teammate)
            land.repo.git("config", "--add", "remote.origin.fetch",
                          f"+refs/heads/fix/{BASE}:refs/remotes/origin/fix/{BASE}", cwd=teammate)
    started = land.repo.forge("fix", "start", "Runner result", "--done", "The result is handled",
                             "--slug", ITEM, *parent, cwd=start_at)
    assert started.returncode == 0, started.stderr
    tree = tmp_path / f"repo-fix-{ITEM}"
    item_record = tree / f".factory/fixes/{ITEM}.json"
    item_record.write_text(json.dumps({**json.loads(item_record.read_text("utf-8")), "scope": [f"{ITEM}.txt"]}), "utf-8")
    merged_marker = land.repo.bin / f"merged-fix-{ITEM}"
    if case in {"open_merge", "stopped_dependency"}:
        land.commit(land.repo.path, "default.txt", "New work on main")
        land.repo.git("merge", "--no-ff", "--no-commit", "main", cwd=start_at if parent else tree)
    if case == "dropped_dependency":
        land.repo.git("worktree", "remove", str(start_at))
    if case in {"cleanup", "dirty_cleanup", "cleanup_refused"}:
        if case == "cleanup_refused":
            worked = land.repo.forge("work", ITEM)
            assert worked.returncode == 0, worked.stdout + worked.stderr
            ready = land.repo.forge("close", ITEM)
        else:
            ready = land.repo.forge("land", ITEM)
        assert ready.returncode == 0, ready.stdout + ready.stderr
        _human_merge(land, tmp_path, BRANCH)
        if case == "dirty_cleanup":
            (tree / "local.txt").write_text("Keep my local edits", encoding="utf-8")
        assert tree.exists()
    if case in {"owner", "missing"}:
        monkeypatch.setenv("STUB_CLAUDE_EXIT", "3")

    worker_trigger = tmp_path / "worker-trigger"
    worker_held = tmp_path / "worker-held"
    worker_release = tmp_path / "worker-release"
    worker_launches = tmp_path / "worker-launches"
    probe_item = "other-work"
    probe_merged = land.repo.bin / f"merged-fix-{probe_item}"
    probe_tree = tmp_path / f"repo-fix-{probe_item}"
    holder: subprocess.Popen[bytes] | None = None
    if case == "worker_busy":
        holder_code = f"""
import sys, time
from pathlib import Path
sys.path.insert(0, {json.dumps((Path(__file__).resolve().parents[1] / "src").as_posix())})
from forge import round_notes
trigger = Path({json.dumps(worker_trigger.as_posix())})
held = Path({json.dumps(worker_held.as_posix())})
release = Path({json.dumps(worker_release.as_posix())})
deadline = time.monotonic() + 180
while not trigger.exists() and time.monotonic() < deadline:
    time.sleep(0.02)
if not trigger.exists():
    raise SystemExit(2)
with round_notes.hold(Path.cwd(), {ITEM!r}, "Fix"):
    held.touch()
    while not release.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
"""
        holder = subprocess.Popen(
            [sys.executable, "-c", holder_code],
            cwd=land.repo.path,
            env={**os.environ, "FORGE_NO_RUNNER": "1"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    git_error = {
        "git_network": "fatal: The requested URL returned error: 503",
        "git_refusal": "fatal: access to the remote repository was denied",
        "cleanup_refused": "error: remote refused to remove the branch",
    }.get(case, "")
    with (land.repo.bin / "sitecustomize.py").open("a", encoding="utf-8") as startup:
        startup.write(f"""
import atexit, builtins, json, os, sys, time
from pathlib import Path
if sys.argv[1:] == ['land', {ITEM!r}] and os.environ.get('FORGE_RUNNER'):
    if {case == "worker_busy"!r}:
        with Path({json.dumps(worker_launches.as_posix())}).open("a", encoding="utf-8") as launches:
            launches.write(f"{{os.getpid()}}\\n")
        trigger = Path({json.dumps(worker_trigger.as_posix())})
        held = Path({json.dumps(worker_held.as_posix())})
        if not trigger.exists():
            trigger.touch()
            deadline = time.monotonic() + 30
            while not held.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
    print('Child output was replaced.', flush=True)
    builtins.print = lambda *args, **kwargs: None
    if {git_error!r}:
        import subprocess
        run_git = subprocess.run
        def reject_git(command, *args, **kwargs):
            if isinstance(command, list) and Path(command[0]).stem == "git" and (
                command[1:] == ["fetch", "-q", "origin", "main"] and {case != "cleanup_refused"!r}
                or command[1] == "push" and command[-2:] == ["--delete", {BRANCH!r}]
                and {case == "cleanup_refused"!r}
            ):
                return subprocess.CompletedProcess(command, 1, b"", {git_error.encode()!r})
            return run_git(command, *args, **kwargs)
        subprocess.run = reject_git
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
    monkeypatch.setenv("FORGE_RUNNER_PASS", "3600" if case == "worker_busy" else "0.5")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0.1")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    try:
        assert land.repo.forge("lanes").returncode == 0

        def notices():
            return "\n".join(" ".join(notice) for notice in _notices(notice_log))

        if case == "wait":
            _wait_for(lambda: "https://github.com/" in notices(), timeout=45)
            assert not merged_marker.exists()
            _human_merge(land, tmp_path, BRANCH)
        if case == "worker_busy":
            _wait_for(lambda: worker_held.exists() and "Child output was replaced." in _runner_log(land),
                      timeout=45, detail=lambda: _runner_log(land))
            # Force fresh runner passes while the holder still keeps ITEM's worker lock.
            probe = land.repo.forge("fix", "start", "Other work", "--done", "Other work merges",
                                    "--slug", probe_item)
            assert probe.returncode == 0, probe.stdout + probe.stderr
            probe_record = probe_tree / f".factory/fixes/{probe_item}.json"
            probe_record.write_text(json.dumps({**json.loads(probe_record.read_text("utf-8")), "scope": [f"{probe_item}.txt"]}), "utf-8")
            _wait_for(lambda: probe_merged.exists() and not probe_tree.exists(),
                      timeout=90, detail=lambda: _runner_log(land))
            assert holder is not None and holder.poll() is None
            assert len(worker_launches.read_text(encoding="utf-8").splitlines()) == 1, _runner_log(land)
            assert not _runner_exited(tmp_path), _runner_log(land)
            assert not notices(), notices()
            worker_release.touch()
            assert holder.wait(timeout=15) == 0
        if waits_for_base:
            pr = land.repo.bin / f"pr-fix-{ITEM}.json"
            _wait_for(pr.is_file, timeout=90, detail=lambda: _runner_log(land))
        if case == "dropped_dependency":
            # Wait for the runner's turn on BASE to stop so it does not push mid-drop.
            _wait_for(lambda: f"[stop {BASE} " in _runner_log(land),
                      timeout=90, detail=lambda: _runner_log(land))
            with monkeypatch.context() as without_runner:
                without_runner.setenv("FORGE_NO_RUNNER", "1")
                dropped = land.repo.forge("fix", "drop", BASE, "--because", "The base is no longer needed",
                                          cwd=teammate)
            assert dropped.returncode == 0, dropped.stdout + dropped.stderr
        _wait_for(lambda: _runner_exited(tmp_path),
                  timeout=30 if waits_for_base else 90,
                  detail=lambda: _runner_log(land))
    finally:
        if holder is not None:
            worker_trigger.touch()
            worker_release.touch()
            if holder.poll() is None:
                try:
                    holder.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    holder.terminate()
                    holder.wait(timeout=10)
            assert holder.poll() is not None
    log = _runner_log(land)
    assert "Child output was replaced." in log
    assert merged_marker.exists() == (case in {"wait", "merged", "cleanup", "dirty_cleanup", "cleanup_refused", "worker_busy"})
    assert tree.exists() == (case not in {"wait", "merged", "cleanup", "dirty_cleanup", "worker_busy"})
    summary = [notice for notice in _notices(notice_log) if "Forge runner done" in " ".join(notice)]
    count = 2 if case == "worker_busy" else 1 if case in {"wait", "merged"} else 0
    if os.name != "nt":  # Windows has item notices only.
        assert any(f"{count} merged." in " ".join(notice) for notice in summary), log
    if case == "worker_busy":
        assert "needs you" not in notices().lower(), notices()
        assert "already running" not in notices().lower(), notices()
        assert len(worker_launches.read_text(encoding="utf-8").splitlines()) == 2, log
        assert log.count("Child output was replaced.") == 2, log
    if case == "owner":
        assert "The worker stopped with exit code 3" in notices()
        assert log.count("Child output was replaced.") == 1
    if case == "missing":
        assert (tmp_path / "earlier-result.json").is_file()
        assert log.count("Child output was replaced.") == 3
    if case == "dirty_cleanup":
        copies = list((land.repo.path / ".git" / "forge" / "recovery" / ITEM).glob("saved-*"))
        assert len(copies) == 1
        land.repo.git("fetch", "-q", str(copies[0] / "snapshot.bundle"), "refs/recovery/worktree")
        assert land.repo.git("show", "FETCH_HEAD:local.txt") == "Keep my local edits"
    if case in {"open_merge", "stopped_dependency"}:
        assert "The merge is still open" in notices(), log
    if case in {"git_network", "git_refusal"}:
        assert git_error in notices(), log
    if case in {"open_merge", "git_refusal"}:
        assert log.count("Child output was replaced.") == 1
    if case == "git_network":
        assert log.count("Child output was replaced.") == 3
    if case == "cleanup_refused":
        assert f"Forge could not delete the remote branch for {ITEM}." in notices(), log
