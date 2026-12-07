"""New work starts at the published default while preserving local edits."""

import shutil
import tomllib
from pathlib import Path

from test_close import env  # noqa: F401
from test_land import land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    _install_process_tracker, _runner_exited, _runner_log, _wait_for, runner_cleanup,  # noqa: F401
)
from test_runner_plans_a_story_to_approval import _plan_stub

STORY = "new-stories-branch-from-the-local-defaul"


def test_1_new_story_and_independent_fix_start_at_the_fetched_default(repo, tmp_path):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "forge-source"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Configure Forge")
    repo.git("push", "-q", "origin", "main")
    before = repo.git("rev-parse", "HEAD")

    peer = tmp_path / "publisher"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(peer))
    with (peer / "forge.toml").open("a", encoding="utf-8") as settings:
        settings.write("cold_read_rounds = 1\n")
    repo.git("commit", "-qam", "Publish new reader settings", cwd=peer)
    repo.git("push", "-q", "origin", "main", cwd=peer)
    published = repo.git("rev-parse", "HEAD", cwd=peer)
    edits = repo.write("README.md", "Keep this draft.\n")

    for args, branch in [
        (("story", "new", "FRESH", "Start a fresh story"), "story/FRESH"),
        (("fix", "start", "Start a fresh fix", "--done", "The greeting is correct."),
         "fix/start-a-fresh-fix"),
    ]:
        started = repo.forge(*args)
        assert started.returncode == 0, started.stdout + started.stderr
        assert repo.git("rev-parse", f"{branch}^") == published
    assert repo.git("rev-parse", "HEAD") == before
    assert edits.read_text("utf-8") == "Keep this draft.\n"


def test_2_background_planning_uses_code_that_reads_published_settings(land, tmp_path, monkeypatch):
    repo = land.repo
    _plan_stub(land)
    settings = repo.path / "forge.toml"
    land.commit(repo.path, "forge.toml", settings.read_text("utf-8") + '\nrepo = "forge-source"\n')
    repo.git("push", "-q", "origin", "main")
    source = Path(__file__).resolve().parents[1]
    old = tmp_path / "old-install"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(source / "src" / "forge", old / "forge", ignore=ignore)
    parser = old / "forge" / "repo.py"
    parser.write_text(parser.read_text("utf-8").replace('"cold_read_rounds": int, ', ""), "utf-8")
    _install_process_tracker(land, tmp_path, old)
    # Let each child import the Forge selected by its launch command.
    tracking = repo.bin / "sitecustomize.py"
    tracking.write_text(tracking.read_text("utf-8").replace(
        "('forge.runner', 'forge.cli', 'forge.planrun')", "('forge.runner',)"), "utf-8")

    peer = tmp_path / "publisher"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(peer))
    shutil.copytree(source / "src" / "forge", peer / "src" / "forge", ignore=ignore)
    for name in ("pyproject.toml", "uv.lock", "README.md"):
        shutil.copyfile(source / name, peer / name)
    package = tomllib.loads((peer / "pyproject.toml").read_text("utf-8"))
    for name in package["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]:
        target = peer / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)
    with (peer / "forge.toml").open("a", encoding="utf-8") as published:
        published.write("cold_read_rounds = 1\n")
    repo.git("add", ".", cwd=peer)
    repo.git("commit", "-qm", "Publish the setting with its reader", cwd=peer)
    repo.git("push", "-q", "origin", "main", cwd=peer)
    repo.git("fetch", "-q", "origin", "main")

    started = repo.forge("story", "new", "FRESH", "Plan readable basket spacing")
    assert started.returncode == 0, started.stdout + started.stderr
    tree = tmp_path / "repo-story-FRESH"
    # Isolate the runner contract from the story branch-base contract.
    repo.git("merge", "-q", "--no-edit", "origin/main", cwd=tree)
    edits = repo.write("README.md", "Keep local notes.\n")
    launcher = repo.bin / "forge"
    launcher.write_text(
        f"#!/usr/bin/env python3\nimport sys\nsys.path.insert(0, {old.as_posix()!r})\n"
        "from forge.cli import main\nraise SystemExit(main())\n", "utf-8")
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.delenv("FORGE_NO_RUNNER")
    woke = repo.forge("lanes")
    assert woke.returncode == 0, woke.stdout + woke.stderr
    _wait_for(lambda: _runner_exited(tmp_path), timeout=60)
    assert "Write the plan for FRESH" in repo.git("log", "--format=%s", cwd=tree), _runner_log(land)
    assert edits.read_text("utf-8") == "Keep local notes.\n"
