"""Choose and keep a builder through Forge's commands."""
import json
from pathlib import Path

import pytest

from test_antigravity_build import install_agy, work
from test_close import CLEAN, blocked, finding
from test_land import _agent, land  # noqa: F401
from test_close import env  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_multi_gh, _runner_exited, _runner_log, _wait_for, runner_cleanup,
)
from test_story import worktree
from test_task import story
from test_worker import calls

STORY = "FORGE-ITEMTOOL-1"
pytestmark = pytest.mark.platform


def test_1_work_and_land_keep_the_item_builder(land, monkeypatch):
    repo = land.repo
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    story(repo)
    repo.git("push", "-q", "origin", "story/BOARD")
    repo.write("forge.local.toml", 'workers = "claude"\n[models.build.antigravity]\n'
               'model = "gemini-4-neon"\neffort = "high"\n')
    for item in ("BOARD/HELP", "BOARD/API"):
        started = repo.forge("task", "start", item)
        assert started.returncode == 0, started.stderr
    output = work(repo, "BOARD/HELP", "--tool", "antigravity")
    assert "Building BOARD/HELP with Antigravity (gemini-4-neon, high) because the owner chose it for this item" in output
    assert "forge.local.toml: workers = claude, models.build" in output
    assert [(r["params"]["configId"], r["params"]["value"]) for r in calls(log)
            if r.get("method") == "session/set_config_option"] == [
                ("model", "gemini-4-neon"), ("thought_level", "high"),
            ]
    folder = worktree(repo, "task/BOARD-HELP")
    saved = repo.git("show", "HEAD:.factory/stories/BOARD/tasks/HELP.json", cwd=folder)
    assert json.loads(saved)["tool"] == "antigravity"
    land.reviews(blocked(finding("P1", "Missing help", "antigravity.txt")))
    repo.git("commit", "--allow-empty", "-qm", "Record worker proof", "-m",
             "Proof list:\n- 1: check: stub worker wrote the change", cwd=folder)
    closed = land.close("BOARD/HELP")
    assert "Missing help" in closed.stdout + closed.stderr
    assert "# Antigravity builds it" in repo.forge("next", cwd=folder).stdout
    assert "(gemini-4-neon, high)" in work(repo, "BOARD/HELP")
    repair = [r for r in calls(log) if r.get("method") == "session/prompt"][-1]
    assert "Missing help" in repair["params"]["prompt"][0]["text"]

    land.reviews(CLEAN)
    result = repo.forge("land", "BOARD/API", "--tool", "antigravity")
    assert "Building BOARD/API with Antigravity" in result.stdout
    assert "Closing BOARD/API." in result.stdout
    built = repo.forge("land", "BOARD/API", "--tool", "claude")
    assert "Closing BOARD/API." in built.stdout
    assert "Building BOARD/API" not in built.stdout
    api = worktree(repo, "task/BOARD-API")
    saved = repo.git("show", "HEAD:.factory/stories/BOARD/tasks/API.json", cwd=api)
    assert json.loads(saved)["tool"] == "claude"
    for items in (("--all",), ("BOARD/HELP", "BOARD/API")):
        result = repo.forge("land", *items, "--tool", "codex")
        assert result.returncode == 1
        assert result.stderr == "Give one change with --tool.\nNext: forge land <item> --tool <family>\n"


