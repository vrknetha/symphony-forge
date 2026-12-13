"""New work starts at the published default while preserving local edits."""

import json
import shutil
import sys
import tomllib
from pathlib import Path

from conftest import FORGE_SHIM, _install
from test_close import env  # noqa: F401
from test_land import land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _idle_macos_memory, _install_process_tracker, _runner_exited, _runner_log, _wait_for,
    runner_cleanup,  # noqa: F401
)
from test_runner_plans_a_story_to_approval import _plan_stub, _reader_sequence
from test_tools_session_hold import Session

STORY = "new-stories-branch-from-the-local-defaul"
SOURCE = Path(__file__).resolve().parents[1]
IGNORE_CACHE = shutil.ignore_patterns("__pycache__")


def _old_reader(tmp_path):
    old = tmp_path / "old-install"
    shutil.copytree(SOURCE / "src" / "forge", old / "forge", ignore=IGNORE_CACHE)
    parser = old / "forge" / "state" / "settings.py"
    source = parser.read_text("utf-8")
    setting = '"cold_read_rounds": int, '
    assert setting in source, "The old reader fixture must omit the published setting"
    parser.write_text(source.replace(setting, "", 1), "utf-8")
    return old


def _use_reader(repo, source):
    _install(repo.bin, "forge", FORGE_SHIM.format(python=sys.executable, src=source.as_posix()))


def _publish_reader(repo, tmp_path):
    peer = tmp_path / "publisher"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(peer))
    shutil.copytree(SOURCE / "src" / "forge", peer / "src" / "forge", ignore=IGNORE_CACHE)
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        shutil.copyfile(SOURCE / name, peer / name)
    package = tomllib.loads((peer / "pyproject.toml").read_text("utf-8"))
    for name in package["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]:
        target = peer / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, target)
    with (peer / "forge.toml").open("a", encoding="utf-8") as published:
        published.write("cold_read_rounds = 1\n")
    repo.git("add", ".", cwd=peer)
    repo.git("commit", "-qm", "Publish the setting with its reader", cwd=peer)
    repo.git("push", "-q", "origin", "main", cwd=peer)
    return repo.git("rev-parse", "HEAD", cwd=peer)


def test_1_new_story_and_independent_fix_start_at_the_fetched_default(repo, tmp_path, monkeypatch):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\ntools = "claude"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Configure Forge")
    repo.git("push", "-q", "origin", "main")
    before = repo.git("rev-parse", "HEAD")

    published = _publish_reader(repo, tmp_path)
    edits = repo.write("README.md", "Keep this draft.\n")
    _use_reader(repo, _old_reader(tmp_path))

    (repo.bin / "sitecustomize.py").write_text("import os\nos.getloadavg = lambda: (0, 0, 0)\n", "utf-8")
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_SESSION_ID", "published-default")
    owner = Session(repo, tmp_path / "intake-host", "claude-published-default")
    try:
        offered = owner.forge("start", "Correct another greeting")
        assert offered.returncode == 0, offered.stdout + offered.stderr
        offer = json.loads(offered.stdout)
        intake = owner.forge("handback", offer["target"], "--round", str(offer["round"]),
                             "--subagent", "idea-explorer", "--text",
                             "Lane: fix\nReason: The change is small.\nWhy: Fix the other greeting\n"
                             "Done: The other greeting is correct.\nKind: mechanical")
    finally:
        owner.close()
    story = repo.forge("story", "new", "FRESH", "Start a fresh story")
    fix = repo.forge("fix", "start", "Start a fresh fix", "--done", "The greeting is correct.")
    assert all(result.returncode == 0 for result in (story, fix, intake)), {
        name: result.stdout + result.stderr for name, result in
        (("story new", story), ("fix start", fix), ("start", intake)) if result.returncode
    }
    for branch in ("story/FRESH", "fix/start-a-fresh-fix", "fix/fix-the-other-greeting"):
        assert repo.git("rev-parse", f"{branch}^") == published
    assert repo.git("show", "story/FRESH:plans/FRESH.md").startswith("# Start a fresh story")
    assert repo.git("rev-parse", "HEAD") == before
    assert edits.read_text("utf-8") == "Keep this draft.\n"


def test_2_background_planning_uses_code_that_reads_published_settings(land, tmp_path, monkeypatch):
    repo = land.repo
    bin_dir = _plan_stub(land)
    settings = repo.path / "forge.toml"
    land.commit(repo.path, "forge.toml", settings.read_text("utf-8")
                + '\nrepo = "forge-source"\ntools = "claude"\n')
    repo.git("push", "-q", "origin", "main")
    old = _old_reader(tmp_path)
    _install_process_tracker(land, tmp_path, old)
    _idle_macos_memory(repo)
    # Let each child import the Forge selected by its launch command.
    tracking = repo.bin / "sitecustomize.py"
    tracking.write_text(tracking.read_text("utf-8").replace(
        "('forge.runner', 'forge.cli', 'forge.planrun')", "('forge.runner',)"), "utf-8")

    _publish_reader(repo, tmp_path)
    repo.git("fetch", "-q", "origin", "main")

    started = repo.forge("story", "new", "FRESH", "Plan readable basket spacing")
    assert started.returncode == 0, started.stdout + started.stderr
    tree = tmp_path / "repo-story-FRESH"
    _reader_sequence(bin_dir, tree, ["No findings.\n"])
    # Isolate the runner contract from the story branch-base contract.
    repo.git("merge", "-q", "--no-edit", "origin/main", cwd=tree)
    edits = repo.write("README.md", "Keep local notes.\n")
    _use_reader(repo, old)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    woke = repo.forge("lanes")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60, detail=lambda: _runner_log(land))
    assert "Write the plan for FRESH" in repo.git("log", "--format=%s", cwd=tree), _runner_log(land)
    assert edits.read_text("utf-8") == "Keep local notes.\n"
