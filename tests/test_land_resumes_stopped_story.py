"""forge land <STORY> resumes a manually stopped story plan and refuses invalid targets.

Test audit:
1. Protects the end-to-end command contract for resuming a manually stopped story on both
   new and upgraded repositories: `forge stop <STORY>` -> `forge next` -> `forge land <STORY>`
   (from both the main checkout and the story worktree, plus pre-upgrade minimal `runner.json`
   stop records), verifying the manual stop clears, the background runner restarts and produces
   observable planning and cold-read progress, synced guides describe the behavior, and invalid
   flags (`--tool`, `--note`) or unknown, dropped, and finished story keys refuse loudly.
2. Fails if `forge land` rejects plain story keys, fails to lift the stop or restart planning
   from either main or the story worktree, fails on upgraded repositories or legacy `runner.json`
   stop records, or accepts invalid flags or unknown/dropped/finished story keys.
3. Closest: `tests/test_runner_plans_a_story_to_approval.py::test_1_runner_plans_a_started_story_to_approval`
   proves background planning to approval, and `tests/test_runner_restart_repeats_nothing.py`
   proves `forge stop`/`forge land` for fixes. Neither tests `forge stop <STORY>` ->
   `forge next` -> `forge land <STORY>` for a plain story key on new and upgraded repos.
4. No production seam is needed; runs real `forge` subprocesses with provider stubs at
   the edge (`claude_agent_sdk` and `gh`).
"""
from __future__ import annotations

import json
import shutil

import pytest

from conftest import ROOT
from test_board_dependency_timelines import _land_fixture
from test_close import env  # noqa: F401 -- pytest fixture
from test_land import _agent, land  # noqa: F401 -- pytest fixture
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh,
    _install_process_tracker,
    _runner_exited,
    _wait_for,
    runner_cleanup,
)
from test_runner_plans_a_story_to_approval import _plan_stub, _reader_sequence
from test_runner_stops_one_item_and_tells_the_owner import _install_notifier
from test_story import approved_constitution, worktree

STORY = "cannot-resume-a-manually-stopped-story-p"


def _upgrade_adopted_repo(land) -> None:
    """Copy the earlier adopted client fixture onto main and upgrade it with forge sync."""
    repo = land.repo
    shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path, dirs_exist_ok=True)
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Adopt earlier Forge")
    _land_fixture(repo)

    repo.git("switch", "-qc", "fix/upgrade-client")
    repo.write(
        ".factory/fixes/upgrade-client.json",
        json.dumps({
            "kind": "fix",
            "branch": "fix/upgrade-client",
            "why": "Upgrade Forge",
            "done_when": "The client uses this release",
            "status": "started",
        }),
    )
    version = repo.forge("--version").stdout.split()[-1]
    config = repo.path / "forge.toml"
    upgraded_config = (
        config.read_text("utf-8")
        .replace('version = "v1.2.2"', f"version = {json.dumps(version)}")
        .replace('workers = "codex"', 'workers = "claude"\ntools = "claude"')
    )
    config.write_text(upgraded_config, encoding="utf-8")
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".claude", ".codex"):
        guide = (repo.path / host / "skills/forge/run-reference.md").read_text("utf-8")
        assert "forge land <STORY>" in guide

    repo.git("add", "-A")
    repo.git("commit", "-qm", "Upgrade Forge")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/upgrade-client")
    _land_fixture(repo)
    approved_constitution(repo)


def _turn_count(bin_dir) -> int:
    turns = bin_dir / "plan-turns.jsonl"
    if not turns.is_file():
        return 0
    return len([line for line in turns.read_text("utf-8").splitlines() if line.strip()])


