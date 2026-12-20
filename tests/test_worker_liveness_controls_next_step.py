"""Real commands recover abandoned starts while keeping live workers visible.

Test-audit: existing timing tests do not cover missing locks or reused pids.
Actual OS identities decide liveness; there is no production test seam.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_board_status_and_times import OLD, _board, _fix, _records, _row, client  # noqa: F401

pytestmark = pytest.mark.platform

STORY = "FIX-STALE-WORKER-RUNNING"


def live_identity(pid=None):
    """Observe a process independently of Forge's identity reader."""
    pid = os.getpid() if pid is None else pid
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
        handle = kernel.OpenProcess(0x1000, False, pid)
        assert handle
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            assert kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
            started = str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    else:
        result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
            env={**os.environ, "TZ": "UTC", "LC_ALL": "C", "LANG": "C"},
            check=True, capture_output=True, text=True)
        started = "UTC " + " ".join(result.stdout.split())
    return {"pid": pid, "started": started, "command": sys.executable}


def record_live_lane(repo, item, kind, process, forge_process, *, round_number, started_at):
    """Put an observed process in the machine queue for a real board command to read."""
    root = repo.path.resolve().as_posix()
    entry = {"id": f"live-{kind}-{item}", "kind": kind,
             "repo_root": root,
             "checkout_root": root, "repo_name": repo.path.name,
             "item": item, "title": item, "model": None, "effort": None,
             "joined_at": started_at, "started_at": started_at, "process": process,
             "forge": forge_process, "agent": process, "round": round_number,
             "output_path": None, "progress": None, "free": kind == "read",
             "admitted": True}
    if kind == "test":
        entry["processes"] = 1
    queue = Path(os.environ["APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"]) / "forge/agent-runs.json"
    queue.parent.mkdir(parents=True, exist_ok=True)
    try:
        runs = json.loads(queue.read_text("utf-8"))
    except FileNotFoundError:
        runs = []
    runs.append(entry)
    queue.write_text(json.dumps(runs), encoding="utf-8")


@pytest.mark.parametrize("client,evidence", [
    ("new", evidence) for evidence in
    ("missing lock", "dead lock", "reused lock", "dead process", "reused process",
     "other round process", "live process", "live lock")
], indirect=["client"])
def test_2_unfinished_worker_waits_only_while_a_process_or_lock_is_live(
        client, tmp_path, evidence):
    _fix(client, status="working", round=2)
    folder = _records(client, "events.jsonl", [{"event": "run start", "id": "unfinished-work",
        "item": "correct-state", "kind": "work", "round": 2, "at": OLD}])
    identity = live_identity()
    if evidence.startswith("dead"):
        exited = subprocess.Popen([sys.executable, "-c", "pass"])
        try:
            exited.wait(timeout=10)
        finally:
            if exited.poll() is None:
                exited.kill()
                exited.wait(timeout=10)
        identity = {**identity, "pid": exited.pid}
    elif evidence.startswith("reused"):
        identity = {**identity, "started": "UTC Thu Jan 01 00:00:00 1970"}
    if evidence.endswith("lock") and evidence != "missing lock":
        locks = folder / "threads/fix"
        locks.mkdir(parents=True, exist_ok=True)
        (locks / "correct-state.lock").write_text(json.dumps(identity), "utf-8")
    elif evidence.endswith("process"):
        queue = Path(os.environ["APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"]) / "forge/agent-runs.json"
        queue.parent.mkdir(parents=True, exist_ok=True)
        queue.write_text(json.dumps([{"id": "unfinished-worker", "kind": "work",
            "round": 1 if evidence == "other round process" else 2,
            "repo_root": client.path.resolve().as_posix(), "checkout_root": client.path.resolve().as_posix(),
            "repo_name": client.path.name, "item": "correct-state", "title": "Correct the state",
            "process": identity, "forge": identity, "agent": None, "joined_at": OLD,
            "started_at": OLD, "model": None, "effort": None, "output_path": None,
            "progress": None, "free": False}]), "utf-8")
    alive = evidence.startswith("live")
    data, text, _ = _board(client, tmp_path)
    row = _row(data, "correct-state")
    assert (row["worker"] is not None) == alive
    assert row["activity"]["status"] == ("running" if alive else "idle")
    assert ("Worker running" in text) == alive
    assert row["next"]["command"] == (None if alive else "forge work correct-state")
    if not alive:
        assert "stopped" in row["next"]["line"].lower()
        assert not any(stage["status"] == "running" for stage in row["stages"])
    next_json = client.forge("board", "--json")
    assert next_json.returncode == 0, next_json.stderr
    following = _row(json.loads(next_json.stdout), "correct-state")
    assert following["worker"] == row["worker"]
    assert following["next"] == row["next"]
    next_text = client.forge("next")
    assert next_text.returncode == 0, next_text.stderr
    # The board names the title; text next names the fix. Both report its liveness.
    expected = ("A worker is building The fix correct-state." if alive
                else "The fix correct-state's worker has stopped.")
    assert expected in next_text.stdout
    if not alive:
        assert "Next: forge work correct-state" in next_text.stdout
