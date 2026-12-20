"""Audit: protect upgrade waits and refused handback lane release.

Real commands and a real session need no production seam. Upgrade must name
the active run and wait for it. The same upgrade must continue when the run
stops or finishes. A stopped intake's later result must be refused.
The legacy case exercises the earlier lane record reader, not an ordinary rule
on a second adopted repo. Only that historical input uses the old record shape.
"""
from contextlib import contextmanager
import json

import pytest

from conftest import patient
from test_close import env  # noqa: F401
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import finish, hold_agents, make_work, person, start  # noqa: F401
from test_queue_land_all import client  # noqa: F401
from test_tools_session_hold import Session
from test_train_land_all import _ready, train  # noqa: F401
from test_upgrade_command import RELEASE, unsynced_up, up  # noqa: F401

STORY = "upgrade-names-stop-ids"
pytestmark = pytest.mark.platform


@pytest.fixture
def intake(up, tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_SESSION_ID", "upgrade-recovery")
    owner = Session(up.repo, tmp_path / "host", "claude-upgrade-session")
    try:
        result = owner.forge("start", "Save a basket")
        assert result.returncode == 0, result.stdout + result.stderr
        yield owner, json.loads(result.stdout)
    finally:
        owner.close()


@contextmanager
def _waiting_upgrade(up, tmp_path, name):
    (up.repo.bin / "uv-install-fails").touch()
    upgrade, output = start(up.repo.path, tmp_path / "upgrade", up.repo, "upgrade", RELEASE)
    waiting = f"Waiting for {name} to finish before installing Forge."
    try:
        _until(lambda: upgrade.poll() is not None or waiting in output.read_text("utf-8"), waiting)
        assert upgrade.poll() is None, output.read_text("utf-8")
        assert up.uv() == []
        yield
        assert upgrade.wait(timeout=30) == 1, output.read_text("utf-8")
        assert "Installing Forge" in output.read_text("utf-8"), output.read_text("utf-8")
    finally:
        if upgrade.poll() is None:
            upgrade.terminate()
            upgrade.wait(timeout=30)


def test_1_upgrade_names_and_waits_for_the_active_run(up, intake, person, tmp_path):
    owner, offered = intake
    lanes = owner.forge("lanes", "--json")
    assert lanes.returncode == 0, lanes.stderr
    [run] = json.loads(lanes.stdout)["agents"]["entries"]
    with _waiting_upgrade(up, tmp_path, f"{run['repo_name']}: {offered['target']} (read)"):
        stopped = owner.forge("stop", "--id", run["id"])
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        lanes = owner.forge("lanes", "--json")
        assert json.loads(lanes.stdout)["agents"]["entries"] == []


def test_2_refused_handback_releases_its_round_lane(up, intake, person):
    owner, offered = intake
    target, number = offered["target"], offered["round"]
    lanes = owner.forge("lanes", "--json")
    [run] = json.loads(lanes.stdout)["agents"]["entries"]
    stopped = owner.forge("stop", "--id", run["id"])
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    refused = owner.forge("handback", target, "--round", str(number),
                          "--subagent", "explorer", "--text", "No findings.")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "That round was stopped or replaced" in refused.stderr
    lanes = owner.forge("lanes", "--json")
    assert lanes.returncode == 0, lanes.stderr
    assert json.loads(lanes.stdout)["agents"]["entries"] == []
    (up.repo.bin / "uv-install-fails").touch()
    result = up.run(RELEASE)
    assert "Installing Forge" in result.stderr, result.stdout + result.stderr
    assert "Forge runs are still in progress" not in result.stderr


def test_3_upgrade_names_and_waits_for_legacy_work(up, tmp_path, person):
    hold_agents(up.env)
    item, name = make_work(up.repo, "Correct a legacy typo")
    worker, output = start(up.repo.path, tmp_path / "work", up.repo, "work", item)
    try:
        _until(lambda: worker.poll() is not None or (up.repo.bin / f"started-{name}").exists(),
               "the legacy worker")
        assert worker.poll() is None, output.read_text("utf-8")
        queue = next((tmp_path / "config").rglob("agent-runs.json"))
        [entry] = json.loads(queue.read_text("utf-8"))
        # Input from the old lane contract, before ids and items were stored.
        legacy = {"kind": "work", "repo": entry["checkout_root"],
                  "forge": entry["forge"], "agent": entry["agent"]}
        patient(lambda: queue.write_text(json.dumps([legacy]), "utf-8"))
        with _waiting_upgrade(up, tmp_path, f"{name}: {item} (work)"):
            (up.repo.bin / f"go-{name}").touch()
            worker.wait(timeout=30)
    finally:
        finish(up.repo, [worker])


@pytest.mark.parametrize("operation", ["merge", "merge train"])
def test_4_upgrade_names_and_ends_the_actual_ci_wait(up, train, tmp_path, monkeypatch, operation):
    env = train
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.1")
    _ready(env, monkeypatch, ("aa",))
    (env.repo.bin / "checks-fix-aa.txt").write_text(
        json.dumps({"name": "tests", "status": "in_progress", "conclusion": None}) + "\n"
        + json.dumps({"name": "forge-pr-check", "status": "completed", "conclusion": "success"}) + "\n",
        "utf-8")
    waiting, output = start(env.repo.path, tmp_path / "wait", env.repo, "merge", "aa")
    try:
        _until(lambda: waiting.poll() is not None or "Waiting:" in output.read_text("utf-8"),
               "the CI wait")
        assert waiting.poll() is None, output.read_text("utf-8")
        if operation == "merge train":
            # Model the active CI wait an older Forge leaves before upgrading.
            history = env.repo.path / ".git/forge/events.jsonl"
            events = [json.loads(line) for line in history.read_text("utf-8").splitlines()]
            active = next(row for row in reversed(events) if row.get("kind") == "ci"
                          and row.get("event") == "run start" and row.get("command") == "merge")
            active["command"] = operation
            patient(lambda: history.write_text("".join(json.dumps(row) + "\n" for row in events), "utf-8"))
        (env.repo.bin / "uv-install-fails").touch()
        upgrading = up.run(RELEASE)
        assert "Forge runs are still in progress" not in upgrading.stderr, upgrading.stderr
        assert "Installing Forge" in upgrading.stderr, upgrading.stdout + upgrading.stderr
        resume = "forge land --all" if operation == "merge train" else "forge merge aa"
        assert (f"Ended {operation} for aa to install Forge. Run {resume} to resume the CI wait."
                in upgrading.stdout), upgrading.stdout + upgrading.stderr
        _until(lambda: waiting.poll() is not None, "the ended CI wait")
    finally:
        (env.repo.bin / "checks-fix-aa.txt").unlink(missing_ok=True)
        finish(env.repo, [waiting])
