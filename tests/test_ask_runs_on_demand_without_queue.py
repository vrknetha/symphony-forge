"""forge ask runs immediately on demand without joining the worker queue or waiting on load."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import ROOT, machine_cores
from test_ask_command import _forge, _install_agy_with_autoreview
from test_close import env  # noqa: F401 -- pytest fixture
from test_codex_worker import _codex_repo, sdk_data  # noqa: F401 -- pytest fixture
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import finish, hold_agents, make_work, start
from test_story import worktree

STORY = "FIX-ASK-ON-DEMAND"


def _agent_entries(repo) -> list[dict]:
    shown = repo.forge("lanes", "--json")
    assert shown.returncode == 0, shown.stderr
    return json.loads(shown.stdout)["agents"]["entries"]


def _run_ask(repo, *args: str, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(repo.bin / "forge"), "ask", *args],
        cwd=repo.path,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=os.environ,
    )


@pytest.mark.platform
def test_1_ask_runs_on_demand_without_worker_queue_or_load_wait(
    env, tmp_path, monkeypatch, sdk_data,
):
    repo = env.repo
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "Claude on-demand answer\n")
    monkeypatch.setenv("STUB_AGY_REVIEW", "Gemini on-demand answer")
    machine_cores(repo, 2)  # one agent place

    pressure = tmp_path / "pressure"
    pressure.mkdir()
    launcher = repo.bin / "forge"
    launcher.write_text(launcher.read_text("utf-8").replace(
        "from forge.cli import main",
        "from pathlib import Path\n"
        f"pressure = Path({json.dumps(pressure.as_posix())})\n"
        "machine.memory = lambda: dict(total_bytes=16_000_000_000, "
        "available_bytes=500_000_000 if (pressure / 'memory').exists() else 8_000_000_000)\n"
        "os.getloadavg = lambda: ((8.0 if (pressure / 'load').exists() else 0.0), 0.0, 0.0)\n"
        "from forge.cli import main",
    ), "utf-8")

    hold_agents(env)
    # Point AUTOREVIEW at the fixture only after hold_agents wraps env's own temp helper.
    _install_agy_with_autoreview(repo, monkeypatch)
    # Release only the main checkout so asks run immediately while the worktree worker stays held.
    (repo.bin / f"go-{repo.path.name}").touch()
    item, _ = make_work(repo, "Hold the only worker slot")
    folder = worktree(repo, f"fix/{item}")
    assert folder.name != repo.path.name
    worker, worker_out = start(folder, tmp_path / "worker", repo, "work", item)
    gemini_proc = None
    gate = tmp_path / "release-gemini-ask"
    started = tmp_path / "gemini-ask-started"
    try:
        _until(
            lambda: any(
                run["kind"] == "work" and run["item"] == item and run["started_at"]
                for run in _agent_entries(repo)
            ) or worker.poll() is not None,
            "the worker to hold the single agent place",
        )
        assert worker.poll() is None, worker_out.read_text("utf-8")

        # Turn on both low memory and high CPU load while the single worker slot is full.
        (pressure / "memory").touch()
        (pressure / "load").touch()

        # Codex ask runs immediately without waiting on the worker slot or local load.
        codex_ask = _run_ask(repo, "Check Codex on demand", "--model", "gpt-6.2-sol")
        assert codex_ask.returncode == 0, codex_ask.stdout + codex_ask.stderr
        assert "stub codex: built it with" in codex_ask.stdout
        assert all(run["kind"] != "ask" for run in _agent_entries(repo))

        # Claude ask runs immediately without waiting on the worker slot or local load.
        claude_ask = _run_ask(repo, "Check Claude on demand", "--model", "claude-haiku-5-5")
        assert claude_ask.returncode == 0, claude_ask.stdout + claude_ask.stderr
        assert "Claude on-demand answer" in claude_ask.stdout
        assert all(run["kind"] != "ask" for run in _agent_entries(repo))

        # Gemini ask runs immediately, stays out of the worker queue, and keeps per-checkout locking.
        monkeypatch.setenv("STUB_AGY_HOLD_GATE", str(gate))
        monkeypatch.setenv("STUB_AGY_HOLD_STARTED", str(started))
        gemini_proc = _forge(repo, "ask", "Check Gemini on demand", "--model", "gemini-4-neon")
        deadline = time.monotonic() + 30
        while not started.is_file() and time.monotonic() < deadline:
            if gemini_proc.poll() is not None:
                out, err = gemini_proc.communicate()
                pytest.fail(f"Gemini ask exited before its provider turn.\n{out}{err}")
            time.sleep(0.02)
        assert started.is_file(), "Gemini ask did not start immediately under full slots and load."

        entries = _agent_entries(repo)
        assert any(run["kind"] == "work" and run["item"] == item for run in entries)
        assert all(run["kind"] != "ask" for run in entries)

        refused = _run_ask(repo, "Second Gemini ask in same checkout", "--model", "gemini-4-neon")
        assert refused.returncode == 1
        assert "another forge ask is running in this checkout" in refused.stderr

        gate.touch()
        out, err = gemini_proc.communicate(timeout=30)
        assert gemini_proc.returncode == 0, out + err
        assert "Gemini on-demand answer" in out
    finally:
        gate.touch()
        (pressure / "memory").unlink(missing_ok=True)
        (pressure / "load").unlink(missing_ok=True)
        if gemini_proc is not None and gemini_proc.poll() is None:
            gemini_proc.kill()
            gemini_proc.wait(timeout=30)
        finish(repo, [worker])

    # docs/commands.md and a newly initialized repo's synced guides describe on-demand ask.
    commands_page = (ROOT / "docs/commands.md").read_text("utf-8")
    assert "waits for an agent place" not in commands_page
    assert "runs immediately on demand without joining the worker queue" in commands_page

    client, remote = tmp_path / "fresh-client", tmp_path / "fresh-client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    env.gh.respond("api", stdout="{}")
    inited = repo.forge("init", "--actions", "yes", cwd=client)
    assert inited.returncode == 0, inited.stdout + inited.stderr
    for host in (".claude", ".codex"):
        skill = " ".join((client / host / "skills/forge/SKILL.md").read_text("utf-8").split())
        settings = (client / host / "skills/forge/settings-reference.md").read_text("utf-8")
        assert "runs immediately on demand without joining the worker queue" in skill, host
        assert "runs immediately on demand without joining the worker queue" in settings, host
        assert "in an agent place" not in settings, host
