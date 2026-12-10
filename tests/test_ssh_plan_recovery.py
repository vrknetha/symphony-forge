"""A finished SSH plan survives a dropped connection and reaches the cold read."""
import os
import subprocess
import sys

import pytest

from conftest import ROOT
from ssh_host import setup_machine
from test_close import env  # noqa: F401
from test_codex_worker import sdk_data  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_plans_a_story_to_approval import _plan_stub
from test_story import approved_constitution

STORY = "FORGE-STORES-A-STORY-S-SSH-PLAN-ROUND-UN"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="the stand-in SSH host runs shell scripts")
@pytest.mark.parametrize("legacy", [False, True], ids=["story-record", "v1.2.58-record"])
def test_1_read_collects_the_finished_ssh_plan_without_running_the_planner_again(
    land, tmp_path, monkeypatch, sdk_data, legacy,
):
    repo = land.repo
    approved_constitution(repo)
    _agent(land, 'tools = "claude"\nboxes = "ssh"\n')
    host, _ = setup_machine(repo, monkeypatch, sdk_data, claude=True)
    local = _plan_stub(land)
    remote = _plan_stub(land, bin_dir=host.home / ".local/bin")
    sdk = remote / "claude_agent_sdk/__init__.py"
    sdk.write_text(sdk.read_text("utf-8").replace(
        "    yield ResultMessage(session_id=session, result=result)",
        """    if options.permission_mode == "plan":
        plan = Path("plans/PLAN.md").read_text("utf-8")
        assert "Writer choices:" in plan
        result = "No findings."
    yield ResultMessage(session_id=session, result=result)""",
    ), "utf-8")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    made = repo.forge("story", "new", "PLAN", "Change small basket screen spacing")
    assert made.returncode == 0, made.stdout + made.stderr
    host.disconnect_round()
    interrupted = subprocess.run(
        [sys.executable, "-c", "from forge.planrun import main; raise SystemExit(main())", "PLAN"], cwd=repo.path,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "FORGE_RUNNER": "1"},
        capture_output=True, text=True, timeout=60,
    )
    assert interrupted.returncode == 1
    assert "Forge lost contact with the plan turn" in interrupted.stderr
    first_next = next(line for line in interrupted.stderr.splitlines() if line.startswith("Next:"))
    assert first_next == "Next: forge read PLAN"

    threads = repo.path / ".git/forge/threads"
    pending = threads / "story/PLAN.json"
    assert pending.is_file()
    old = threads / "fix/PLAN.json"
    if legacy:
        old.parent.mkdir(parents=True, exist_ok=True)
        pending.replace(old)

    read = repo.forge(*first_next.removeprefix("Next: forge ").split())
    assert read.returncode == 0, read.stdout + read.stderr
    folder = tmp_path / "repo-story-PLAN"
    assert "Writer choices:" in repo.git("show", "HEAD:plans/PLAN.md", cwd=folder)
    assert "No findings." in (folder / "plans/PLAN.read.md").read_text("utf-8")
    assert len((remote / "plan-turns.jsonl").read_text("utf-8").splitlines()) == 1
    assert not (local / "plan-turns.jsonl").exists()
