"""Exercise event-driven SSH relay and demand-only remote capacity admission.

Test audit:
1. Protects that production `forge work` and `forge read` rounds stream output before exit,
   drain trailing bytes, complete for a 0-byte silent child, and keep the idle relay quiet
   without periodic wakeups; that demand-only SSH capacity subscriptions do not repeatedly read
   the remote run list under sustained load pressure; that one remote opening admits only one
   eligible waiter while keeping others eligible for either host; that native fallback preserves
   the winning local slot without yielding it to a queued build behind it; and that ineligible
   work, cancellation, and disconnects leave no subscriptions behind.
2. Credible regressions: periodic relay wakeups (sleep, WNOHANG, or timed EventWaiter waits),
   missed silent child exit or trailing output, repeated remote queue reads under sustained load,
   admitting multiple waiters for one remote slot, releasing a newly won local slot during native
   fallback, subscribing for ineligible work, or leaking remote capacity watchers.
3. Closest existing test: `tests/test_ssh_round_lanes.py::test_4_remote_run_names_the_host_keeps_a_laptop_slot_free_and_stops`.
   New test (`new`): existing lane tests never queue multiple builds behind full local and remote
   hosts, never check idle relay quietness or silent-child completion, never test sustained remote
   load pressure, and never exercise native handoff from a queued SSH wait.
4. No production seam is needed; tests run `forge work`, `forge read`, `forge stop`, and
   `forge lanes` against `tests/ssh_host.py` and `tests/test_tools_session_hold.Session`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_ssh_build_round import _stub, _task
from test_task import DOC, story
from test_tools_session_hold import Session

pytestmark = [pytest.mark.platform,
              pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")]

STORY = "FORGE-RUNNER-EVENTS-1"


def _wait_until(predicate, timeout: float = 45.0, message: str = "condition timed out") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    assert predicate(), message() if callable(message) else message


def _assert_quiet(log: Path, seconds: float = 1.3, timeout: float = 10.0) -> None:
    """Wait until `log` settles, then confirm no new lines arrive for `seconds`."""
    def _count() -> int:
        return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0

    deadline = time.monotonic() + timeout
    last = _count()
    quiet_since = time.monotonic()
    while time.monotonic() < deadline:
        current = _count()
        if current != last:
            last = current
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= seconds:
            return
        time.sleep(0.05)
    raise AssertionError(f"{log.name} kept growing during idle window ({_count()} lines)")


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


def test_3_remote_slot_and_round_wake_waiters(repo, gh, monkeypatch, sdk_data, tmp_path):
    host, clone, _, local_log = _task(repo, monkeypatch, sdk_data, codex_fast="off")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "true")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    shim = repo.bin / "forge"
    shim.write_text(shim.read_text(encoding="utf-8").replace(
        "from forge.cli import main",
        "os.cpu_count = os.process_cpu_count = lambda: 2\nfrom forge.cli import main",
    ), encoding="utf-8")
    host.forge(cores=2)
    relay_log = host.home / "relay-activity.log"
    queue_log = host.home / "queue-reads.log"
    host.trace_activity(relay_log, queue_log)

    # 1. Production silent-child completion: remote Claude cold read with zero output bytes.
    host.install_claude()
    claude_stub = host.home / ".local/bin/claude_agent_sdk/__init__.py"
    claude_stub.write_text(claude_stub.read_text("utf-8").replace(
        '    yield AssistantMessage([TextBlock("SDK worker output")], options.model)\n', ""), "utf-8")
    read_doc = (DOC.replace("tests/test_style.py` | none |", "tests/test_style.py` | PAGE |")
                .replace("tests/test_routes.py` | none |", "tests/test_routes.py` | API |"))
    story(repo, doc=read_doc, approved=None, key="SILENT")
    read_top = repo.path.parent / f"{repo.path.name}-story-SILENT"
    repo.git("worktree", "add", "-q", str(read_top), "story/SILENT")
    (repo.path / "forge.local.toml").write_text('reviews = "claude"\n', encoding="utf-8")
    with monkeypatch.context() as reading:
        reading.setenv("CODEX_THREAD_ID", "thr-silent-read")
        read_done = repo.forge("read", "SILENT", cwd=read_top)
    assert read_done.returncode == 0, read_done.stdout + read_done.stderr
    (repo.path / "forge.local.toml").unlink()
    silent_run, = list((clone.parent / "runs").iterdir())
    assert (silent_run / "output.log").stat().st_size == 0
    assert (silent_run / ".done").read_text(encoding="utf-8") == "0"

    fixes = [
        "local-hold", "queued-remote", "waiter-1", "waiter-2",
        "dirty-work", "cancel-work", "disconnect-work", "native-wait", "behind-native",
    ]
    for name in fixes:
        started = repo.forge("fix", "start", name.replace("-", " ").title(), "--done", f"Finish {name}")
        assert started.returncode == 0, started.stdout + started.stderr

    gates: list[Path] = []
    processes: list[subprocess.Popen[str]] = []

    def start_work(target: str, gate: Path, log: Path, *, env_extra: dict[str, str] | None = None,
                   cwd: Path | None = None) -> subprocess.Popen[str]:
        gates.append(gate)
        env = {**os.environ, "STUB_CODEX_WAIT_FOR": str(gate), **(env_extra or {})}
        with log.open("w", encoding="utf-8") as out:
            proc = subprocess.Popen(
                [sys.executable, str(repo.bin / "forge"), "work", target],
                cwd=cwd or repo.path, env=env, stdout=out, stderr=subprocess.STDOUT, text=True,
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

    session: Session | None = None
    try:
        # 2. Production relay streaming before exit, idle quietness (no periodic wakeups), and trailing drain.
        before_all = len(host.calls())
        remote_gate = host.home / "gate-remote-1"
        remote_log = repo.path.parent / "remote-1.log"
        remote_proc = start_work("BOARD/PAGE", remote_gate, remote_log)
        _wait_until(lambda: "$ true (completed)" in remote_log.read_text("utf-8") or remote_proc.poll() is not None,
                    message=lambda: remote_log.read_text("utf-8"))
        assert remote_proc.poll() is None
        assert "Codex ended the turn: completed" not in remote_log.read_text("utf-8")
        _assert_quiet(relay_log, seconds=1.2)
        assert "sleep:" not in relay_log.read_text("utf-8")

        # Immediate local fallback when remote is busy and laptop is free: zero capacity subscription.
        before_local = len(host.calls())
        local_gate = repo.path.parent / "gate-local-1"
        local_hold_log = repo.path.parent / "local-hold.log"
        local_proc = start_work("local-hold", local_gate, local_hold_log)
        _wait_until(lambda: "$ true (completed)" in local_hold_log.read_text("utf-8") or local_proc.poll() is not None,
                    message=lambda: local_hold_log.read_text("utf-8"))
        assert local_proc.poll() is None
        assert "Forge will build on this laptop because devbox is busy." in local_hold_log.read_text("utf-8")
        assert count_calls(before_local) == (1, 0)

        # 3. Sustained high load with unchanged occupied queue must not repeatedly read remote run list.
        host.forge(load=8.0, cores=2)
        before_qremote = len(host.calls())
        qremote_gate = host.home / "gate-qremote"
        qremote_log = repo.path.parent / "qremote.log"
        qremote = start_work("queued-remote", qremote_gate, qremote_log)
        _wait_until(lambda: any(e["item"] == "queued-remote" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_qremote)[1] == 1,
                    message=lambda: qremote_log.read_text("utf-8"))
        assert count_calls(before_qremote) == (1, 1)
        _assert_quiet(queue_log, seconds=1.5)

        # Release remote slot while load stays high: still blocked on load, still no repeated queue reads.
        remote_gate.touch()
        remote_proc.wait(timeout=30)
        assert remote_proc.returncode == 0, remote_log.read_text("utf-8")
        assert "Codex ended the turn: completed" in remote_log.read_text("utf-8")
        _assert_quiet(queue_log, seconds=1.5)
        assert any(e["item"] == "queued-remote" and e["waiting"] for e in lanes_entries())

        # Drop remote load -> queued-remote immediately wakes and starts on devbox once.
        host.forge(load=0.0, cores=2)
        _wait_until(lambda: "$ true (completed)" in qremote_log.read_text("utf-8") or qremote.poll() is not None,
                    message=lambda: qremote_log.read_text("utf-8"))
        assert qremote.poll() is None and local_proc.poll() is None
        row, = [e for e in lanes_entries() if e["item"] == "queued-remote"]
        assert row.get("host") == "devbox" and row["free"] and not row["waiting"]
        assert count_calls(before_qremote) == (1, 1)
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after remote admission")

        # 4. Two eligible waiters behind 1-slot remote + 1-slot laptop: one remote opening admits ONLY one.
        before_two = len(host.calls())
        w1_gate = host.home / "gate-w1"
        w2_gate = repo.path.parent / "gate-w2"
        w1_log = repo.path.parent / "w1.log"
        w2_log = repo.path.parent / "w2.log"
        w1 = start_work("waiter-1", w1_gate, w1_log)
        _wait_until(lambda: any(e["item"] == "waiter-1" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_two)[1] == 1,
                    message=lambda: w1_log.read_text("utf-8"))
        w2 = start_work("waiter-2", w2_gate, w2_log)
        _wait_until(lambda: any(e["item"] == "waiter-2" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_two)[1] == 2,
                    message=lambda: w2_log.read_text("utf-8"))
        assert count_calls(before_two) == (2, 2)

        # Free remote first: waiter-1 takes devbox; waiter-2 stays queued (not remotely admitted).
        qremote_gate.touch()
        qremote.wait(timeout=30)
        assert qremote.returncode == 0, qremote_log.read_text("utf-8")
        _wait_until(lambda: "$ true (completed)" in w1_log.read_text("utf-8") or w1.poll() is not None,
                    message=lambda: w1_log.read_text("utf-8"))
        entries = lanes_entries()
        w1_row, = [e for e in entries if e["item"] == "waiter-1"]
        w2_row, = [e for e in entries if e["item"] == "waiter-2"]
        assert w1_row.get("host") == "devbox" and not w1_row["waiting"]
        assert w2_row["waiting"] and not w2_row.get("host")

        # Now free laptop while waiter-1 still occupies devbox: waiter-2 immediately wins local slot!
        local_before_w2 = len([c for c in _stub(local_log) if "pid" in c])
        local_gate.touch()
        local_proc.wait(timeout=30)
        assert local_proc.returncode == 0, local_hold_log.read_text("utf-8")
        _wait_until(lambda: "$ true (completed)" in w2_log.read_text("utf-8") or w2.poll() is not None,
                    message=lambda: w2_log.read_text("utf-8"))
        assert w2.poll() is None and w1.poll() is None
        assert "Forge will build on this laptop because devbox is busy." in w2_log.read_text("utf-8")
        assert count_calls(before_two) == (2, 2)
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after local win")

        # 5. Ineligible work (dirty checkout) never subscribes; stop cancels eligible subscription cleanly.
        dirty_tree = repo.path.parent / f"{repo.path.name}-fix-dirty-work"
        (dirty_tree / "dirty.txt").write_text("uncommitted\n", encoding="utf-8")
        before_dirty = len(host.calls())
        dirty_log = repo.path.parent / "dirty.log"
        dirty_proc = start_work("dirty-work", repo.path.parent / "gate-dirty", dirty_log)
        _wait_until(lambda: any(e["item"] == "dirty-work" and e["waiting"] for e in lanes_entries()),
                    message=lambda: dirty_log.read_text("utf-8"))
        assert count_calls(before_dirty) == (0, 0)
        assert repo.forge("stop", "dirty-work").returncode == 0
        dirty_proc.wait(timeout=20)

        before_cancel = len(host.calls())
        cancel_log = repo.path.parent / "cancel.log"
        cancel_proc = start_work("cancel-work", host.home / "gate-cancel", cancel_log)
        _wait_until(lambda: any(e["item"] == "cancel-work" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_cancel)[1] == 1,
                    message=lambda: cancel_log.read_text("utf-8"))
        assert repo.forge("stop", "cancel-work").returncode == 0
        cancel_proc.wait(timeout=20)
        assert cancel_proc.returncode == 1
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after stop")

        # 6. Disconnected capacity stream does not reconnect and falls back locally.
        host.fail("agent-runs.json")
        before_disc = len(host.calls())
        disc_gate = repo.path.parent / "gate-disc"
        disc_log = repo.path.parent / "disc.log"
        disc_proc = start_work("disconnect-work", disc_gate, disc_log)
        _wait_until(lambda: any(e["item"] == "disconnect-work" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_disc)[1] == 1,
                    message=lambda: disc_log.read_text("utf-8"))
        _wait_until(lambda: not _live_capacity_watchers(host), 10.0, "capacity watcher leaked after disconnect")
        assert count_calls(before_disc) == (1, 1)

        w2_gate.touch()
        w2.wait(timeout=30)
        assert w2.returncode == 0, w2_log.read_text("utf-8")
        _wait_until(lambda: "$ true (completed)" in disc_log.read_text("utf-8") or disc_proc.poll() is not None,
                    message=lambda: disc_log.read_text("utf-8"))
        assert disc_proc.poll() is None

        # 7. Native fallback preserves the winning local slot ahead of a queued builder behind it.
        native_tree = repo.path.parent / f"{repo.path.name}-fix-native-wait"
        codex_home = Path(os.environ["CODEX_HOME"])
        with (codex_home / "config.toml").open("a", encoding="utf-8") as trusted:
            trusted.write(f'[projects.{json.dumps(str(native_tree))}]\ntrust_level = "trusted"\n')
        repo.write("forge.toml", (repo.path / "forge.toml").read_text("utf-8").replace(
            'codex_fast = "off"', 'codex_fast = "always"'))
        repo.git("commit", "-qam", "Enable native Codex fallback")
        repo.git("push", "-q", "origin", "main")
        # Advance native-wait and behind-native onto main so they stay clean and SSH-eligible.
        for slug in ("native-wait", "behind-native"):
            tree = repo.path.parent / f"{repo.path.name}-fix-{slug}"
            repo.git("merge", "-q", "--no-edit", "origin/main", cwd=tree)
        monkeypatch.setenv("CODEX_THREAD_ID", "thr-native-cap")
        session = Session(repo, tmp_path / "codex-session", "codex-session")
        native_future = session.start("work", "native-wait")
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        _wait_until(lambda: any(e["item"] == "native-wait" and e["waiting"] for e in lanes_entries())
                    or native_future.done(),
                    message="native-wait did not enter waiting queue")
        assert not native_future.done(), native_future.result()
        native_wait_id = next(e["id"] for e in lanes_entries() if e["item"] == "native-wait")

        behind_gate = repo.path.parent / "gate-behind"
        behind_log = repo.path.parent / "behind.log"
        behind_proc = start_work("behind-native", behind_gate, behind_log)
        _wait_until(lambda: any(e["item"] == "behind-native" and e["waiting"] for e in lanes_entries()),
                    message=lambda: behind_log.read_text("utf-8"))

        # Free laptop (disconnect-work): native-wait MUST keep the winning slot and hand out native,
        # while behind-native remains waiting (cannot steal the slot during native handoff).
        disc_gate.touch()
        disc_proc.wait(timeout=30)
        assert disc_proc.returncode == 0, disc_log.read_text("utf-8")
        native_done = native_future.result(timeout=30)
        assert native_done.returncode == 0 and "background fixer subagent of this session" in native_done.stdout, (
            native_done.stdout + native_done.stderr)
        entries = lanes_entries()
        native_row, = [e for e in entries if e["item"] == "native-wait"]
        behind_row, = [e for e in entries if e["item"] == "behind-native"]
        assert native_row["id"] == native_wait_id and native_row.get("native") and not native_row["waiting"]
        assert behind_row["waiting"]
        assert repo.forge("stop", "behind-native").returncode == 0
        behind_proc.wait(timeout=20)
        assert repo.forge("stop", "native-wait").returncode == 0

        w1_gate.touch()
        w1.wait(timeout=30)
        assert w1.returncode == 0, w1_log.read_text("utf-8")
        assert sum("nohup" in call for call in host.calls()[before_all:]) == 3
        assert len([c for c in _stub(local_log) if "pid" in c]) == local_before_w2 + 2
        assert not _live_capacity_watchers(host)
    finally:
        for gate in gates:
            gate.touch()
        if session is not None:
            session.close()
        for proc in processes:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