@pytest.mark.platform
@pytest.mark.parametrize("repo_kind", ["new", "upgraded"])
def test_1_forge_land_resumes_manually_stopped_story_and_refuses_invalid_targets(
    land, tmp_path, monkeypatch, runner_cleanup, repo_kind,
):
    if repo_kind == "upgraded":
        _upgrade_adopted_repo(land)
    else:
        approved_constitution(land.repo)
        _agent(land, 'tools = "claude"\n')

    _install_multi_gh(land, tmp_path)
    _install_process_tracker(land, tmp_path)
    _install_notifier(land)
    bin_dir = _plan_stub(land)
    # Keep the story template intact while held so approval.waiting_digest stays valid.
    sdk_init = bin_dir / "claude_agent_sdk" / "__init__.py"
    sdk_init.write_text(
        sdk_init.read_text("utf-8").replace(
            'plan.write_text("# Change small basket screen spacing\\n<!-- interrupted -->\\n", "utf-8")',
            "pass",
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    monkeypatch.setenv("FORGE_HOST", "claude")
    monkeypatch.setenv("FORGE_CLAUDE_MODE", "sdk")

    created = land.repo.forge("story", "new", "PLAN", "Clarify basket spacing")
    assert created.returncode == 0, created.stdout + created.stderr
    folder = worktree(land.repo, "story/PLAN")
    doc = folder / "plans" / "PLAN.md"
    notes = folder / "plans" / "PLAN.read.md"
    _reader_sequence(bin_dir, folder, ["No findings.\n"])
    assert "<!--" in doc.read_text("utf-8") and not notes.exists()

    # Hold the planner mid-turn so `forge stop PLAN` stops a real planning run.
    monkeypatch.setenv("STUB_PLAN_HOLD", "1")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    woke = land.repo.forge("next")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(lambda: (bin_dir / "plan-held").exists(), timeout=60,
              detail=lambda: (land.repo.path / ".git/forge/runner.log").read_text("utf-8"))

    stopped = land.repo.forge("stop", "PLAN")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)

    runner_json = land.repo.path / ".git" / "forge" / "runner.json"
    assert "PLAN" in json.loads(runner_json.read_text("utf-8"))["stopped"]
    assert "<!--" in doc.read_text("utf-8") and not notes.exists()

    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    next_stopped = land.repo.forge("next")
    assert next_stopped.returncode == 0, next_stopped.stderr
    assert "PLAN needs you:" in next_stopped.stdout
    assert "You stopped this item." in next_stopped.stdout
    assert "Next: forge land PLAN" in next_stopped.stdout

    if repo_kind == "new":
        # Invalid options for story resume refuse loudly without lifting the stop.
        bad_tool = land.repo.forge("land", "PLAN", "--tool", "codex")
        assert bad_tool.returncode != 0
        assert "--tool" in bad_tool.stderr
        bad_note = land.repo.forge("land", "PLAN", "--note", "continue")
        assert bad_note.returncode != 0
        assert "PLAN" in json.loads(runner_json.read_text("utf-8"))["stopped"]

        # Unknown, dropped, and finished story keys refuse loudly.
        unknown = land.repo.forge("land", "NOPE")
        assert unknown.returncode != 0
        assert "There is no story NOPE here." in unknown.stderr

        drop_created = land.repo.forge("story", "new", "DROP", "Dropped story")
        assert drop_created.returncode == 0, drop_created.stdout + drop_created.stderr
        dropped = land.repo.forge("story", "drop", "DROP", "--because", "not needed")
        assert dropped.returncode == 0, dropped.stdout + dropped.stderr
        refused_drop = land.repo.forge("land", "DROP")
        assert refused_drop.returncode != 0
        assert "dropped" in refused_drop.stderr.casefold()

        done_rel = ".factory/stories/DONE/story.json"
        land.commit(land.repo.path, done_rel, json.dumps({"key": "DONE", "status": "done", "outcome": "Done"}))
        land.repo.git("push", "-q", "origin", "main")
        refused_done = land.repo.forge("land", "DONE")
        assert refused_done.returncode != 0
        assert "finished" in refused_done.stderr.casefold()

    # Resume unfinished planning: from main on a new repo, and from the story worktree on an upgraded repo.
    turns_before = _turn_count(bin_dir)
    monkeypatch.delenv("STUB_PLAN_HOLD", raising=False)
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    (bin_dir / "plan-held").unlink(missing_ok=True)
    resume_cwd = folder if repo_kind == "upgraded" else land.repo.path
    resumed = land.repo.forge("land", "PLAN", cwd=resume_cwd)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "Resumed story PLAN" in resumed.stdout
    assert "PLAN" not in json.loads(runner_json.read_text("utf-8"))["stopped"]

    _wait_for(lambda: notes.is_file() and "## Round 1" in notes.read_text("utf-8"), timeout=60,
              detail=lambda: (land.repo.path / ".git/forge/runner.log").read_text("utf-8"))
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    assert _turn_count(bin_dir) > turns_before
    assert "<!--" not in doc.read_text("utf-8")

    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    next_after = land.repo.forge("next")
    assert next_after.returncode == 0, next_after.stderr
    assert "You stopped this item." not in next_after.stdout

    if repo_kind == "upgraded":
        # Also verify a minimal pre-upgrade runner.json stop record resumes unfinished planning.
        legacy_created = land.repo.forge("story", "new", "LEGACY", "Resume legacy stop")
        assert legacy_created.returncode == 0, legacy_created.stdout + legacy_created.stderr
        legacy_folder = worktree(land.repo, "story/LEGACY")
        legacy_doc = legacy_folder / "plans" / "LEGACY.md"
        legacy_notes = legacy_folder / "plans" / "LEGACY.read.md"
        _reader_sequence(bin_dir, legacy_folder, ["No findings.\n"])
        assert "<!--" in legacy_doc.read_text("utf-8") and not legacy_notes.exists()

        runner_json.write_text(json.dumps({"stopped": ["LEGACY"], "told": {}}), encoding="utf-8")
        next_legacy = land.repo.forge("next")
        assert next_legacy.returncode == 0, next_legacy.stderr
        assert "Next: forge land LEGACY" in next_legacy.stdout

        legacy_turns_before = _turn_count(bin_dir)
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
        resumed_legacy = land.repo.forge("land", "LEGACY")
        assert resumed_legacy.returncode == 0, resumed_legacy.stdout + resumed_legacy.stderr
        assert "Resumed story LEGACY" in resumed_legacy.stdout
        assert "LEGACY" not in json.loads(runner_json.read_text("utf-8"))["stopped"]
        _wait_for(lambda: legacy_notes.is_file() and "## Round 1" in legacy_notes.read_text("utf-8"), timeout=60,
                  detail=lambda: (land.repo.path / ".git/forge/runner.log").read_text("utf-8"))
        _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
        assert _turn_count(bin_dir) > legacy_turns_before
        assert "<!--" not in legacy_doc.read_text("utf-8")
