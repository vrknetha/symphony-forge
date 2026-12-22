"""Prove the five release wheels work together from core-only and legacy-shim installs."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from aws_fakes import aws_calls, install_fake_aws
from test_companion_starters import install_core, installed_command
from test_release_branch import _enable_release, _remote, _set_status

STORY = "FORGE-COMPANIONS-1"
ROOT = Path(__file__).resolve().parents[1]
# CI captures this before conftest clears FORGE_* variables for each test.
WHEEL_DIR = os.environ.get("FORGE_TEST_WHEEL_DIR")


def _wheels(tmp_path: Path) -> Path:
    if WHEEL_DIR:
        return Path(WHEEL_DIR)
    dist = tmp_path / "wheels"
    dist.mkdir()
    for source in (ROOT, ROOT / "companions/starters", ROOT / "companions/ui", ROOT / "companions/aws",
                   ROOT / "companions/legacy-shim"):
        subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)], cwd=source,
                       check=True, capture_output=True, timeout=120)
    return dist


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="the AWS command stub requires a POSIX executable")
def test_4_built_wheels_support_core_and_all_companion_entry_points(repo, gh, tmp_path, monkeypatch):
    dist = _wheels(tmp_path)
    [core] = dist.glob("symphonyforge-[0-9]*.whl")
    [shim] = dist.glob("symphony_forge-[0-9]*.whl")
    version = core.name.split("-")[1]
    assert shim.name.split("-")[1] == version
    assert len(list(dist.glob(f"*-{version}-*.whl"))) == len(list(dist.glob("*.whl"))) == 5

    # The legacy symphony-forge shim exposes forge and forge-slack backed by symphonyforge.
    shim_env = {
        **os.environ,
        "UV_TOOL_DIR": str(tmp_path / "shim-tools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "shim-bin"),
        "UV_NO_CONFIG": "1",
    }
    override = tmp_path / "core-override.txt"
    override.write_text(f"symphonyforge @ {core.resolve().as_uri()}\n", encoding="utf-8")
    shim_install = subprocess.run(
        ["uv", "tool", "install", "--force", "--overrides", str(override), str(shim)],
        env=shim_env, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert shim_install.returncode == 0, shim_install.stdout + shim_install.stderr
    shim_python = (
        tmp_path / "shim-tools" / "symphony-forge"
        / ("Scripts" if os.name == "nt" else "bin")
        / ("python.exe" if os.name == "nt" else "python")
    )
    meta = subprocess.run(
        [
            str(shim_python), "-c",
            "import importlib.metadata as m, json; "
            "print(json.dumps({n: {'version': m.distribution(n).version, "
            "'requires': m.distribution(n).requires or [], "
            "'direct_url': json.loads(m.distribution(n).read_text('direct_url.json') or '{}')} "
            "for n in ('symphony-forge', 'symphonyforge')}))",
        ],
        env=shim_env, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert meta.returncode == 0, meta.stdout + meta.stderr
    installed = json.loads(meta.stdout)
    assert installed["symphony-forge"]["version"] == version
    assert installed["symphony-forge"]["direct_url"].get("url") == shim.resolve().as_uri()
    assert f"symphonyforge=={version}" in installed["symphony-forge"]["requires"]
    assert installed["symphonyforge"]["version"] == version
    assert installed["symphonyforge"]["direct_url"].get("url") == core.resolve().as_uri()
    shim_forge = tmp_path / "shim-bin" / ("forge.exe" if os.name == "nt" else "forge")
    shim_slack = tmp_path / "shim-bin" / ("forge-slack.exe" if os.name == "nt" else "forge-slack")
    assert shim_forge.is_file() and shim_slack.is_file()
    shim_version = subprocess.run(
        [str(shim_forge), "--version"], env=shim_env, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert shim_version.returncode == 0 and shim_version.stdout.strip().endswith(f"v{version}"), (
        shim_version.stdout + shim_version.stderr
    )
    shim_slack_help = subprocess.run(
        [str(shim_slack), "--help"], env=shim_env, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert shim_slack_help.returncode == 0, shim_slack_help.stdout + shim_slack_help.stderr
    assert "usage: forge-slack" in shim_slack_help.stdout
    assert "slack.toml" in shim_slack_help.stdout
    uvx_version = subprocess.run(
        ["uvx", "--isolated", "--no-config", "--overrides", str(override), "--from", str(shim), "forge", "--version"],
        env=shim_env, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert uvx_version.returncode == 0 and uvx_version.stdout.strip().endswith(f"v{version}"), (
        uvx_version.stdout + uvx_version.stderr
    )

    data = tmp_path / "data"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / ".claude"))
    for key in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(key, raising=False)
    run = installed_command(install_core(tmp_path, core), tmp_path, monkeypatch)
    clean = run("--version")
    assert clean.returncode == 0 and clean.stdout.strip().endswith(f"v{version}"), clean.stderr
    assert not (data / "forge/companions").exists()
    monkeypatch.setenv("UV_FIND_LINKS", str(dist))
    client, remote = tmp_path / "client", tmp_path / "client.git"
    repo.git("init", "-q", "-b", "main", str(client))
    repo.git("init", "-q", "--bare", "-b", "main", str(remote))
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')

    initialized = run("init", "--actions", "no", "--starter", "react", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert (client / "apps/api/src/app.module.ts").is_file()
    assert (data / "forge/companions/starters").is_dir()
    assert (data / "forge/companions/ui").is_dir()

    feature = run("task", "feature", "customers", "--one", "customer", "--field", "name:text", cwd=client)
    assert feature.returncode == 0, feature.stdout + feature.stderr
    assert (client / "apps/api/prisma/schema/customers.prisma").is_file()

    assert (client / ".codex/skills/impeccable/SKILL.md").is_file()
    config = client / "forge.toml"
    config.write_text('runners = "aws"\naws_account = "123456789012/ap-south-1"\n' +
                      config.read_text("utf-8"), "utf-8")
    repo.git("remote", "set-url", "origin", "https://github.com/acme/demo.git", cwd=client)
    gh.respond("api", "repos/acme/demo", stdout=json.dumps(
        {"id": 42, "full_name": "acme/demo", "private": True, "owner": {"type": "User"}}))
    install_fake_aws(repo.bin, {"region": "ap-south-1", "identity": {
        "Account": "123456789012", "Arn": "arn:aws:sts::123456789012:assumed-role/ForgeSetup/owner"}})
    node = repo.bin / "node"
    node.write_text("#!/bin/sh\necho v22.11.0\n", encoding="utf-8")
    node.chmod(0o755)

    setup = run("lanes", "--runners", "setup", "--budget", "50", "--email", "owner@example.com", cwd=client)
    assert setup.returncode == 0, setup.stdout + setup.stderr
    assert "Made the AWS stack forge-runners-42" in setup.stdout
    assert (data / "forge/companions/aws").is_dir()
    assert any(call[:2] == ["cloudformation", "create-stack"] for call in aws_calls(repo.bin))


def test_5_core_and_companion_jobs_select_their_own_cases():
    # Collection catches lost or overlapping assignments even if every job still runs some tests.
    groups = {
        "not forge_companion": ["test_companion_starters.py::test_3_core_closes_work_offline[close]"],
        "forge_starters": ["test_polish_parts.py::test_3_", "test_starter_lint_settings.py::test_1_",
                           "test_database_money.py::test_4_", "test_feature_command.py::test_2_"],
        "forge_setup": ["test_setup.py::test_28_", "test_live_adopt.py::test_4_"],
        "forge_ui": ["test_design_skills.py::test_9_"],
        "forge_aws": ["test_aws_setup.py::test_2_"],
        "forge_wheels": ["test_companion_release.py::test_4_"],
    }
    cases = [case for group in groups.values() for case in group]
    paths = sorted({"tests/" + case.split("::")[0] for case in cases})
    for marker, expected in groups.items():
        result = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", marker, *paths],
                                cwd=ROOT, text=True, capture_output=True, timeout=60)
        assert result.returncode == 0, result.stdout + result.stderr
        selected = [case for case in cases if "tests/" + case in result.stdout]
        assert selected == expected, marker


@pytest.mark.platform
def test_6_forge_tags_require_companion_proof_on_the_release_commit(repo, gh):
    _enable_release(repo, repo_name="forge-source")
    repo.write("companions/starters/pyproject.toml", "[build-system]\nrequires = []\n")
    repo.write("src/forge/release-notes/v2.0.0.md",
               "# Forge v2.0.0\n\n## What changes for client repos\n\n- A change. Nothing to do.\n")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Add the companion release marker and notes")
    repo.git("-c", f"core.hooksPath={repo.path.parent / 'no-hooks'}", "push", "-q", "origin",
             "HEAD:refs/heads/main")
    target = repo.git("rev-parse", "HEAD")
    _set_status(gh, target, "success")

    missing = repo.forge("release", "v2.0.0")
    assert missing.returncode != 0 and "no green companion test run" in missing.stderr
    assert "run the Starter smoke workflow for this release commit" in missing.stderr
    assert _remote(repo, "refs/tags/v2.0.0") is None

    _set_status(gh, target, "success", companion="success")
    released = repo.forge("release", "v2.0.0")
    assert released.returncode == 0, released.stdout + released.stderr
    assert _remote(repo, "refs/tags/v2.0.0")
    assert _remote(repo, "refs/heads/production") == target

    repo.write("companions/starters/pyproject.toml", "# v2.0.1 companion release\n")
    repo.write("src/forge/release-notes/v2.0.1.md",
               "# Forge v2.0.1\n\n## What changes for client repos\n\n- A change. Nothing to do.\n")
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Prepare the next release")
    repo.git("-c", f"core.hooksPath={repo.path.parent / 'no-hooks'}", "push", "-q", "origin",
             "HEAD:refs/heads/main")
    next_target = repo.git("rev-parse", "HEAD")
    # A skipped companion status job publishes no status for this commit.
    _set_status(gh, next_target, "success")
    older = repo.forge("release", "v2.0.1")
    assert older.returncode != 0 and "no green companion test run" in older.stderr
    assert _remote(repo, "refs/tags/v2.0.1") is None
    _set_status(gh, next_target, "success", companion="failure")
    failed = repo.forge("release", "v2.0.1")
    assert failed.returncode != 0 and "The companion test run on the release commit failed." in failed.stderr
    assert _remote(repo, "refs/tags/v2.0.1") is None
