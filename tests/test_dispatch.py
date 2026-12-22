"""Verify laptop, SSH, and per-host box capacity dispatch through real Forge commands.

Test audit:
1. Protects that exhausted laptop capacity (worker, load, memory) still starts an eligible SSH
   round, exhausted SSH capacity leaves local work and laptop fallback free, both-full waits
   re-evaluate SSH so freeing only SSH triggers one automatic remote start, the queue names
   waiting destinations and reasons, and two configured clones apply per-host limits across
   distinct hosts and jointly on a shared host.
2. Credible regressions: blocking SSH admission on laptop capacity, losing wait_destination or
   wait_reason in `forge next --queue` / `board --json`, stranding a both-full waiter on laptop
   fallback when SSH frees first, or over-admitting a shared SSH host across two clones.
3. Closest existing test: `tests/test_ssh_capacity.py::test_3_remote_slot_and_round_wake_waiters`.
   New test (`new`): existing tests do not verify queue destination/reason display, laptop load
   or memory limits alongside free SSH, or two configured clones on distinct vs shared SSH hosts.
4. No production seam is needed; tests run real Forge commands against `tests/ssh_host.py`.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import IDLE_MACHINE, ROOT
from ssh_host import machine as make_host
from test_codex_worker import _codex_repo
from test_ssh_build_round import _stub, _task

pytestmark = pytest.mark.platform
shell_guest = pytest.mark.skipif(os.name == "nt", reason="the test machine runs shell scripts")

STORY = "FORGE-DISPATCH-1"


def _wait_until(predicate, timeout: float = 45.0, message: str = "condition timed out") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    assert predicate(), message() if callable(message) else message


class _Runner:
    def __init__(self, repo, gh, pressure: Path) -> None:
        self.repo, self.gh, self.pressure = repo, gh, pressure
        self.gates: list[Path] = []
        self.procs: list[subprocess.Popen[str]] = []
        shim = repo.bin / "forge"
        shim.write_text(shim.read_text(encoding="utf-8").replace(
            "from forge.cli import main",
            "from pathlib import Path\nfrom forge import machine\n"
            f"_p = Path({json.dumps(pressure.as_posix())})\n"
            "os.cpu_count = os.process_cpu_count = lambda: 2\n"
            "machine.memory = lambda: dict(total_bytes=16_000_000_000, "
            "available_bytes=500_000_000 if (_p / 'memory').exists() else 8_000_000_000)\n"
            "os.getloadavg = lambda: ((8.0 if (_p / 'load').exists() else 0.0), 0.0, 0.0)\n"
            "from forge.cli import main",
        ), encoding="utf-8")

    def work(self, target: str, gate: Path, log: Path, cwd: Path | None = None) -> subprocess.Popen[str]:
        self.gates.append(gate)
        with log.open("w", encoding="utf-8") as out:
            proc = subprocess.Popen(
                [sys.executable, str(self.repo.bin / "forge"), "work", target],
                cwd=cwd or self.repo.path, env={**os.environ, "STUB_CODEX_WAIT_FOR": str(gate)},
                stdout=out, stderr=subprocess.STDOUT, text=True,
            )
        self.procs.append(proc)
        return proc

    def entries(self) -> list[dict]:
        return json.loads(self.repo.forge("lanes", "--json").stdout)["agents"]["entries"]
    def started(self, proc: subprocess.Popen[str], log: Path) -> None:
        _wait_until(lambda: "$ true (completed)" in log.read_text("utf-8") or proc.poll() is not None,
                    message=lambda: log.read_text("utf-8"))
        assert proc.poll() is None, log.read_text("utf-8")
    def queue(self) -> tuple[str, dict[str, dict]]:
        for _ in range(4):
            self.gh.respond("pr", "list", stdout="[]")
        text = self.repo.forge("next", "--queue")
        assert text.returncode == 0, text.stdout + text.stderr
        board = self.repo.forge("board", "--json")
        assert board.returncode == 0, board.stdout + board.stderr
        return text.stdout, {row["key"]: row for row in json.loads(board.stdout)["queue"]}
    def close(self) -> None:
        (self.pressure / "load").unlink(missing_ok=True)
        (self.pressure / "memory").unlink(missing_ok=True)
        for gate in self.gates:
            gate.touch()
        for proc in self.procs:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)


@shell_guest
@pytest.mark.parametrize("case", [
    "laptop_worker", "laptop_load", "laptop_memory", "ssh_full", "both_full_free_ssh_first",
])
def test_3_free_machine_starts_and_queue_names_wait(repo, gh, monkeypatch, sdk_data, tmp_path, case):
    host, _, _, local_log = _task(repo, monkeypatch, sdk_data, codex_fast="off")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "true")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    pressure = tmp_path / "pressure"
    pressure.mkdir()
    run = _Runner(repo, gh, pressure)
    host.forge(cores=2)
    for slug in ("local-hold", "local-blocked", "ssh-hold"):
        started = repo.forge("fix", "start", slug.replace("-", " ").title(), "--done", f"Finish {slug}")
        assert started.returncode == 0, started.stdout + started.stderr
        tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
        record = tree / f".factory/fixes/{slug}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")
        repo.git("commit", "-qam", f"Record {slug} scope", cwd=tree)
    (repo.path.parent / f"{repo.path.name}-fix-local-blocked" / "local.tmp").write_text("dirty\n", encoding="utf-8")

    try:
        if case in ("laptop_worker", "laptop_load", "laptop_memory"):
            hold_proc, hold_gate = None, repo.path.parent / "gate-hold"
            if case == "laptop_worker":
                host.forge(load=8.0, cores=2)
                hold_proc = run.work("local-hold", hold_gate, tmp_path / "hold.log")
                run.started(hold_proc, tmp_path / "hold.log")
                host.forge(load=0.0, cores=2)
                expected_reason = "all worker places are in use"
            else:
                (pressure / ("load" if case == "laptop_load" else "memory")).touch()
                expected_reason = "machine load is high" if case == "laptop_load" else "memory is low"

            blocked_log = tmp_path / "blocked.log"
            blocked = run.work("local-blocked", repo.path.parent / "gate-blocked", blocked_log)
            _wait_until(lambda: any(e["item"] == "local-blocked" and e["waiting"]
                                    and e.get("wait_reason") == expected_reason for e in run.entries()),
                        message=lambda: blocked_log.read_text("utf-8"))
            q_text, q_rows = run.queue()
            row = q_rows["local-blocked"]
            assert row["state"] == "Waiting" and row["wait_destination"] == "this laptop"
            assert row["wait_reason"] == expected_reason
            assert f"Wait for this laptop ({expected_reason})." in q_text, q_text

            ssh_log = tmp_path / "ssh.log"
            ssh_proc = run.work("BOARD/PAGE", host.home / "gate-ssh", ssh_log)
            run.started(ssh_proc, ssh_log)
            assert any(e["item"] == "BOARD/PAGE" and e.get("host") == "devbox" and not e["waiting"]
                       for e in run.entries())

            local_before = len([c for c in _stub(local_log) if "pid" in c])
            if hold_proc is not None:
                hold_gate.touch()
                hold_proc.wait(timeout=30)
            else:
                (pressure / ("load" if case == "laptop_load" else "memory")).unlink()
            run.started(blocked, blocked_log)
            assert len([c for c in _stub(local_log) if "pid" in c]) == local_before + 1

        elif case == "ssh_full":
            ssh_hold = run.work("ssh-hold", host.home / "gate-ssh-hold", tmp_path / "ssh-hold.log")
            run.started(ssh_hold, tmp_path / "ssh-hold.log")
            fallback_log = tmp_path / "fallback.log"
            fallback = run.work("BOARD/PAGE", repo.path.parent / "gate-fallback", fallback_log)
            run.started(fallback, fallback_log)
            assert "Forge will build on this laptop because devbox is busy." in fallback_log.read_text("utf-8")
            assert any(e["item"] == "BOARD/PAGE" and not e["free"] and not e["waiting"] for e in run.entries())

        else:  # both_full_free_ssh_first
            ssh_gate = host.home / "gate-ssh-hold"
            ssh_hold = run.work("ssh-hold", ssh_gate, tmp_path / "ssh-hold.log")
            run.started(ssh_hold, tmp_path / "ssh-hold.log")
            local_hold = run.work("local-hold", repo.path.parent / "gate-local-hold", tmp_path / "local-hold.log")
            run.started(local_hold, tmp_path / "local-hold.log")

            before_remote = sum("nohup" in c for c in host.calls())
            wait_log = tmp_path / "wait.log"
            waiting = run.work("BOARD/PAGE", host.home / "gate-wait", wait_log)
            _wait_until(lambda: any(e["item"] == "BOARD/PAGE" and e["waiting"]
                                    and e.get("wait_destination") == "this laptop and devbox" for e in run.entries()),
                        message=lambda: wait_log.read_text("utf-8"))
            q_text, q_rows = run.queue()
            row = q_rows["BOARD/PAGE"]
            assert row["wait_destination"] == "this laptop and devbox"
            assert row["wait_reason"] == "all worker places are in use"
            assert "Wait for this laptop and devbox (all worker places are in use)." in q_text, q_text

            ssh_gate.touch()
            ssh_hold.wait(timeout=30)
            run.started(waiting, wait_log)
            assert local_hold.poll() is None
            assert any(e["item"] == "BOARD/PAGE" and e.get("host") == "devbox" and not e["waiting"]
                       for e in run.entries())
            assert sum("nohup" in c for c in host.calls()) == before_remote + 1
    finally:
        run.close()


@shell_guest
@pytest.mark.parametrize("mode", ["distinct_hosts", "shared_host"])
def test_4_box_clones_apply_per_host_capacity_limits(repo, gh, monkeypatch, sdk_data, tmp_path, mode):
    host_a, _, _, _ = _task(repo, monkeypatch, sdk_data, codex_fast="off")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "true")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    pressure = tmp_path / "pressure"
    pressure.mkdir()
    run = _Runner(repo, gh, pressure)
    host_a.forge(cores=2)
    (pressure / "load").touch()

    clone_b = tmp_path / "clone-b"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(clone_b))
    repo.git("config", "user.name", "Test", cwd=clone_b)
    repo.git("config", "user.email", "test@example.com", cwd=clone_b)
    target_name, target_host = ("cloudbox", make_host(repo, "cloudbox")) if mode == "distinct_hosts" else ("devbox", host_a)
    if mode == "distinct_hosts":
        target_host.install_round_runner()
        target_host.sign_in()
        target_host.forge(cores=2)
    setup = repo.forge("lanes", "--box", "setup", "--host", target_name, cwd=clone_b)
    assert setup.returncode == 1 and f"Codex on {target_name} does not trust" in setup.stderr, setup.stderr
    trust_entries = "".join(
        f'[projects.{json.dumps(str(clone_dir))}]\ntrust_level = "trusted"\n'
        for clone_dir in sorted(target_host.home.glob("forge-host/*/clone"))
    )
    (target_host.home / ".codex/config.toml").write_text(trust_entries, encoding="utf-8")
    assert repo.forge("lanes", "--box", "setup", "--host", target_name, cwd=clone_b).returncode == 0
    started_a2 = repo.forge("fix", "start", "Repo A second", "--done", "Finish A2")
    assert started_a2.returncode == 0, started_a2.stdout + started_a2.stderr
    tree_a2 = Path(started_a2.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    record_a2 = tree_a2 / ".factory/fixes/repo-a-second.json"
    record_a2.write_text(json.dumps({**json.loads(record_a2.read_text("utf-8")), "scope": ["repo-a-second.txt"]}), "utf-8")
    repo.git("commit", "-qam", "Record repo-a-second scope", cwd=tree_a2)
    started_b1 = repo.forge("fix", "start", "Clone B first", "--done", "Finish B1", cwd=clone_b)
    assert started_b1.returncode == 0, started_b1.stdout + started_b1.stderr
    tree_b1 = Path(started_b1.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    record_b1 = tree_b1 / ".factory/fixes/clone-b-first.json"
    record_b1.write_text(json.dumps({**json.loads(record_b1.read_text("utf-8")), "scope": ["clone-b-first.txt"]}), "utf-8")
    repo.git("commit", "-qam", "Record clone-b-first scope", cwd=tree_b1)
    repo.git("push", "-q", "-u", "origin", "fix/clone-b-first", cwd=tree_b1)

    try:
        gate_a1 = host_a.home / "gate-a1"
        if mode == "shared_host":
            # Hold first build during remote prepare so devbox's own lane still appears empty.
            host_a.hold("input.bundle", True)
        proc_a1 = run.work("BOARD/PAGE", gate_a1, tmp_path / "a1.log")
        if mode == "shared_host":
            _wait_until(lambda: any(e["item"] == "BOARD/PAGE" and e.get("host") == "devbox" and not e["waiting"]
                                    for e in run.entries()), message=lambda: (tmp_path / "a1.log").read_text("utf-8"))
            assert json.loads(host_a.run("forge lanes --json").stdout)["agents"]["entries"] == []
            log_b1 = tmp_path / "b1.log"
            proc_b1 = run.work("clone-b-first", target_host.home / "gate-b1", log_b1, cwd=clone_b)
            _wait_until(lambda: any(e["item"] == "clone-b-first" and e["waiting"]
                                    and e.get("wait_destination") == "this laptop and devbox" for e in run.entries()),
                        message=lambda: log_b1.read_text("utf-8"))
            host_a.hold("input.bundle", False)
            run.started(proc_a1, tmp_path / "a1.log")
            assert any(e["item"] == "clone-b-first" and e["waiting"] for e in run.entries())
            gate_a1.touch()
            proc_a1.wait(timeout=30)
            run.started(proc_b1, log_b1)
            assert any(e["item"] == "clone-b-first" and e.get("host") == "devbox" and not e["waiting"]
                       for e in run.entries())
        else:
            run.started(proc_a1, tmp_path / "a1.log")
            log_a2 = tmp_path / "a2.log"
            proc_a2 = run.work("repo-a-second", host_a.home / "gate-a2", log_a2)
            _wait_until(lambda: any(e["item"] == "repo-a-second" and e["waiting"]
                                    and e.get("wait_destination") == "this laptop and devbox" for e in run.entries()),
                        message=lambda: log_a2.read_text("utf-8"))
            log_b1 = tmp_path / "b1.log"
            proc_b1 = run.work("clone-b-first", target_host.home / "gate-b1", log_b1, cwd=clone_b)
            run.started(proc_b1, log_b1)
            cur = run.entries()
            assert any(e["item"] == "clone-b-first" and e.get("host") == "cloudbox" and not e["waiting"] for e in cur)
            assert any(e["item"] == "repo-a-second" and e["waiting"] for e in cur)
    finally:
        host_a.hold("input.bundle", False)
        run.close()


# Implements the Linux host's replies over SSH. The controller still probes, reserves,
# sends the bundle and request, and consumes capacity updates through real Forge subprocesses.
SSH_DISPATCH = """import json
import os
import sys
import threading
import time
from pathlib import Path

