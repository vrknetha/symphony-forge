"""Exercise event-driven SSH relay and demand-only remote capacity admission.

Test audit:
1. Protects that the SSH relay streams output before exit, drains trailing bytes and reports
   completion for a silent child without WNOHANG/sleep polling; and that `forge work` subscribes
   for remote capacity only while eligible work waits on a full laptop, starts once on whichever
   host opens first, cancels the subscription on local admission, stop or disconnect, and avoids
   repeated `forge lanes --json` probes.
2. Credible regressions: reintroducing 100 ms polling in RELAY, missing silent child exit or
   trailing bytes, converting a busy remote host into a permanent local fallback before queuing,
   starting duplicate runs, polling `forge lanes --json`, subscribing for ineligible work, or
   leaking remote capacity watcher processes after admission/stop/disconnect.
3. Closest existing test: `tests/test_ssh_round_lanes.py::test_4_remote_run_names_the_host_keeps_a_laptop_slot_free_and_stops`.
   New test (`new`): existing lane tests only run when local capacity is free and never queue
   eligible work with both hosts full or test silent-child relay completion.
4. No production seam is needed; tests run `forge work`, `forge stop`, `forge lanes` and `ssh`
   against `tests/ssh_host.py`.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from test_ssh_build_round import _stub, _task

pytestmark = [pytest.mark.platform,
              pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")]

STORY = "FORGE-RUNNER-EVENTS-1"
ROOT = Path(__file__).resolve().parents[1]


def _wait_until(predicate, timeout: float = 45.0, message: str = "condition timed out") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    assert predicate(), message


def _live_capacity_watchers(host) -> list[str]:
    done = subprocess.run(["ps", "-ww", "-axo", "pid=,stat=,command="],
                          capture_output=True, text=True, timeout=10)
    assert done.returncode == 0, done.stderr
    marker = str(host.tool_dir)
    live = []
    for line in done.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3 or parts[1].startswith("Z"):
            continue
        if marker in parts[2] and "agent-runs.json" in parts[2]:
            live.append(parts[2])
    return live


def _relay_exercise(host) -> None:
    relay_source = (ROOT / "src/forge/box_ssh_rounds.py").read_text(encoding="utf-8")
    relay_block = relay_source.split("RELAY = ", 1)[1].split("CAPACITY = ", 1)[0]
    assert "WNOHANG" not in relay_block and "time.sleep" not in relay_block
    python = host.tool_dir / "symphony-forge/bin/python"
    for silent in (True, False):
        run = host.home / ("relay-silent" if silent else "relay-stream")
        run.mkdir(parents=True, exist_ok=True)
        gate = run / "go"
        child_code = (
            f"import sys, time; from pathlib import Path\n"
            f"run, gate = Path({str(run)!r}), Path({str(gate)!r})\n"
            + ("" if silent else "sys.stdout.write('before-exit\\n'); sys.stdout.flush()\n")
            + "while not gate.exists(): time.sleep(0.02)\n"
            + ("" if silent else "sys.stdout.write('last-bytes'); sys.stdout.flush()\n")
            + "(run / 'done.tmp').write_text('0')\n"
            + "(run / 'done.tmp').replace(run / '.done')\n"
        )
        run_relay = "import sys; from forge.box_ssh_rounds import RELAY; exec(RELAY, {'__name__': '__main__'})"
        script = (
            f"set -e\n"
            f"python={shlex.quote(str(python))}\n"
            f"run={shlex.quote(str(run))}\n"
            f": > \"$run/output.log\"\n"
            f"nohup \"$python\" -I -c {shlex.quote(child_code)} </dev/null >>\"$run/output.log\" 2>&1 &\n"
            f"exec \"$python\" -I -c {shlex.quote(run_relay)} \"$run\" \"$!\"\n"
        )
        proc = subprocess.Popen(
            ["ssh", host.name, script],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        )
        seen: list[str] = []

        def _collect() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                seen.append(line)

        reader = threading.Thread(target=_collect, daemon=True)
        reader.start()
        try:
            if not silent:
                _wait_until(lambda: "before-exit\n" in "".join(seen), 15.0,
                            f"relay did not stream output before exit: {seen}")
                assert proc.poll() is None, "relay ended before gate was released"
            else:
                _wait_until(lambda: (run / "output.log").exists(), 10.0)
            gate.touch()
            assert proc.wait(timeout=15.0) == 0, "".join(seen)
            reader.join(timeout=5.0)
        finally:
            gate.touch()
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5.0)
            reader.join(timeout=5.0)
        joined = "".join(seen)
        if silent:
            assert joined == "", joined
        else:
            assert "before-exit\n" in joined and joined.endswith("last-bytes"), repr(joined)


def test_3_remote_slot_and_round_wake_waiters(repo, gh, monkeypatch, sdk_data):
    host, _, _, local_log = _task(repo, monkeypatch, sdk_data, codex_fast="off")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "true")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    shim = repo.bin / "forge"
    shim.write_text(shim.read_text(encoding="utf-8").replace(
        "from forge.cli import main",
        "os.cpu_count = os.process_cpu_count = lambda: 2\nfrom forge.cli import main",
    ), encoding="utf-8")
    host.forge(cores=2)
    _relay_exercise(host)

    fixes = ["local-hold", "queued-remote", "queued-local", "dirty-work", "cancel-work", "disconnect-work"]
    for name in fixes:
        started = repo.forge("fix", "start", name.replace("-", " ").title(), "--done", f"Finish {name}")
        assert started.returncode == 0, started.stdout + started.stderr

    gates: list[Path] = []
    processes: list[subprocess.Popen[str]] = []

    def start_work(target: str, gate: Path, log: Path) -> subprocess.Popen[str]:
        gates.append(gate)
        with log.open("w", encoding="utf-8") as out:
            proc = subprocess.Popen(
                [sys.executable, str(repo.bin / "forge"), "work", target],
                cwd=repo.path, env={**os.environ, "STUB_CODEX_WAIT_FOR": str(gate)},
                stdout=out, stderr=subprocess.STDOUT, text=True,
            )
        processes.append(proc)
        return proc

    def lanes_entries() -> list[dict]:
        return json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]

    def count_calls(since: int) -> tuple[int, int]:
        added = host.calls()[since:]
        lanes_calls = sum("forge lanes --json" in call for call in added)
        cap_calls = sum("agent-runs.json" in call for call in added)
        return lanes_calls, cap_calls

    try:
        # 1. Fill remote slot with BOARD/PAGE, then verify immediate local fallback (no subscription).
        before_all = len(host.calls())
        remote_gate = host.home / "gate-remote-1"
        remote_log = repo.path.parent / "remote-1.log"
        remote_proc = start_work("BOARD/PAGE", remote_gate, remote_log)
        _wait_until(lambda: "$ true (completed)" in remote_log.read_text("utf-8") or remote_proc.poll() is not None,
                    message=remote_log.read_text("utf-8"))
        assert remote_proc.poll() is None

        before_local = len(host.calls())
        local_gate = repo.path.parent / "gate-local-1"
        local_hold_log = repo.path.parent / "local-hold.log"
        local_proc = start_work("local-hold", local_gate, local_hold_log)
        _wait_until(lambda: "$ true (completed)" in local_hold_log.read_text("utf-8") or local_proc.poll() is not None,
                    message=local_hold_log.read_text("utf-8"))
        assert local_proc.poll() is None
        assert "Forge will build on this laptop because devbox is busy." in local_hold_log.read_text("utf-8")
        assert count_calls(before_local) == (1, 0)

        # 2. Both hosts full: queue eligible work, free remote first -> starts on devbox once.
        before_qremote = len(host.calls())
        qremote_gate = host.home / "gate-qremote"
        qremote_log = repo.path.parent / "qremote.log"
        qremote = start_work("queued-remote", qremote_gate, qremote_log)
        _wait_until(lambda: any(e["item"] == "queued-remote" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_qremote)[1] == 1,
                    message=qremote_log.read_text("utf-8"))
        assert count_calls(before_qremote) == (1, 1)

        remote_gate.touch()
        remote_proc.wait(timeout=30)
        assert remote_proc.returncode == 0, remote_log.read_text("utf-8")

        _wait_until(lambda: "$ true (completed)" in qremote_log.read_text("utf-8") or qremote.poll() is not None,
                    message=qremote_log.read_text("utf-8"))
        assert qremote.poll() is None and local_proc.poll() is None
        entries = lanes_entries()
        row, = [e for e in entries if e["item"] == "queued-remote"]
        assert row.get("host") == "devbox" and row["free"] and not row["waiting"]
        assert count_calls(before_qremote) == (1, 1)
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after remote admission")

        # 3. Both hosts full again (queued-remote on devbox, local-hold on laptop):
        #    3a. Ineligible work (dirty checkout) must not subscribe.
        dirty_tree = repo.path.parent / f"{repo.path.name}-fix-dirty-work"
        (dirty_tree / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        before_dirty = len(host.calls())
        dirty_log = repo.path.parent / "dirty.log"
        dirty_proc = start_work("dirty-work", repo.path.parent / "gate-dirty", dirty_log)
        _wait_until(lambda: any(e["item"] == "dirty-work" and e["waiting"] for e in lanes_entries()),
                    message=dirty_log.read_text("utf-8"))
        assert count_calls(before_dirty) == (0, 0)
        assert repo.forge("stop", "dirty-work").returncode == 0
        dirty_proc.wait(timeout=20)

        #    3b. Cancelled eligible waiter cancels its subscription cleanly.
        before_cancel = len(host.calls())
        cancel_log = repo.path.parent / "cancel.log"
        cancel_proc = start_work("cancel-work", host.home / "gate-cancel", cancel_log)
        _wait_until(lambda: any(e["item"] == "cancel-work" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_cancel)[1] == 1,
                    message=cancel_log.read_text("utf-8"))
        assert repo.forge("stop", "cancel-work").returncode == 0
        cancel_proc.wait(timeout=20)
        assert cancel_proc.returncode == 1
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after stop")

        #    3c. Local capacity wins: cancel subscription and run locally once.
        before_qlocal = len(host.calls())
        local_before_count = len([c for c in _stub(local_log) if "pid" in c])
        qlocal_gate = repo.path.parent / "gate-qlocal"
        qlocal_log = repo.path.parent / "qlocal.log"
        qlocal = start_work("queued-local", qlocal_gate, qlocal_log)
        _wait_until(lambda: any(e["item"] == "queued-local" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_qlocal)[1] == 1,
                    message=qlocal_log.read_text("utf-8"))
        assert count_calls(before_qlocal) == (1, 1)

        local_gate.touch()
        local_proc.wait(timeout=30)
        assert local_proc.returncode == 0, local_hold_log.read_text("utf-8")

        _wait_until(lambda: "$ true (completed)" in qlocal_log.read_text("utf-8") or qlocal.poll() is not None,
                    message=qlocal_log.read_text("utf-8"))
        assert qlocal.poll() is None and qremote.poll() is None
        assert "Forge will build on this laptop because devbox is busy." in qlocal_log.read_text("utf-8")
        assert count_calls(before_qlocal) == (1, 1)
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after local admission")

        # 4. Disconnected capacity stream does not reconnect and still falls back locally.
        host.fail("agent-runs.json")
        before_disc = len(host.calls())
        disc_gate = repo.path.parent / "gate-disc"
        disc_log = repo.path.parent / "disc.log"
        disc_proc = start_work("disconnect-work", disc_gate, disc_log)
        _wait_until(lambda: any(e["item"] == "disconnect-work" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_disc)[1] == 1,
                    message=disc_log.read_text("utf-8"))
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after disconnect")
        assert count_calls(before_disc) == (1, 1)

        qlocal_gate.touch()
        qlocal.wait(timeout=30)
        assert qlocal.returncode == 0, qlocal_log.read_text("utf-8")

        disc_gate.touch()
        disc_proc.wait(timeout=30)
        assert disc_proc.returncode == 0, disc_log.read_text("utf-8")
        assert "Forge will build on this laptop because devbox is busy." in disc_log.read_text("utf-8")
        assert count_calls(before_disc) == (1, 1)
        assert len([c for c in _stub(local_log) if "pid" in c]) == local_before_count + 2

        qremote_gate.touch()
        qremote.wait(timeout=30)
        assert qremote.returncode == 0, qremote_log.read_text("utf-8")
        assert sum("nohup" in call for call in host.calls()[before_all:]) == 2
        assert len([c for c in _stub(host.home / ".local/bin/codex-app-server.jsonl") if "pid" in c]) == 2
        assert not _live_capacity_watchers(host)
    finally:
        for gate in gates:
            gate.touch()
        for proc in processes:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
