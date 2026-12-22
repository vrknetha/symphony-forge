"""Exercise laptop lane admission and remote stop through Forge commands.

The normal SSH build test cannot catch a remote run occupying a local place
or stop signalling a process with the wrong identity.
"""
import json
import os
import subprocess
import sys
import time

from test_ssh_build_round import ROOT, _stub, _task, pytestmark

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
    queued = "queued-build"
    for slug, title in ((local, "Local build"), (queued, "Queued build")):
        start = repo.forge("fix", "start", title, "--done", f"Write proof for {slug}")
        assert start.returncode == 0, start.stdout + start.stderr
        from pathlib import Path
        tree = Path(start.stdout.splitlines()[0].rsplit(" in ", 1)[1])
        record = tree / f".factory/fixes/{slug}.json"
        record.write_text(json.dumps({**json.loads(record.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")
        repo.git("commit", "-qam", f"Record {slug} scope", cwd=tree)
    gates = [host.home / "release", repo.path.parent / "release-local", host.home / "release-queued"]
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

        host.forge(load=100.0, cores=2)
        laptop_log = repo.path.parent / "laptop.log"
        laptop = work(local, gates[1], laptop_log)
        until(laptop, laptop_log)
        entries = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
        assert [entry["item"] for entry in entries if not entry["free"] and not entry["waiting"]] == [local]

        # With both laptop and devbox full, a waiting build names both destinations and reasons in the queue.
        queued_log = repo.path.parent / "queued.log"
        queued_proc = work(queued, gates[2], queued_log)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            cur = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
            if any(entry["item"] == queued and entry["waiting"] and entry.get("wait_destination") for entry in cur):
                break
            time.sleep(0.05)
        gh.respond("pr", "list", stdout="[]")
        gh.respond("pr", "list", stdout="[]")
        q_text = repo.forge("next", "--queue")
        assert q_text.returncode == 0, q_text.stderr
        assert "Wait for this laptop and devbox (this laptop: all worker places are in use; devbox: machine load is high)." in q_text.stdout, q_text.stdout
        gh.respond("pr", "list", stdout="[]")
        gh.respond("pr", "list", stdout="[]")
        board_q = json.loads(repo.forge("board", "--json").stdout)["queue"]
        q_row, = [entry for entry in board_q if entry["key"] == queued]
        assert q_row["state"] == "Waiting"
        assert q_row["wait_destination"] == "this laptop and devbox"
        assert q_row["wait_reason"] == "this laptop: all worker places are in use; devbox: machine load is high"
        # When devbox load recovers while BOARD/PAGE still holds its worker place, the queue reason refreshes.
        host.forge(load=0.0, cores=2)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            cur = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
            if any(entry["item"] == queued and entry["waiting"]
                   and entry.get("wait_reason") == "all worker places are in use" for entry in cur):
                break
            time.sleep(0.05)
        gh.respond("pr", "list", stdout="[]")
        gh.respond("pr", "list", stdout="[]")
        refreshed_q = repo.forge("next", "--queue")
        assert refreshed_q.returncode == 0, refreshed_q.stderr
        assert "Wait for this laptop and devbox (all worker places are in use)." in refreshed_q.stdout, refreshed_q.stdout
        assert repo.forge("stop", queued).returncode == 0
        queued_proc.wait(timeout=20)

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
        compat_out = repo.path.parent / "compat.json"
        compat = subprocess.Popen(
            [sys.executable, "-c",
             "import json, os, sys\n"
             "from pathlib import Path\n"
             "if hasattr(os, 'getloadavg'):\n"
             "    os.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
             f"sys.path.insert(0, {json.dumps(str(ROOT / 'src'))})\n"
             "from forge import machine\n"
             "from forge.workflows import machine as wf_machine\n"
             "entry = machine.join('read', repo=Path.cwd(), item=None, model=None, effort=None)\n"
             f"Path({json.dumps(compat_out.as_posix())}).write_text(json.dumps({{"
             "'id': entry['id'], 'admitted': bool(entry.get('admitted')), "
             "'same_module': machine is wf_machine, "
             "'in_entries': any(row['id'] == entry['id'] for row in machine.entries())"
             "}), encoding='utf-8')\n"
             "sys.stdin.read()\n"
             "machine.leave(entry)\n"],
            cwd=repo.path, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        processes.append(compat)
        deadline = time.monotonic() + 20
        while not compat_out.exists() and compat.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert compat_out.exists(), compat.stderr.read() if compat.poll() is not None else "timed out waiting for compat join"
        compat_data = json.loads(compat_out.read_text(encoding="utf-8"))
        assert compat_data["same_module"] and compat_data["admitted"] and compat_data["in_entries"], compat_data
        compat_lanes = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
        assert any(entry["id"] == compat_data["id"] for entry in compat_lanes), compat_lanes
        compat.stdin.close()
        assert compat.wait(timeout=20) == 0, compat.stderr.read()
        after_compat = json.loads(repo.forge("lanes", "--json").stdout)["agents"]["entries"]
        assert not any(entry["id"] == compat_data["id"] for entry in after_compat), after_compat

        host.fail("result.json")
        blocked = repo.forge("land", item)
        assert blocked.returncode == 1 and "cannot collect the build on devbox" in blocked.stderr
    finally:
        for gate in gates:
            gate.touch()
        for process in processes:
            if process.stdin and not process.stdin.closed:
                process.stdin.close()
            try:
                process.wait(timeout=25)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
