"""A source checkout can run land and its hooks before its release is published."""
import json
import os
import shutil
import subprocess
import sys
import tomllib

import pytest

from conftest import ROOT, _install
from test_land import ITEM, _agent, _fix, _land, land  # noqa: F401
from test_close import env  # noqa: F401
from test_setup import _hook_commands, _version
from test_story import DOC, claude_plan, ready, setup

STORY = "checkout-forge-for-land-and-hooks"
pytestmark = pytest.mark.platform

# Fake the package index. Project runs execute real Forge from the selected checkout.
UV = """#!{python}
import os, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
if args[:3] != ["run", "--frozen", "--project"]:
    sys.exit("The requested Forge release has not been published.")
source = str(Path(args[3]) / "src")
os.environ["PYTHONPATH"] = source + os.pathsep + os.environ.get("PYTHONPATH", "")
sys.exit(subprocess.call([sys.executable, "-c",
    "from forge.cli import main; raise SystemExit(main())", *args[5:]]))
"""

UVX = """#!{python}
import subprocess, sys

if sys.argv[1:5] != ["-q", "--from", "symphony-forge=={version}", "forge"]:
    sys.exit("The package index has no such Forge release.")
sys.exit(subprocess.call([sys.executable, "-c",
    "from forge.cli import main; raise SystemExit(main())", *sys.argv[5:]]))
"""


def _source(top, repo, version):
    shutil.copytree(ROOT / "src/forge", top / "src/forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    packaging = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    for original, bundled in packaging["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"].items():
        target = top / "src" / bundled
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / original, target)
    (top / "src/forge/__init__.py").write_text(f'__version__ = "{version}"\n', "utf-8")
    (top / "uv.lock").touch()
    _install(repo.bin, "uv", UV.format(python=sys.executable))


def _item_source(land, where, version):
    land.repo.git("config", "core.excludesFile", str(land.tmp / "source-ignore"))
    (land.tmp / "source-ignore").write_text("/src/\n/uv.lock\n", "utf-8")
    _source(where, land.repo, version)


def test_1_land_from_main_uses_the_item_checkout_for_an_unpublished_release(land):
    repo = land.repo
    _agent(land)
    settings = (repo.path / "forge.toml").read_text("utf-8")
    version = "99.0.0"
    settings = settings.replace(_version(repo), f"v{version}")
    land.commit(repo.path, "forge.toml", settings + 'repo = "forge-source"\n')
    repo.git("push", "-q", "origin", "main")
    where = _fix(land, "working", worked=True)
    _item_source(land, where, version)

    done = _land(land)

    assert done.returncode == 0, done.stdout + done.stderr
    assert f"Merging {ITEM}." in done.stdout
    assert len(land.gh_calls("pr", "merge")) == 1


def test_3_land_all_uses_main_checkout_when_its_release_is_unpublished(land):
    repo = land.repo
    version = "99.0.0"
    settings = (repo.path / "forge.toml").read_text("utf-8")
    land.commit(repo.path, "forge.toml",
                settings.replace(_version(repo), f"v{version}") + 'repo = "forge-source"\n')
    _source(repo.path, repo, version)

    done = repo.forge("land", "--all")

    assert done.returncode == 0, done.stdout + done.stderr
    assert "Merged (0): none" in done.stdout


def test_4_close_regenerates_conflicted_files_with_the_unpublished_checkout_release(land):
    repo = land.repo
    settings = (repo.path / "forge.toml").read_text("utf-8") + 'repo = "forge-source"\n'
    old_pin = _version(repo)
    guide = "docs/commands.md"
    land.commit(repo.path, "forge.toml", settings)
    land.commit(repo.path, guide, "# Previous command list\n")
    repo.git("push", "-q", "origin", "main")
    where = _fix(land, "working", worked=True)
    land.commit(where, guide, "# Command list from this branch\n")
    land.commit(repo.path, guide, "# Command list from main\n")
    version = "99.0.0"
    land.commit(repo.path, "forge.toml", settings.replace(old_pin, f"v{version}"))
    repo.git("push", "-q", "origin", "main")
    _item_source(land, where, version)

    done = repo.forge("close", ITEM, cwd=where)

    assert done.returncode == 0, done.stdout + done.stderr
    assert "Ready:" in done.stdout
    repo.git("merge-base", "--is-ancestor", "origin/main", "HEAD", cwd=where)
    assert "`forge land" in (where / guide).read_text("utf-8")


@pytest.mark.skipif(os.name == "nt", reason="the generated hooks run under POSIX sh")
@pytest.mark.parametrize("boundary", ["approval", "pre-push"])
@pytest.mark.parametrize("kind", ["forge-source", "client"])
def test_2_source_hooks_run_compatible_forge_with_a_local_setting(
        repo, claude_payload, monkeypatch, boundary, kind):
    setup(repo, kind=kind)
    where = ready(repo, "SHOP")
    version = _version(repo).removeprefix("v")
    synced = repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    if kind == "forge-source":
        _source(where, repo, version)
    else:
        _install(repo.bin, "uvx", UVX.format(python=sys.executable, version=version))
    repo.write("forge.local.toml", 'reviews = "antigravity"\n')
    _install(repo.bin, "forge", f"#!{sys.executable}\nimport sys\n"
             'if sys.argv[1:] == ["--version"]:\n    print("forge v1.2.0")\n'
             'else:\n    sys.exit("This version of Forge does not support the local reviews setting.")\n')
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(repo.bin))

    if boundary == "approval":
        command = next(command for host, event, command in _hook_commands(where)
                       if host == ".claude/settings.json" and event == "PostToolUse")
        result = subprocess.run(["sh", "-c", command], cwd=where, capture_output=True, text=True,
                                input=json.dumps(claude_plan(claude_payload, DOC, cwd=where)),
                                timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Recorded the approval of" in result.stdout
    else:
        result = subprocess.run(["git", "push", "-q", "origin", "HEAD:refs/heads/story/SHOP"],
                                cwd=where, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        assert repo.git("ls-remote", "origin", "refs/heads/story/SHOP").split()[0] == repo.git(
            "rev-parse", "HEAD", cwd=where)
        blocked = subprocess.run(["git", "push", "origin", "HEAD:refs/heads/main"], cwd=where,
                                 capture_output=True, text=True, timeout=60)
        assert blocked.returncode != 0
        assert "main changes only through a merged pull request" in blocked.stderr
