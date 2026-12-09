"""A killed test command and a killed waiter leave only verified item time."""
import subprocess
import sys
import time
from datetime import datetime, timedelta

from test_close import env  # noqa: F401
from test_close_test_runs_wait_in_line import _running, _with_test_command
from test_item_time_history import records, row

STORY = "FIX-A-KILLED-OR-CRASHED-PROCESS-CAN-LEAVE-A"


def test_1_killed_run_ends_once_and_unverified_run_and_queue_time_stay_unmeasured(env, monkeypatch):
    # The existing killed-waiter test checks queue order. This checks the persisted end
    # and the board's reported time with real processes and no production test seam.
    log = _with_test_command(env)
    processes = []
    try:
        for item in ("active", "queued"):
            _, checkout = env.start(item, f"fix/{item}", f".factory/fixes/{item}.json",
                                    {"kind": "fix", "why": item, "done_when": "Run tests"},
                                    {f"{item}.py": "x = 1\n"})
            processes.append(subprocess.Popen([sys.executable, str(env.repo.bin / "forge"), "test"],
                                              cwd=checkout, stdin=subprocess.DEVNULL,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            if item == "active":
                _running(env, log, "start fix-active")
        deadline = time.monotonic() + 30
        while True:
            events = records(env.repo, "events.jsonl")
            joined = next((e for e in events if e["item"] == "queued"
                           and e["event"] == "lane joined"), None)
            if joined:
                break
            assert time.monotonic() < deadline and processes[1].poll() is None
            time.sleep(0.05)
        later = datetime.fromisoformat(joined["at"]) + timedelta(minutes=2)
        monkeypatch.setenv("FORGE_NOW", later.isoformat())
        assert row(env.repo, "queued")["time_breakdown"]["waiting_in_line"] >= 120
        for process in reversed(processes):
            process.kill()
            process.wait(timeout=30)
        active = row(env.repo, "active")
        queued = row(env.repo, "queued")
        events = records(env.repo, "events.jsonl")
        started = next(e for e in events if e["item"] == "active"
                       and e["event"] == "run start" and e["kind"] == "test")
        ends = [e for e in events if e["event"] == "run end" and e.get("run_id") == started["id"]]
        assert len(ends) == 1
        assert (active["time_breakdown"]["own_tests"] or 0) < 120
        assert (queued["time_breakdown"]["waiting_in_line"] or 0) < 120
        assert active["unknown_seconds"] >= 120
        assert queued["unknown_seconds"] >= 120
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.kill()
            process.wait(timeout=30)
        (env.tmp / "release-fix-active").touch()
        if log.exists():
            _running(env, log, "start fix-active", "end")