root = Path(__file__).parent
script = sys.argv[-1]
busy = root / "ssh-full"
if "forge lanes --json" in script:
    print(sys.argv[1])
    print(json.dumps(dict(busy=busy.exists(), agents=dict(size=1, entries=[]))))
elif "last_sent" in script:
    closed = threading.Event()
    def read_eof():
        sys.stdin.buffer.read()
        closed.set()
    threading.Thread(target=read_eof, daemon=True).start()
    old = None
    while not closed.is_set():
        available = int(not busy.exists())
        if available != old:
            print(json.dumps(dict(available=available, active=[],
                                  reason="" if available else "all worker places are in use")), flush=True)
            old = available
        closed.wait(0.05)
elif 'cat > "$run/input.bundle"' in script:
    assert sys.stdin.buffer.read(32).startswith(b"# v"), "expected a Git bundle"
    sys.stdin.buffer.read()
elif "nohup" in script:
    request = json.load(sys.stdin)
    (root / ("remote-" + request["item"] + "-" + str(os.getpid()))).touch()
    deadline = time.monotonic() + 120
    while not (root / "finish").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    # Disconnect during teardown. This check owns dispatch, not result collection.
    sys.exit(255)
else:
    sys.exit(255)
"""


@pytest.mark.timeout(240)
@pytest.mark.parametrize("full", ["laptop", "ssh"])
def test_5_runner_dispatches_and_retries_when_capacity_returns(repo, gh, monkeypatch, sdk_data, full):
    """Prove the runner starts both rounds even if one destination is full, then retries on
    release. The manual cases above miss a runner that stops dispatching before work admission.
    Check the fix at each destination so two active lanes cannot hide a duplicate dispatch.
    Use the existing process and SDK boundaries without a production seam.
    """
    _, local_log = _codex_repo(repo, monkeypatch, sdk_data, client=True, start_task=False)
    settings = repo.path / "forge.toml"
    settings.write_text(settings.read_text("utf-8").replace(
        '\n[models.', '\nboxes = "ssh"\ntools = "codex"\ncodex_fast = "off"\n\n[models.', 1),
        encoding="utf-8")
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Enable SSH for dispatch")
    repo.git("push", "-q", "origin", "main")
    state = repo.path / ".git/forge"
    state.mkdir(exist_ok=True)
    (state / "box.json").write_text(json.dumps(
        dict(provider="ssh", host="devbox", clone="/guest/clone")), encoding="utf-8")
    ssh = repo.bin / "ssh_dispatch.py"
    ssh.write_text(SSH_DISPATCH, encoding="utf-8")
    (repo.bin / "sitecustomize.py").write_text(
        "import os, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
        + IDLE_MACHINE
        + "from forge.adapters import box_ssh, codex\n"
        + f"box_ssh.SSH[:1] = [sys.executable, {str(ssh)!r}, codex.WANTED]\n"
        + "os.cpu_count = os.process_cpu_count = lambda: 2\n"
        + "os.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
        + f"_pressure = Path({str(repo.bin / 'laptop-full')!r})\n"
        + "machine.memory = lambda: dict(total_bytes=16_000_000_000, "
        + "available_bytes=500_000_000 if _pressure.exists() else 8_000_000_000)\n",
        encoding="utf-8")
    pressure = repo.bin / f"{full}-full"
    pressure.touch()
    finish = repo.bin / "finish"
    local = repo.bin / "local-start"
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "git --version")
    monkeypatch.setenv("STUB_CODEX_WAIT_FOR", finish.as_posix())
    monkeypatch.setenv("STUB_CODEX_WAITING", local.as_posix())
    queued = ("first-round", "second-round")
    for item in queued:
        started = repo.forge("fix", "start", item.replace("-", " "), "--done", f"Finish {item}", "--slug", item)
        assert started.returncode == 0, started.stdout + started.stderr
        tree = Path(started.stdout.splitlines()[0].rsplit(" in ", 1)[1])
        record = tree / f".factory/fixes/{item}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{item}.txt"]}), "utf-8")
        repo.git("commit", "-qam", f"Record {item} scope", cwd=tree)
    for _ in range(20):
        gh.respond("pr", "list", stdout="[]")

    def lanes():
        status = repo.forge("lanes", "--json")
        assert status.returncode == 0, status.stderr
        return {e["item"]: e for e in json.loads(status.stdout)["agents"]["entries"] if e["item"] in queued}

    def remote_starts():
        return [p.name.removeprefix("remote-").rsplit("-", 1)[0] for p in repo.bin.glob("remote-*-*")]

    def local_starts():
        return [repo.git("branch", "--show-current", cwd=Path(row["cwd"]))
                for row in _stub(local_log) if "turn_started" in row]

    runner_log = state / "runner.log"

    def detail():
        return "\n".join(path.read_text("utf-8", errors="replace") for path in
                         [runner_log, *state.glob("land-*.log")] if path.exists())

    first_host = "devbox" if full == "laptop" else None
    with subprocess.Popen(
        [sys.executable, "-c",
         "from pathlib import Path; from forge import machine, runner; "
         "machine.remember(Path.cwd()); raise SystemExit(runner.main())"],
        cwd=repo.path, stdin=subprocess.DEVNULL,
    ) as runner:
        try:
            def waiting_pair():
                entries = lanes()
                return (len(entries) == 2 and sum(e["waiting"] for e in entries.values()) == 1
                        and (bool(remote_starts()) if first_host else local.exists()))

            _wait_until(waiting_pair, timeout=65, message=detail)
            entries = lanes()
            first = next(item for item, entry in entries.items() if not entry["waiting"])
            second = next(item for item in queued if item != first)
            assert entries[first].get("host") == first_host and entries[second]["waiting"], entries
            assert (remote_starts(), local.exists()) == (([first], False) if first_host else ([], True))
            assert local_starts() == ([] if first_host else [f"fix/{first}"])

            pressure.unlink()
            _wait_until(lambda: local.exists() and bool(remote_starts()), timeout=45, message=detail)
            entries = lanes()
            assert all(item in entries and not entries[item]["waiting"] for item in queued), entries
            assert remote_starts() == [first if first_host else second]
            assert local_starts() == [f"fix/{second if first_host else first}"]
        finally:
            pressure.unlink(missing_ok=True)
            finish.touch()
            try:
                runner.wait(timeout=30)
            except subprocess.TimeoutExpired:
                runner.kill()
                runner.wait(timeout=10)
    assert runner.returncode == 0, detail()
