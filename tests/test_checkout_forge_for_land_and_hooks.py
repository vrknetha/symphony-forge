"""A source checkout can run land and its hooks before its release is published."""
import json
import os
import shutil
import subprocess
import sys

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


def _source(top, repo, version):
    shutil.copytree(ROOT / "src/forge", top / "src/forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (top / "src/forge/__init__.py").write_text(f'__version__ = "{version}"\n', "utf-8")
    (top / "uv.lock").touch()
    _install(repo.bin, "uv", UV.format(python=sys.executable))


def test_1_land_from_main_uses_the_item_checkout_for_an_unpublished_release(land):
    repo = land.repo
    _agent(land)
    settings = (repo.path / "forge.toml").read_text("utf-8")
    version = "99.0.0"
    settings = settings.replace(_version(repo), f"v{version}")
    land.commit(repo.path, "forge.toml", settings + 'repo = "forge-source"\n')
    repo.git("push", "-q", "origin", "main")
    where = _fix(land, "working", worked=True)
    repo.git("config", "core.excludesFile", str(land.tmp / "source-ignore"))
    (land.tmp / "source-ignore").write_text("/src/\n/uv.lock\n", "utf-8")
    _source(where, repo, version)
    audit = where / "src/forge/templates/skills/test-audit/SKILL.md"
    audit.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / ".codex/skills/test-audit/SKILL.md", audit)

    done = _land(land)

    assert done.returncode == 0, done.stdout + done.stderr
    assert f"Merging {ITEM}." in done.stdout
    assert len(land.gh_calls("pr", "merge")) == 1


@pytest.mark.skipif(os.name == "nt", reason="the generated hooks run under POSIX sh")
@pytest.mark.parametrize("boundary", ["approval", "pre-push"])
def test_2_source_hooks_run_compatible_forge_with_a_local_setting(
        repo, claude_payload, monkeypatch, boundary):
    setup(repo)
    where = ready(repo, "SHOP")
    version = _version(repo).removeprefix("v")
    synced = repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    _source(where, repo, version)
    repo.write("forge.local.toml", 'reviews = "antigravity"\n')
    _install(repo.bin, "forge", f"#!{sys.executable}\n"
             'raise SystemExit("This version of Forge does not support the local reviews setting.")\n')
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