def test_2_start_saves_the_builder_before_the_runner_builds(land, tmp_path, monkeypatch, runner_cleanup):
    repo = land.repo
    log = install_agy(repo, monkeypatch)
    monkeypatch.setenv("STUB_AGY_COMMIT", "1")
    _agent(land)
    _install_multi_gh(land, tmp_path)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)
    started = repo.forge("fix", "start", "Fix a typo", "--done", "The typo is fixed",
                         "--slug", "fix-typo", "--tool", "antigravity")
    assert started.returncode == 0, started.stderr
    _wait_for(lambda: "Building fix-typo with Antigravity" in _runner_log(land))
    _wait_for(lambda: _runner_exited(tmp_path), detail=lambda: _runner_log(land))
    assert any(Path(r.get("cwd", "")).name == "repo-fix-fix-typo" for r in calls(log))
    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    story(repo)
    started = repo.forge("task", "start", "BOARD/HELP", "--tool", "antigravity")
    assert started.returncode == 0, started.stderr
    assert "because the owner chose it for this item" in work(repo, "BOARD/HELP")
    assert repo.forge("task", "start", "BOARD/HELP").returncode == 1
    started = repo.forge("task", "start", "BOARD/API", "--tool", "codex")
    assert started.returncode == 0, started.stderr
    api = worktree(repo, "task/BOARD-API")
    saved = repo.git("show", "HEAD:.factory/stories/BOARD/tasks/API.json", cwd=api)
    assert json.loads(saved)["tool"] == "codex"


def test_3_refusals_leave_branches_and_stopped_work_alone(land, monkeypatch):
    repo = land.repo
    story(repo)
    started = repo.forge("task", "start", "BOARD/HELP", "--tool", "claude")
    assert started.returncode == 0, started.stderr
    folder = worktree(repo, "task/BOARD-HELP")
    head = repo.git("rev-parse", "HEAD", cwd=folder)
    main = repo.git("rev-parse", "HEAD")
    repo.git("commit", "--allow-empty", "-qm", "Advance main")
    repo.git("push", "-q", "origin", "main")
    monkeypatch.setenv("CODEX_THREAD_ID", "test-coordinator")
    with monkeypatch.context() as context:
        context.setenv("XDG_DATA_HOME", str(repo.path.parent / "data-without-sdk"))
        missing = repo.forge("work", "BOARD/HELP", "--tool", "codex")
    assert missing.returncode == 1
    assert "Codex SDK" in missing.stderr and "forge doctor --fix" in missing.stderr
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head

    config = (repo.path / "forge.toml").read_text(encoding="utf-8")
    land.commit(repo.path, "forge.toml", config + 'codex_fast = "always"\n')
    repo.git("push", "-q", "origin", "main")
    with monkeypatch.context() as context:
        context.setenv("XDG_DATA_HOME", str(repo.path.parent / "data-without-sdk"))
        missing = repo.forge("fix", "start", "Fix a typo", "--done", "Fixed", "--tool", "codex")
    assert missing.returncode == 1
    assert "Codex SDK" in missing.stderr and "forge doctor --fix" in missing.stderr
    assert not repo.git("branch", "--list", "fix/*")

    repo.write("forge.local.toml", 'tools = "claude"\n')
    stopped = repo.path / ".git/forge/runner.json"
    stopped.parent.mkdir(parents=True, exist_ok=True)
    stopped.write_text(json.dumps({"stopped": ["BOARD/HELP"]}), encoding="utf-8")
    for command in (("land", "BOARD/HELP"), ("fix", "start", "Fix a typo", "--done", "Fixed"),
                    ("task", "start", "BOARD/API")):
        refused = repo.forge(*command, "--tool", "codex")
        assert refused.returncode == 1
        assert "forge.local.toml's tools is claude" in refused.stderr
    assert json.loads(stopped.read_text(encoding="utf-8"))["stopped"] == ["BOARD/HELP"]
    stopped.write_text("{}", encoding="utf-8")
    assert repo.git("rev-parse", "HEAD", cwd=folder) == head
    repo.git("worktree", "remove", str(folder))
    repo.git("update-ref", "refs/heads/task/BOARD-HELP", main, head)
    refused = repo.forge("work", "BOARD/HELP", "--tool", "codex")
    assert refused.returncode == 1
    assert "forge.local.toml's tools is claude" in refused.stderr
    assert repo.git("rev-parse", "task/BOARD-HELP") == main

    monkeypatch.setenv("AGY_BIN", str(repo.bin / "missing-agy"))
    refused = repo.forge("fix", "start", "Fix a typo", "--done", "Fixed", "--tool", "antigravity")
    assert refused.returncode == 1
    assert "Forge cannot run the Antigravity CLI (agy)." in refused.stderr
