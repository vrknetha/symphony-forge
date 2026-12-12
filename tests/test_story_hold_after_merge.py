"""Find the hold commands and keep an eligible part idle until resume."""

from pathlib import Path

import pytest

from test_land import _agent
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN, _approve, _human_merge, _install_multi_gh, _runner_exited,
    _runner_log, _setup_two_part_story, _wait_for, land, runner_cleanup,
)
from test_close import env

STORY = "the-client-could-not-tell-that-forge-sto"


def test_1_story_drop_help_explains_hold_and_resume(repo):
    result = repo.forge("story", "drop", "--help")
    assert result.returncode == 0, result.stderr
    lines = [" ".join(line.split()) for line in result.stdout.splitlines()]
    assert "--later Hold the story and pause its remaining parts." in lines, result.stdout
    assert "--undo Resume a held story or restore a dropped story." in lines, result.stdout


@pytest.mark.platform
def test_2_next_explains_hold_and_runner_resumes_after_undo(
    land, tmp_path, monkeypatch, claude_payload,
):
    repo = land.repo
    key = "SHOP-1"
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NETWORK_RETRY_WAIT", "0")
    _install_multi_gh(land, tmp_path)
    _agent(land)
    folder = _setup_two_part_story(land, key=key)
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    first = repo.forge("task", "start", f"{key}/ONE")
    assert first.returncode == 0, first.stdout + first.stderr
    part = Path(first.stdout.splitlines()[0].rsplit(" in ", 1)[1])
    land.commit(part, "one.txt", "First part shipped\n", "Build the first part")
    branch = f"task/{key}-ONE"
    repo.git("push", "-q", "origin", branch, cwd=part)
    _human_merge(land, tmp_path, branch)
    repo.git("fetch", "-q", "origin", "main")
    eligible = repo.forge("next")
    assert eligible.returncode == 0, eligible.stdout + eligible.stderr
    assert f"Next: forge task start {key}/TWO" in eligible.stdout, eligible.stdout

    held = repo.forge("story", "drop", key, "--later")
    assert held.returncode == 0, held.stdout + held.stderr
    upcoming = repo.forge("next")
    assert upcoming.returncode == 0, upcoming.stdout + upcoming.stderr

    monkeypatch.delenv("FORGE_NO_RUNNER")
    woke = repo.forge("lanes")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(lambda: _runner_exited(tmp_path), detail=lambda: _runner_log(land))
    log = _runner_log(land)
    assert f"[task start {key}/TWO]" not in log, log
    assert not repo.git("branch", "--list", f"task/{key}-TWO")

    restored = repo.forge("story", "drop", key, "--undo")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    woke = repo.forge("lanes")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    merged = repo.bin / f"merged-task-{key}-TWO"
    _wait_for(lambda: merged.exists() and _runner_exited(tmp_path),
              timeout=45.0, detail=lambda: _runner_log(land))

    hold_lines = (f"Two-part story is held for later.\nNext: forge story drop {key} --undo\n"
                  f"Hold a story with forge story drop {key} --later.")
    assert hold_lines in upcoming.stdout, upcoming.stdout
