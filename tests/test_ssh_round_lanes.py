"""Exercise laptop lane admission and remote stop through Forge commands.

The normal SSH build test cannot catch a remote run occupying a local place
or stop signalling a process with the wrong identity.
"""
import json
import os
import subprocess
import sys
import time

from test_ssh_build_round import _stub, _task, pytestmark

STORY = "REMOTE-2"


def test_4_remote_run_names_the_host_keeps_a_laptop_slot_free_and_stops(
        repo, gh, monkeypatch, sdk_data):
    host, clone, _, _ = _task(repo, monkeypatch, sdk_data, codex_fast="off")
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "true")
    shim = repo.bin / "forge"
    shim.write_text(shim.read_text(encoding="utf-8").replace(
        "from forge.cli import main", "os.cpu_count = os.process_cpu_count = lambda: 2\nfrom forge.cli import main"),
        encoding="utf-8")
    item = "BOARD/PAGE"
    local = "local-build"
    start = repo.forge("fix", "start", "Local build", "--done", "Write the local proof")
    assert start.returncode == 0, start.stdout + start.stderr
    gates = [host.home / "release", repo.path.parent / "release-local"]
    processes = []

    def work(target, gate, log):
        with log.open("w", encoding="utf-8") as out:
            process = subprocess.Popen(
                [sys.executable, str(repo.bin / "forge"), "work", target],
                cwd=repo.path, env={**os.environ, "STUB_CODEX_WAIT_FOR": str(gate)},
                stdout=out, stderr=subprocess.STDOUT,
            )
        processes.append(process)
        return process

    def until(process, log):
        deadline = time.monotonic() + 60
        while "$ true (completed)" not in log.read_text(encoding="utf-8") and (
                process.poll() is None and time.monotonic() < deadline):
            time.sleep(0.05)
        assert "$ true (completed)" in log.read_text(encoding="utf-8"), log.read_text(encoding="utf-8")

    try:
        remote_log = repo.path.parent / "remote.log"
        remote = work(item, gates[0], remote_log)
        until(remote, remote_log)
        listing = repo.forge("lanes")
        assert f"{item} (work, running) on devbox" in listing.stdout
        before = json.loads(repo.forge("lanes", "--json").stdout)["agents"]
        row, = [entry for entry in before["entries"] if entry["item"] == item]
        assert before["size"] == 1 and row["host"] == "devbox" and row["free"] and not row["waiting"]

        host.forge(load=100.0)
        laptop_log = repo.path.parent / "laptop.log"
        laptop = work(local, gates[1], laptop_log)
        until(laptop, laptop_log)
        entries = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
        assert [entry["item"] for entry in entries if not entry["free"] and not entry["waiting"]] == [local]

        marker = clone.parent / "runs" / row["round_id"] / "process.json"
        original = marker.read_text(encoding="utf-8")
        identity = json.loads(original)
        identity["started"] = "another start"
        marker.write_text(json.dumps(identity), encoding="utf-8")
        refused = repo.forge("stop", "--id", row["id"])
        assert refused.returncode == 1 and "cannot verify" in refused.stderr
        assert f"forge work {item}" in refused.stderr
        assert remote.poll() is None
        marker.write_text(original, encoding="utf-8")

        host.fail("stopped.tmp")
        lost = repo.forge("stop", "--id", row["id"])
        assert lost.returncode == 1 and "lost contact with devbox" in lost.stderr
        assert remote.poll() is None

        model_log = host.home / ".local/bin/codex-app-server.jsonl"
        worker_pid, = [str(event["pid"]) for event in _stub(model_log) if "pid" in event]
        stopped = repo.forge("stop", item)
        assert stopped.returncode == 0 and "Stopped the run." in stopped.stdout, stopped.stderr
        remote.wait(timeout=20)
        entries = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
        assert [entry["item"] for entry in entries] == [local]
        assert laptop.poll() is None
        status = host.run(f"ps -p {worker_pid} -o stat=").stdout.strip()
        assert not status or status.startswith("Z")
        preview = repo.forge("lanes", "--box", "off")
        assert preview.returncode == 0 and "still running" not in preview.stdout
        gh.respond("pr", "list", stdout="[]")
        host.fail("result.json")
        blocked = repo.forge("land", item)
        assert blocked.returncode == 1 and "cannot collect the build on devbox" in blocked.stderr
    finally:
        for gate in gates:
            gate.touch()
        for process in processes:
            try:
                process.wait(timeout=25)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
