"""Exercise event-driven SSH relay and demand-only remote capacity admission.

Test audit:
1. Protects that production `forge work` and `forge read` rounds stream output before exit,
   drain trailing bytes, complete for a 0-byte silent child, and keep the idle relay quiet
   without periodic wakeups (after verifying initial relay activity); that demand-only SSH
   capacity subscriptions record their initial queue read via `io.open`/`os.open` and then do
   not repeatedly read the remote run list under sustained load pressure; that outstanding
   remote slot reservations stay accounted for across successive queue updates until reflected
   remotely or cancelled so N openings admit at most N waiters while keeping others eligible for
   either host; that native fallback preserves the winning local slot in place; and that
   ineligible work, cancellation, and disconnects leave no subscriptions behind.
2. Credible regressions: periodic relay wakeups (sleep, WNOHANG, or timed EventWaiter waits),
   missed silent child exit or trailing output, repeated remote queue reads under sustained load
   via any file open path, over-admitting waiters across successive remote openings before a
   preparing build registers remotely, releasing a newly won local slot during native fallback,
   subscribing for ineligible work, or leaking remote capacity watchers.
3. Closest existing test: `tests/test_ssh_round_lanes.py::test_4_remote_run_names_the_host_keeps_a_laptop_slot_free_and_stops`.
   New test (`new`): existing lane tests never queue multiple builds behind full local and remote
   hosts, never verify idle relay quietness or silent-child completion, never test sustained
   remote load pressure or successive remote openings during prepare, and never exercise native
   handoff from a queued SSH wait.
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


def _read_lines(log: Path) -> list[str]:
    return log.read_text(encoding="utf-8").splitlines() if log.exists() else []


def _assert_quiet(log: Path, *, seconds: float = 1.3, timeout: float = 10.0,
                  require, filter_fn=None) -> list[str]:
    """First prove `log` observed expected activity (`require`), then confirm it stays flat."""
    _wait_until(lambda: require(_read_lines(log)), timeout=timeout,
                message=lambda: f"{log.name} never observed expected initial activity: {_read_lines(log)}")

    def _matching() -> list[str]:
        lines = _read_lines(log)
        return [line for line in lines if filter_fn(line)] if filter_fn else lines

    deadline = time.monotonic() + timeout
    last = len(_matching())
    quiet_since = time.monotonic()
    while time.monotonic() < deadline:
        current = len(_matching())
        if current != last:
            last = current
            quiet_since = time.monotonic()
        elif time.monotonic() - quiet_since >= seconds:
            return _matching()
        time.sleep(0.05)
    raise AssertionError(f"{log.name} kept growing during idle window ({_matching()})")


def _live_capacity_watchers(host) -> list[tuple[int, str]]:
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
            live.append((int(parts[0]), parts[2]))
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
    # Completed cold-read run directory is cleaned up after the relay records zero output and .done == "0".
    assert list((clone.parent / "runs").iterdir()) == []
    # Confirm relay activity was observed for the silent read too, with blocking waitpid and no sleeps.
    silent_events = _read_lines(relay_log)
    assert any(line.endswith(":output_bytes:0") for line in silent_events), silent_events
    assert any(line.endswith(":done:0") for line in silent_events), silent_events
    assert any(line.endswith(":waitpid:0") for line in silent_events), silent_events
    assert not any(":sleep:" in line or f":waitpid:{os.WNOHANG}" in line for line in silent_events)

    fixes = [
        "local-hold", "queued-remote", "remote-two", "slot-1", "slot-2", "slot-3",
        "dirty-work", "cancel-work", "disconnect-work", "native-wait", "behind-native",
    ]
    for name in fixes:
        started = repo.forge("fix", "start", name.replace("-", " ").title(), "--done", f"Finish {name}")
        assert started.returncode == 0, started.stdout + started.stderr
        tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
        record = tree / f".factory/fixes/{name}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{name}.txt"]}), "utf-8")
        repo.git("commit", "-qam", f"Record {name} scope", cwd=tree)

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

    session: Session | None = None
    try:
        # 2. Production relay streaming before exit, verified initial activity + idle quietness, and drain.
        relay_log.unlink(missing_ok=True)
        before_all = len(host.calls())
        remote_gate = host.home / "gate-remote-1"
        remote_log = repo.path.parent / "remote-1.log"
        remote_proc = start_work("BOARD/PAGE", remote_gate, remote_log)
        _wait_until(lambda: "$ true (completed)" in remote_log.read_text("utf-8") or remote_proc.poll() is not None,
                    message=lambda: remote_log.read_text("utf-8"))
        assert remote_proc.poll() is None
        assert "Codex ended the turn: completed" not in remote_log.read_text("utf-8")
        relay_events = _assert_quiet(
            relay_log, seconds=1.2,
            require=lambda lines: (any(line.endswith(":check_done") for line in lines)
                                   and any(line.endswith(":waitpid:0") for line in lines)),
        )
        assert not any(":sleep:" in line or f":waitpid:{os.WNOHANG}" in line for line in relay_events)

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

        # 3. Sustained high load: prove watcher's initial queue read is observed, then stays quiet.
        host.forge(load=8.0, cores=2)
        before_qremote = len(host.calls())
        qremote_gate = host.home / "gate-qremote"
        qremote_log = repo.path.parent / "qremote.log"
        qremote = start_work("queued-remote", qremote_gate, qremote_log)
        _wait_until(lambda: any(e["item"] == "queued-remote" and e["waiting"] for e in lanes_entries())
                    and len(_live_capacity_watchers(host)) == 1,
                    message=lambda: qremote_log.read_text("utf-8"))
        assert count_calls(before_qremote) == (1, 1)
        watcher_pid = str(_live_capacity_watchers(host)[0][0])
        _assert_quiet(queue_log, seconds=1.5,
                      require=lambda lines: watcher_pid in lines,
                      filter_fn=lambda line: line == watcher_pid)

        # Release remote slot while load stays high: watcher reads once on queue change, then stays quiet.
        reads_before_release = sum(line == watcher_pid for line in _read_lines(queue_log))
        remote_gate.touch()
        remote_proc.wait(timeout=30)
        assert remote_proc.returncode == 0, remote_log.read_text("utf-8")
        assert "Codex ended the turn: completed" in remote_log.read_text("utf-8")
        _assert_quiet(queue_log, seconds=1.5,
                      require=lambda lines: sum(line == watcher_pid for line in lines) > reads_before_release,
                      filter_fn=lambda line: line == watcher_pid)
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

        # 4. Two remote slots open in succession while the first admitted build is still preparing:
        #    3 queued waiters must admit ONLY 2 to devbox, leaving the 3rd queued to win the laptop.
        host.forge(load=0.0, cores=4)
        remote2_gate = host.home / "gate-remote-2"
        remote2_log = repo.path.parent / "remote-2.log"
        remote2 = start_work("remote-two", remote2_gate, remote2_log)
        _wait_until(lambda: "$ true (completed)" in remote2_log.read_text("utf-8") or remote2.poll() is not None,
                    message=lambda: remote2_log.read_text("utf-8"))
        assert remote2.poll() is None

        before_three = len(host.calls())
        s1_gate, s2_gate, s3_gate = (host.home / "gate-s1", host.home / "gate-s2", repo.path.parent / "gate-s3")
        s1_log, s2_log, s3_log = (repo.path.parent / "s1.log", repo.path.parent / "s2.log", repo.path.parent / "s3.log")
        s1 = start_work("slot-1", s1_gate, s1_log)
        _wait_until(lambda: any(e["item"] == "slot-1" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_three)[1] == 1, message=lambda: s1_log.read_text("utf-8"))
        s2 = start_work("slot-2", s2_gate, s2_log)
        _wait_until(lambda: any(e["item"] == "slot-2" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_three)[1] == 2, message=lambda: s2_log.read_text("utf-8"))
        s3 = start_work("slot-3", s3_gate, s3_log)
        _wait_until(lambda: any(e["item"] == "slot-3" and e["waiting"] for e in lanes_entries())
                    and count_calls(before_three)[1] == 3, message=lambda: s3_log.read_text("utf-8"))
        assert count_calls(before_three) == (3, 3)

        # Hold prepare transfer so slot-1 has NOT registered on devbox when slot 2 opens.
        host.hold("input.bundle", True)
        qremote_gate.touch()
        qremote.wait(timeout=30)
        assert qremote.returncode == 0, qremote_log.read_text("utf-8")
        _wait_until(lambda: any(e["item"] == "slot-1" and e.get("host") == "devbox" and not e["waiting"]
                                for e in lanes_entries()),
                    message=lambda: s1_log.read_text("utf-8"))
        assert all(e["waiting"] and not e.get("host")
                   for e in lanes_entries() if e["item"] in ("slot-2", "slot-3"))

        # Free the 2nd remote slot while slot-1 is still held in prepare -> devbox advertises 2 free slots,
        # but slot-1's unreflected reservation must still be counted so ONLY slot-2 claims the 2nd place.
        remote2_gate.touch()
        remote2.wait(timeout=30)
        assert remote2.returncode == 0, remote2_log.read_text("utf-8")
        _wait_until(lambda: any(e["item"] == "slot-2" and e.get("host") == "devbox" and not e["waiting"]
                                for e in lanes_entries()),
                    message=lambda: s2_log.read_text("utf-8"))
        # Release prepare so slot-1 and slot-2 register on devbox; slot-3 must stay queued locally.
        host.hold("input.bundle", False)
        _wait_until(lambda: "$ true (completed)" in s1_log.read_text("utf-8")
                    and "$ true (completed)" in s2_log.read_text("utf-8"),
                    message=lambda: s1_log.read_text("utf-8") + "\n---\n" + s2_log.read_text("utf-8"))
        s3_row, = [e for e in lanes_entries() if e["item"] == "slot-3"]
        assert s3_row["waiting"] and not s3_row.get("host")

        # Free laptop while slot-1 and slot-2 occupy both devbox places: slot-3 wins locally once.
        local_before_s3 = len([c for c in _stub(local_log) if "pid" in c])
        local_gate.touch()
        local_proc.wait(timeout=30)
        assert local_proc.returncode == 0, local_hold_log.read_text("utf-8")
        _wait_until(lambda: "$ true (completed)" in s3_log.read_text("utf-8") or s3.poll() is not None,
                    message=lambda: s3_log.read_text("utf-8"))
        assert s3.poll() is None and s1.poll() is None and s2.poll() is None
        assert "Forge will build on this laptop because devbox is busy." in s3_log.read_text("utf-8")
        assert count_calls(before_three) == (3, 3)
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

        s3_gate.touch()
        s3.wait(timeout=30)
        assert s3.returncode == 0, s3_log.read_text("utf-8")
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

        s1_gate.touch()
        s2_gate.touch()
        s1.wait(timeout=30)
        s2.wait(timeout=30)
        assert s1.returncode == 0, s1_log.read_text("utf-8")
        assert s2.returncode == 0, s2_log.read_text("utf-8")
        assert sum("nohup" in call for call in host.calls()[before_all:]) == 5
        assert len([c for c in _stub(local_log) if "pid" in c]) == local_before_s3 + 2
        assert not _live_capacity_watchers(host)
    finally:
        host.hold("input.bundle", False)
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
