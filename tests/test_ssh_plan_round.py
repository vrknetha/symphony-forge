"""The runner uses the SSH planner and keeps local edits when a result arrives late.

The local restart case cannot catch laptop-only routing or a stale SSH result
replacing a saved edit. Only SSH and the model provider are replaced.
"""
import json
import os

import pytest

from ssh_host import setup_machine
from test_close import env  # noqa: F401
from test_codex_worker import sdk_data  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_plans_a_story_to_approval import (
    READ_NOTE, _install_multi_gh, _install_process_tracker, _plan_stub,
    _runner_exited, _runner_pids, _wait_for, runner_cleanup,
)
from test_story import approved_constitution

STORY = "REMOTE-2"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="the stand-in SSH host runs shell scripts")
def test_5_the_host_writes_and_updates_a_plan_without_overwriting_an_owner_edit(
    land, tmp_path, monkeypatch, sdk_data, runner_cleanup,
):
    approved_constitution(land.repo)
    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _agent(land, 'tools = "claude"\nboxes = "ssh"\n')
    host, _ = setup_machine(land.repo, monkeypatch, sdk_data, claude=True)
    local_bin = _plan_stub(land)
    remote_bin = _plan_stub(land, bin_dir=host.home / ".local/bin")
    sdk = remote_bin / "claude_agent_sdk/__init__.py"
    sdk.write_text(sdk.read_text("utf-8").replace(
        '        content = notes.read_text("utf-8")',
        '''        if not (here / "answer-release").exists():
            (here / "answer-waiting").touch()
            for _ in range(1500):
                if (here / "answer-release").exists():
                    break
                await asyncio.sleep(.02)
            else:
                raise RuntimeError("the test did not release the answer")
        Path("remote-only.txt").write_text("This file stays on the host.", "utf-8")
        content = notes.read_text("utf-8")''',
    ).replace(
        '    yield ResultMessage(session_id=session, result=result)',
        f'''    if options.permission_mode == "plan":
        plan = Path("plans/PLAN.md").read_text("utf-8")
        result = "No findings." if "Choices made while answering notes:" in plan else {READ_NOTE!r}
    yield ResultMessage(session_id=session, result=result)''',
    ), "utf-8")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    made = land.repo.forge("story", "new", "PLAN", "Change small basket screen spacing")
    assert made.returncode == 0, made.stdout + made.stderr
    folder = tmp_path / "repo-story-PLAN"
    doc, notes = folder / "plans/PLAN.md", folder / "plans/PLAN.read.md"
    monkeypatch.delenv("FORGE_NO_RUNNER")

    def wake():
        count = len(_runner_pids(tmp_path))
        result = land.repo.forge("next")
        assert result.returncode == 0, result.stdout + result.stderr
        _wait_for(lambda: len(_runner_pids(tmp_path)) > count, timeout=20)

    release = remote_bin / "answer-release"
    wake()
    try:
        _wait_for((remote_bin / "answer-waiting").exists, timeout=30)
        assert "| PLAN | Adjust spacing |" in land.repo.git("show", "HEAD:plans/PLAN.md", cwd=folder)
        assert READ_NOTE.splitlines()[0] in notes.read_text("utf-8")
        with doc.open("a", encoding="utf-8") as plan:
            plan.write("\nPerson added: Keep this answer.\n")
    finally:
        release.touch()
    _wait_for(lambda: _runner_exited(tmp_path), timeout=45)
    log = (land.repo.path / ".git/forge/runner.log").read_text("utf-8")
    assert "Forge kept the local version." in log
    turns = [json.loads(line) for line in (remote_bin / "plan-turns.jsonl").read_text("utf-8").splitlines()]
    assert [turn["step"] for turn in turns] == [
        "Write the plan for PLAN.", "Answer the cold read for PLAN.", "Answer the cold read for PLAN.",
    ]
    assert "Person added: Keep this answer." in turns[-1]["plan_before"]
    assert "Person added: Keep this answer." in doc.read_text("utf-8")
    assert "Disposition: keep" in notes.read_text("utf-8")
    assert not (folder / "remote-only.txt").exists()
    assert not (local_bin / "plan-turns.jsonl").exists()
    assert not json.loads((folder / ".factory/stories/PLAN/story.json").read_text("utf-8")).get("approval")
