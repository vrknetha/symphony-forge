"""forge lanes reports front-of-line unadmitted entries as waiting on memory or machine load."""
import json

from conftest import machine_cores
from test_close import env  # noqa: F401 -- pytest fixture
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import start
from test_lanes_tests import accepted, configure, reap, release_server  # noqa: F401 -- pytest fixture

STORY = "fix-lanes-honest-waiting-state"


def test_1_lanes_reports_front_of_line_waiters_on_memory_and_load(env, tmp_path, release_server, monkeypatch):
    repo = env.repo
    machine_cores(repo, 4)
    monkeypatch.setenv("FORGE_TEST_CPUS", "2")
    server, connections = release_server
    configure(env, server)
    pressure = tmp_path / "pressure"
    pressure.mkdir()
    (pressure / "memory").touch()
    launcher = repo.bin / "forge"
    launcher.write_text(launcher.read_text("utf-8").replace("from forge.cli import main",
        "from pathlib import Path\n"
        f"pressure = Path({json.dumps(pressure.as_posix())})\n"
        "machine.memory = lambda: dict(total_bytes=16_000_000_000, "
        "available_bytes=500_000_000 if (pressure / 'memory').exists() else 8_000_000_000)\n"
        "os.getloadavg = lambda: ((8.0 if (pressure / 'load').exists() else 0.0), 0.0, 0.0)\n"
        "from forge.cli import main"), "utf-8")
    item, folder = env.start(
        "front-waiter", "fix/front-waiter", ".factory/fixes/front-waiter.json",
        {"kind": "fix", "why": "Check lanes waiting state", "done_when": "The test completes"},
        {"app.py": 'print("front waiter passed")\n'},
    )
    processes = []
    try:
        process, output = start(folder, tmp_path / "front-waiter", repo, "test")
        processes.append(process)
        _until(lambda: "waiting for memory" in output.read_text("utf-8") or process.poll() is not None,
               "the front-of-line test to wait for memory")
        assert process.poll() is None, output.read_text("utf-8")

        shown = repo.forge("lanes")
        assert shown.returncode == 0, shown.stderr
        assert f"{repo.path.name}: {item} (test, waiting for memory)" in shown.stdout, shown.stdout
        assert f"{item} (test, running)" not in shown.stdout, shown.stdout

        snapshot = repo.forge("lanes", "--json")
        assert snapshot.returncode == 0, snapshot.stderr
        data = json.loads(snapshot.stdout)
        assert set(data) == {"agents", "tests", "needs_you", "busy", "version", "machine"}
        assert set(data["tests"]) == {"size", "used", "entries"}
        assert set(data["machine"]) == {"load", "memory", "cores"}
        assert data["busy"] is True
        entry, = data["tests"]["entries"]
        assert entry["item"] == item and entry["place"] == 0 and entry["waiting"] is True
        assert entry["started_at"] is None

        (pressure / "load").touch()
        (pressure / "memory").unlink()
        _until(lambda: "load 2.0 per core" in output.read_text("utf-8") or process.poll() is not None,
               "the front-of-line test to wait for machine load")
        assert process.poll() is None, output.read_text("utf-8")

        shown = repo.forge("lanes")
        assert shown.returncode == 0, shown.stderr
        assert f"{repo.path.name}: {item} (test, waiting for machine load)" in shown.stdout, shown.stdout
        assert f"{item} (test, running)" not in shown.stdout, shown.stdout

        (pressure / "load").unlink()
        connection, _ = accepted(server, connections, folder, process, output)
        _until(lambda: any(row["started_at"] for row in json.loads(repo.forge("lanes", "--json").stdout)["tests"]["entries"]),
               "the admitted test to report started")

        shown = repo.forge("lanes")
        assert shown.returncode == 0, shown.stderr
        assert f"{repo.path.name}: {item} (test, running)" in shown.stdout, shown.stdout

        data = json.loads(repo.forge("lanes", "--json").stdout)
        assert data["busy"] is False
        entry, = data["tests"]["entries"]
        assert entry["item"] == item and entry["place"] == 0 and entry["waiting"] is False
        assert entry["started_at"] is not None

        connection.sendall(b"x")
        assert process.wait(timeout=30) == 0, output.read_text("utf-8")
    finally:
        (pressure / "memory").unlink(missing_ok=True)
        (pressure / "load").unlink(missing_ok=True)
        reap(processes, server, connections)
