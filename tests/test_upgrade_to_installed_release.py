"""Upgrade to the installed release while a real read holds a machine lane.

Test-audit: protects upgrade completion without reinstalling a live release and
repairs an older published task record in the same upgrade. The installed
board must also show tokens from a pull request merged before the upgrade.
Existing board cases cannot catch data lost in this journey. Use the real
commands and the historical GitHub edge, with no production seam.

Pull request base audit: Extend `test_1_upgrade_to_installed_release_continues_during_runs` to
protect the generated test step's event base after an upgrade from v1.0.0. If sync keeps the old
workflow, the test step cannot select tests from the pull request's checked base. This test owns the
real upgrade path, while the fresh-client workflow test covers setup. No production seam is needed.

Queue delivery audit:
1. Protect the approved story part's presence in the queue after upgrading and both generated host
   guides' move instructions.
2. A release could update its guides but omit the shared queue command or lose the existing part.
3. Extend `test_1_upgrade_to_installed_release_continues_during_runs`; its current assertions cover
   release history and guide sync, not the live queue.
4. No production seam is needed; use the real upgraded command and GitHub test edge.

Installed dispatch audit:
1. Protect saved queue order and owner holds when the upgraded runner starts waiting parts.
2. Losing the saved order starts the first plan row first. Losing holds starts the held part.
3. Extend the existing upgrade journey. Its queue display and orphan recovery do not start
   multiple waiting parts from an approved plan.
4. Use the existing installed launcher, runner log, and GitHub stub without a production seam.

Unfinished-work recovery audit:
1. Protect reclassification and recovery of an existing parked item with a stale Forge pin after
   upgrading to the installed release, and verify the updated stops/questions/teammate-recovery guide.
2. A release could ship the new guide without reclassifying legacy runner.json parks on upgrade.
3. Extend `test_1_upgrade_to_installed_release_continues_during_runs`; it owns the earlier-to-installed
   upgrade journey while fresh-repo tests own setup and adoption.
4. No production seam is needed; use the real installed binary and Git/GitHub test edge.

Orphan runner recovery audit:
1. Protect automatic runner pickup of worktree-less pre-upgrade work on the first eligible runner
   pass after the merged upgrade reaches the local default branch, without `forge next` or a new
   start, while excluding the upgrade's own fix and shipping the setup/upgrade guide text.
2. A release could omit the upgrade pin boundary, skip shared inventory pickup on the first pass
   after upgrade, or pick up the upgrade's own fix.
3. Extend `test_1_upgrade_to_installed_release_continues_during_runs`; it owns the earlier-to-installed
   upgrade journey while `tests/test_orphan_runner.py` owns fresh-repo setup.
4. No production seam is needed; use the real installed runner and Git/GitHub test edge.

Review-cause board summary audit:
1. Protect safe reading of pre-upgrade legacy review records (excluding ambiguous mechanical-to-model
   transitions while retaining confirmed clean-to-clean model repeats as unattributed) and accurate
   attribution of post-upgrade repeat close reviews in `forge board --json`.
2. An upgrade could miscount pre-upgrade mechanical reviews as repeats or drop cause attribution on
   post-upgrade repeat reviews.
3. Extend `test_1_upgrade_to_installed_release_continues_during_runs`; it owns the earlier-to-installed
   upgrade journey while `tests/test_review_cause.py` owns fresh-repo setup.
4. No production seam is needed; use the real installed `forge close` and `forge board --json`.

Escaped regressions board summary audit:
1. Protect reading pre-upgrade `.factory/fixes/*.json` records without a `regression` field, syncing
   the `--regression-of` / Confirmed regressions guides, and reporting a post-upgrade linked
   regression in `forge board --json`.
2. An upgrade could omit the regression guide updates, fail on legacy fix records without
   `regression`, or fail to report post-upgrade confirmed escapes on the board.
3. Extend `test_1_upgrade_to_installed_release_continues_during_runs`; it owns the earlier-to-installed
   upgrade journey while `tests/test_escapes.py` owns fresh-repo setup and board metric cases.
4. No production seam is needed; use the real installed `forge fix start` and `forge board --json`.

On-demand ask guide upgrade audit:
1. Protect syncing the updated `forge ask` on-demand wording into `SKILL.md` and `settings-reference.md`
   when upgrading an existing repo from an earlier release.
2. An upgrade could leave stale "in an agent place" guide text in existing repos.
3. Extend `test_1_upgrade_to_installed_release_continues_during_runs`; it owns the earlier-to-installed
   upgrade journey while `tests/test_ask_runs_on_demand_without_queue.py` owns fresh-repo and runtime proofs.
4. No production seam is needed; inspect the synced guides produced by the real upgrade command.
"""

import hashlib
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from types import SimpleNamespace

from claude_plugin_stub import _claude, _state
from conftest import REAL_UV, ROOT, Repo, _install
from guide_text import release_appendix
from installed_release import installed_target_release, uv_no_index_config  # noqa: F401 -- pytest discovers the imported fixture here
from test_close import CLEAN, GREEN, STORY_DOC, approve_story, blocked, body, env, finding  # noqa: F401 -- pytest discovers the imported env fixture here
from test_database_boundary_delivery import assert_boundary_guides
from test_escapes import assert_regression_brief, assert_regression_guides
from test_fix_agent_runs_wait_in_line import _other_repo, _until
from test_board_after_upgrade import NOW, History
from test_first_start_survives_history_changes import (
    assert_rewritten_published_task_start, prepare_rewritten_published_task,
)
from test_lanes_agents import finish, hold_agents, start
from test_recorded_wait_and_resume_times import start_tracked_fix
from test_worker import calls, install_claude
from test_runner_moves_approved_work_to_merge import (  # noqa: F401 -- pytest fixture import
    _lock_is_free,
    _runner_exited,
    _runner_lock,
    _wait_for,
    runner_cleanup,
)
from test_runner_wait_for_stop import assert_unfinished_work_guide
from test_story import worktree
from test_subagent_roles import _settings
from test_board_server import (
    assert_released_history, assert_released_http, capture_board, get, live,
    released_story_and_fix,
)
from test_upgrade_command import (
    MARK, Upgrade, assert_ready, ours, release_run, unsynced_up, up as upgrade,
)  # noqa: F401
from test_setup import _fresh_client

STORY = "upgrade-no-install-no-refusal"


def _restrict_private_path(path: Path, *, is_dir: bool) -> None:
    if os.name != "nt":
        os.chmod(path, 0o700 if is_dir else 0o600)
        return
    subprocess.run(
        [
            sys.executable, "-c",
            "from pathlib import Path; from forge.slack_platform import restrict_private_path; "
            f"restrict_private_path(Path({str(path)!r}), is_dir={is_dir!r})",
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


@pytest.mark.platform
@pytest.mark.parametrize("starter", ["react", "python"], ids=["typescript", "python"])
def test_2_earlier_starter_repos_upgrade_and_sync_with_the_installed_ui_wheel(
        upgrade, installed_target_release, starter, tmp_path, monkeypatch):
    """The target wheel restores UI skills and explicit sync reuses them offline."""
    home = tmp_path / "home"
    home.mkdir()
    for variable in ("HOME", "USERPROFILE", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
        monkeypatch.setenv(variable, str(home))

    client, initialized = _fresh_client(
        upgrade.repo, upgrade.env.gh, tmp_path, "--starter", starter)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    stale_audit = "Older test-audit guidance.\n"
    for host in (".claude", ".codex"):
        (client / host / "skills/test-audit/SKILL.md").write_text(
            stale_audit, encoding="utf-8")
    client_repo = upgrade.repo.at(client)
    config = client / "forge.toml"
    original_settings = config.read_text(encoding="utf-8")
    previous_settings, edits = re.subn(
        r'^version = ".*"$', 'version = "v1.2.58"', original_settings, count=1, flags=re.M)
    assert edits == 1
    config.write_text(previous_settings, encoding="utf-8")

    # Requiring a missing managed web skill makes the installed UI companion participate in
    # the release sync for each existing starter stack.
    for host in (".claude", ".codex"):
        skill = client / host / "skills" / "animate"
        assert (skill / "SKILL.md").is_file(), f"{starter} did not select the web skills"
        shutil.rmtree(skill)

    app_files = {path.relative_to(client): path.read_bytes()
                 for root in ("apps", "libs")
                 for path in (client / root).rglob("*") if path.is_file()}
    root_files = {path.name: path.read_bytes() for path in client.iterdir()
                  if path.is_file() and path.name in {
                      "package.json", "pnpm-lock.yaml", "package-lock.json", "yarn.lock",
                      "bun.lockb", "uv.lock", "pyproject.toml"}}
    settings_paths = [".codex/config.toml", ".codex/hooks.json", ".claude/settings.json"]
    settings_files = {path: (client / path).read_bytes() for path in settings_paths
                      if (client / path).is_file()}
    workflow_files = {path.relative_to(client): path.read_bytes()
                      for path in (client / ".github/workflows").rglob("*") if path.is_file()}

    client_repo.git("add", "-A", cwd=client)
    client_repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "commit", "-q", "-m",
                    "Pin the earlier Forge release", cwd=client)
    client_repo.git("-c", f"core.hooksPath={tmp_path / 'no-hooks'}", "push", "-q", "origin", "main",
                    cwd=client)

    isolated_data = upgrade.repo.bin.parent / "data"
    cache = isolated_data / "forge/companions/ui" / installed_target_release["version"].removeprefix("v")
    monkeypatch.setenv("XDG_DATA_HOME", str(isolated_data))
    monkeypatch.setenv("UV_CONFIG_FILE", uv_no_index_config(tmp_path))
    monkeypatch.setenv("UV_FIND_LINKS", str(installed_target_release["feed"]))
    monkeypatch.setenv("FORGE_TEST_RELEASE_SITE", str(installed_target_release["site"]))
    monkeypatch.setenv("FORGE_TEST_RELEASE_VERSION", installed_target_release["version"])
    client_repo.enable_sdks()
    upgrade.env.reviews(CLEAN)
    upgrade.env.checks(GREEN)

    name = f"upgrade-forge-to-{installed_target_release['version'].replace('.', '-')}"
    client_upgrade = Upgrade(upgrade.env, tmp_path)
    client_upgrade.repo = client_repo
    client_upgrade.folder = tmp_path / f"{client.name}-fix-{name}"
    client_upgrade.version = "v1.2.58"
    # The existing release launcher supplies the earlier caller. Keep its executable on PATH until
    # upgrade installs the built target wheel over the same uv tool location.
    historical = subprocess.run(
        [sys.executable, str(upgrade.repo.bin / "uv"), *release_run("v1.2.58", "--version")],
        cwd=client, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert historical.returncode == 0, historical.stdout + historical.stderr
    tool_bin = tmp_path / "uvbin"
    tool_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tool_bin))
    _install(
        tool_bin, "uvx",
        f"#!{sys.executable}\nimport subprocess, sys\n"
        "args = [arg for arg in sys.argv[1:] if arg != '-q']\n"
        f"sys.exit(subprocess.run([sys.executable, {str(upgrade.repo.bin / 'uv')!r}, 'tool', 'run', *args]).returncode)\n",
    )
    old_launcher = tmp_path / "releases/v1.2.58/forge"
    shutil.copy2(old_launcher, tool_bin / "forge")
    if os.name == "nt":
        shutil.copy2(old_launcher.with_suffix(".cmd"), tool_bin / "forge.cmd")
    forge_slack_name = "forge-slack.exe" if os.name == "nt" else "forge-slack"
    forge_name = "forge.exe" if os.name == "nt" else "forge"
    assert not (tool_bin / forge_slack_name).exists()

    # Let forge upgrade's real `uv tool install` step update `tmp_path / "uvbin"` from the built
    # target wheel so the upgraded installation exposes both `forge` and `forge-slack`.
    uv_cache = subprocess.check_output([REAL_UV, "cache", "dir"], text=True, timeout=30).strip()
    uv_stub = upgrade.repo.bin / "uv"
    stub_source = uv_stub.read_text(encoding="utf-8")
    old_install_branch = (
        'if args[:2] == ["tool", "install"]:\n'
        '    if (here / "uv-install-fails").exists():\n'
        '        sys.exit("error: Failed to fetch the release: network is unreachable")\n'
        '    put(here.parent / "uvbin" / "forge", launcher(release_of(args[-1]), "installed"))\n'
        '    sys.exit(0)'
    )
    assert old_install_branch in stub_source
    [core_wheel] = installed_target_release["feed"].glob("symphony_forge-*.whl")
    expected_req = f"symphony-forge=={installed_target_release['version'].removeprefix('v')}"
    real_install_branch = (
        'if args[:2] == ["tool", "install"]:\n'
        '    if (here / "uv-install-fails").exists():\n'
        '        sys.exit("error: Failed to fetch the release: network is unreachable")\n'
        f'    assert args[-1] == {expected_req!r}, args\n'
        f'    real_env = {{k: v for k, v in os.environ.items() if k not in ("UV_NO_INDEX", "UV_CONFIG_FILE")}}\n'
        f'    real_env["UV_CACHE_DIR"] = {uv_cache!r}\n'
        f'    real_env["UV_TOOL_DIR"] = {str(tmp_path / "uvtools")!r}\n'
        f'    real_env["UV_TOOL_BIN_DIR"] = {str(tool_bin)!r}\n'
        '    (here.parent / "uvbin" / "forge.cmd").unlink(missing_ok=True)\n'
        f'    cmd = [{REAL_UV!r}, "tool", "install", "--force", "--reinstall", "--python", '
        f'{sys.executable!r}, {str(core_wheel)!r}]\n'
        '    sys.exit(subprocess.run(cmd, env=real_env).returncode)'
    )
    uv_stub.write_text(stub_source.replace(old_install_branch, real_install_branch, 1), encoding="utf-8")

    config_env_var = "APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"
    legacy_config_root = tmp_path / "config"
    legacy_dir = legacy_config_root / "forge"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    _restrict_private_path(legacy_dir, is_dir=True)
    legacy_cfg = legacy_dir / "slack.toml"
    legacy_cfg.write_text(
        'app_token = "xapp-1-legacy"\n'
        'bot_token = "xoxb-legacy"\n'
        'team_id = "T_LEGACY"\n'
        'user_id = "U_LEGACY"\n\n'
        '[bots]\n'
        'B_LEGACY = "U_LEGACY"\n\n'
        f'[projects.{json.dumps(str(client.resolve()))}]\n'
        'channel = "C_LEGACY"\n'
        'sessions = ["main"]\n',
        encoding="utf-8",
    )
    _restrict_private_path(legacy_cfg, is_dir=False)
    legacy_bytes = legacy_cfg.read_bytes()

    upgraded = subprocess.run(
        [sys.executable, str(upgrade.repo.bin / "uv"),
         *release_run("v1.2.58", "upgrade", installed_target_release["version"])],
        cwd=client, capture_output=True, text=True, encoding="utf-8", timeout=600)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    expected = ours(client_upgrade, release=installed_target_release["version"], name=name)
    lines = upgraded.stdout.splitlines()
    assert [line for line in lines if line in expected] == expected
    assert any(line.startswith(f"Ready: {name} ") for line in lines), upgraded.stdout
    assert client_upgrade.repo.git("for-each-ref", "--format=%(refname:short)",
                                   "refs/heads/fix/") == f"fix/{name}"

    for host in (".claude", ".codex"):
        restored = client_upgrade.folder / host / "skills/animate/SKILL.md"
        assert restored.is_file()
        assert restored.read_bytes() == (
            cache / "symphony_forge_ui/templates/skills/animate/SKILL.md").read_bytes()
        audit = client_upgrade.show(f"{host}/skills/test-audit/SKILL.md", f"fix/{name}")
        assert "forge test --handback" in audit
        assert "proof list" in audit.lower()
        assert "applicable ui rules" in audit.lower()
        assert "standalone lint" in audit.lower()
        assert "then rerun `forge test --handback`" in audit.lower()
    assert app_files == {path.relative_to(client_upgrade.folder): path.read_bytes()
                         for root in ("apps", "libs")
                         for path in (client_upgrade.folder / root).rglob("*") if path.is_file()}
    assert root_files == {path.name: path.read_bytes() for path in client_upgrade.folder.iterdir()
                          if path.is_file() and path.name in root_files}
    assert settings_files == {path: (client_upgrade.folder / path).read_bytes()
                              for path in settings_files}
    assert workflow_files == {path.relative_to(client_upgrade.folder): path.read_bytes()
                              for path in (client_upgrade.folder / ".github/workflows").rglob("*")
                              if path.is_file()}
    expected_settings = previous_settings.replace(
        'version = "v1.2.58"',
        f'version = "{installed_target_release["version"]}"', 1).rstrip("\n")
    assert client_upgrade.show("forge.toml", f"fix/{name}") == expected_settings

    requirement = f"symphony-forge-ui=={installed_target_release['version'].removeprefix('v')}"
    installs = [call for call in client_upgrade.uv()
                if call["args"][-1:] == [requirement]]
    assert len(installs) == 1, installs
    assert (cache / "symphony_forge_ui" / "design_payload.py").is_file()

    monkeypatch.delenv("UV_FIND_LINKS")
    installed_forge = tool_bin / forge_name
    assert installed_forge.is_file(), list(tool_bin.iterdir())
    synced = subprocess.run([str(installed_forge), "sync"],
                            cwd=client_upgrade.folder, capture_output=True, text=True,
                            encoding="utf-8", timeout=240)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert client_upgrade.repo.git("status", "--short", cwd=client_upgrade.folder) == ""
    for host in (".claude", ".codex"):
        audit = (client_upgrade.folder / host / "skills/test-audit/SKILL.md").read_text(
            encoding="utf-8")
        assert "forge test --handback" in audit
        upgraded_guide = (client_upgrade.folder / host / "skills/forge/SKILL.md").read_text(
            encoding="utf-8")
        assert "`forge-slack` (`setup`, `listen --background`, `status`, `stop`, macOS/Linux/Windows)" in upgraded_guide
        upgraded_run_ref = (client_upgrade.folder / host / "skills/forge/run-reference.md").read_text(
            encoding="utf-8")
        for expected in (
            "%APPDATA%\\forge\\slack.toml",
            "owner-only NTFS permissions",
            "authenticated loopback connection on Windows",
            "native Windows without WSL",
            "authenticated loopback shutdown request on Windows",
        ):
            assert expected in upgraded_run_ref, expected
    assert len([call for call in client_upgrade.uv()
                if call["args"][-1:] == [requirement]]) == 1
    forge_slack = tool_bin / forge_slack_name
    assert forge_slack.is_file(), list(tool_bin.iterdir())
    installed_env = {
        key: value for key, value in os.environ.items() if key != "PYTHONPATH"
    }
    slack_env = {
        **installed_env,
        "XDG_CONFIG_HOME": str(tmp_path / "no-slack-config"),
        "APPDATA": str(tmp_path / "no-slack-config"),
    }
    legacy_slack_env = {
        **installed_env,
        config_env_var: str(legacy_config_root),
    }
    slack_help = subprocess.run(
        [str(forge_slack), "--help"],
        env=slack_env, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert slack_help.returncode == 0, slack_help.stdout + slack_help.stderr
    assert "forge-slack" in slack_help.stdout
    assert "0600" in slack_help.stdout
    assert "codex resume" in slack_help.stdout
    for subcommand in ("setup", "status", "stop"):
        assert subcommand in slack_help.stdout, subcommand
    assert legacy_cfg.read_bytes() == legacy_bytes
    if os.name == "posix":
        assert stat.S_IMODE(legacy_cfg.stat().st_mode) == 0o600
    legacy_status = subprocess.run(
        [str(forge_slack), "status", "--json"],
        env=legacy_slack_env, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert legacy_status.returncode == 0, legacy_status.stdout + legacy_status.stderr
    status_payload = json.loads(legacy_status.stdout)
    assert status_payload["running"] is False
    assert status_payload["projects"][0]["channel"] == "C_LEGACY"
    assert status_payload["projects"][0]["sessions"] == ["main"]
    assert legacy_cfg.read_bytes() == legacy_bytes
    if os.name == "posix":
        assert stat.S_IMODE(legacy_cfg.stat().st_mode) == 0o600

    # Upgraded repos accept non-secret [slack] (including name) in forge.toml across sync and forge-slack, and refuse invalid name/tokens loudly.
    upgraded_toml = client_upgrade.folder / "forge.toml"
    original_upgraded_toml = upgraded_toml.read_bytes()
    try:
        upgraded_toml.write_bytes(
            original_upgraded_toml
            + b'\n[slack]\nname = "Upgraded App"\nchannel = "CUPGRADED1"\nalias = "upgraded"\n'
            + b'[slack.bots]\nBUP = "U2"\n'
            + b'[slack.people]\nsakshi = "U2"\n',
        )
        synced_slack = subprocess.run(
            [str(installed_forge), "sync"],
            cwd=client_upgrade.folder, capture_output=True, text=True,
            encoding="utf-8", timeout=240,
        )
        assert synced_slack.returncode == 0, synced_slack.stdout + synced_slack.stderr
        assert 'name = "Upgraded App"' in upgraded_toml.read_text(encoding="utf-8")
        assert 'channel = "CUPGRADED1"' in upgraded_toml.read_text(encoding="utf-8")
        upgraded_config_root = tmp_path / f"upgraded-slack-{starter}"
        upgraded_dir = upgraded_config_root / "forge"
        upgraded_dir.mkdir(parents=True, exist_ok=True)
        _restrict_private_path(upgraded_dir, is_dir=True)
        upgraded_priv = upgraded_dir / "slack.toml"
        upgraded_priv.write_text(
            'app_token = "xapp-upgraded"\n'
            'bot_token = "xoxb-upgraded"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n\n'
            f'[projects.{json.dumps(str(client_upgrade.folder.resolve()))}]\n'
            'sessions = ["main"]\n',
            encoding="utf-8",
        )
        _restrict_private_path(upgraded_priv, is_dir=False)
        upgraded_slack_env = {**installed_env, config_env_var: str(upgraded_config_root)}
        upgraded_status = subprocess.run(
            [str(forge_slack), "status", "--json"],
            cwd=client_upgrade.folder, env=upgraded_slack_env,
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        assert upgraded_status.returncode == 0, upgraded_status.stdout + upgraded_status.stderr
        upgraded_payload = json.loads(upgraded_status.stdout)
        assert upgraded_payload["projects"][0]["channel"] == "CUPGRADED1"
        assert upgraded_payload["projects"][0]["alias"] == "upgraded"

        upgraded_toml.write_bytes(
            original_upgraded_toml
            + b'\n[extra]\napp_token = "xapp-bad"\n',
        )
        refused_sync = subprocess.run(
            [str(installed_forge), "sync"],
            cwd=client_upgrade.folder, capture_output=True, text=True,
            encoding="utf-8", timeout=240,
        )
        assert refused_sync.returncode != 0
        assert "app_token" in refused_sync.stderr and "0600" in refused_sync.stderr
        refused_slack = subprocess.run(
            [str(forge_slack), "status", "--json"],
            cwd=client_upgrade.folder, env=upgraded_slack_env,
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        assert refused_slack.returncode != 0
        assert "app_token" in refused_slack.stderr and "0600" in refused_slack.stderr
    finally:
        upgraded_toml.write_bytes(original_upgraded_toml)
    slack_manifest = subprocess.run(
        [str(forge_slack), "manifest"],
        env=slack_env, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert slack_manifest.returncode == 0, slack_manifest.stdout + slack_manifest.stderr
    manifest_data = json.loads(slack_manifest.stdout)
    assert manifest_data["settings"]["socket_mode_enabled"] is True
    assert "message.channels" in manifest_data["settings"]["event_subscriptions"]["bot_events"]
    assert "channels:history" in manifest_data["oauth_config"]["scopes"]["bot"]
    assert "reactions:write" in manifest_data["oauth_config"]["scopes"]["bot"]
    assert "files:read" in manifest_data["oauth_config"]["scopes"]["bot"]


pytestmark = pytest.mark.platform


@pytest.mark.parametrize("adopted", [False], ids=["new"])
def test_1_upgrade_to_installed_release_continues_during_runs(
        upgrade, tmp_path, adopted, monkeypatch, runner_cleanup):
    with monkeypatch.context() as before_upgrade:
        before_upgrade.delenv("FORGE_NO_RUNNER")
        started = upgrade.repo.forge("lanes")
        assert started.returncode == 0, started.stdout + started.stderr
        _wait_for(lambda: _runner_exited(tmp_path))
    history = History(upgrade, monkeypatch, adopted=False)
    history.story()
    merged_url = "https://github.com/acme/shop/pull/321"
    history.prs.append({
        "number": 321, "state": "MERGED", "headRefName": "old-archive",
        "title": "Keep an archive", "url": merged_url,
        "mergedAt": (NOW - timedelta(days=1)).isoformat(),
        "body": "## How it went\n\nBuild tokens: input 1,000 (cached 250), output 250\n",
    })
    published_item, started_at = prepare_rewritten_published_task(history)
    release_clock = "2026-11-20T12:00:00+00:00"
    with monkeypatch.context() as fixture_time:
        fixture_time.setenv("FORGE_NOW", release_clock)
        doc, tag = released_story_and_fix(
            upgrade.repo, monkeypatch, key="ARCHIVE", tag="v9.0.0")
        approved_plan = subprocess.check_output(
            ["git", "show", f"{tag}:plans/ARCHIVE.md"], cwd=upgrade.repo.path)
        assert approved_plan.decode("utf-8") == doc
        full, trimmed = capture_board(upgrade.repo, tmp_path / "before-upgrade")
        before = assert_released_history(full, "ARCHIVE", tag)
        assert assert_released_history(trimmed, "ARCHIVE", tag) == before

    dispatch = "UPGRADE-QUEUE"
    first, held, last = (f"{dispatch}/{part}" for part in ("T2", "HELD", "T1"))
    # SHOP/T1 already owns app.py and SHOP/T2 owns show.py in this upgrade fixture.
    plan = STORY_DOC.replace("`app.py`", "`save.py`").replace(
        "`show.py`", "`upgrade_show.py`"
    ).replace("| T1 | yes |", "| — | yes |").replace(
        "\n\nNew moving parts: none",
        "\n| HELD | Keep a basket note | Notes stay with the basket | 1 | `note.py` | none | — | no |"
        "\n\nNew moving parts: none",
    )
    approve_story(upgrade.repo, plan, key=dispatch)
    # Put an otherwise startable held part between two eligible parts in non-default order.
    for item, other in ((held, last), (first, held)):
        moved = upgrade.repo.forge("next", "--move", item, "--before", other)
        assert moved.returncode == 0, moved.stdout + moved.stderr

    release = upgrade.repo.forge("--version").stdout.split()[-1]
    hooks = ".agents/hooks.json"
    earlier = json.loads(upgrade.show(hooks, "main"))
    client_hook = {"type": "command", "command": "echo client"}
    earlier["forge-chat"]["PreInvocation"] = [client_hook]
    old_command = """sh -c '. "$(git -C "${CLAUDE_PROJECT_DIR:-.}" rev-parse --show-toplevel)/.forge/hooks.sh" && forge hook {} || exit 2' || exit 2"""
    earlier["forge-chat"]["SessionStart"][0]["command"] = old_command.replace("{}", "context")
    for matcher in earlier["forge-chat"]["PreToolUse"]:
        matcher["hooks"][0]["command"] = old_command.replace("{}", "deny")
    upgrade.on_main(hooks, json.dumps(earlier, indent=2) + "\n")
    # Model the earlier generated workflow, before sync added the base to the test step.
    workflow = ".github/workflows/forge.yml"
    _, _, jobs = upgrade.show(workflow, "main").split("\n", 2)  # Drop the current header and digest.
    workflow_prefix, step, after = jobs.partition('      - run: "forge test --change"\n')
    base_line = "          BASE_SHA: ${{ github.event.pull_request.base.sha }}\n"
    workflow_prefix = workflow_prefix.replace(
        "  push:\n    branches: ['forge-batch/**']\n", "")
    upgrade.on_main(workflow, "# Generated by forge sync for Forge v1.0.0; forge sync rewrites it.\n"
                    + workflow_prefix + step + after.replace(base_line, "", 1) + "\n")
    upgrade.on_main(".forge/review-tests.py", "# Earlier workflow selector without guide-template exemption.\n")
    settings = re.sub(r'^version = ".*"', 'version = "v1.0.0"', upgrade.toml(), count=1, flags=re.M)
    settings = re.sub(r"^test_place = .*\n", "", settings, flags=re.M)
    rule = "Leave the required change tests to pull request CI."
    old_agents = "\n".join(line for line in upgrade.show("AGENTS.md", "main").splitlines()
                           if rule not in line)
    upgrade.on_main("AGENTS.md", old_agents + "\n")
    # The fixture starts synced. Model guides from before line waivers existed.
    for host in (".claude", ".codex"):
        for guide in ("forge/close-reference.md", "database/SKILL.md"):
            path = f"{host}/skills/{guide}"
            upgrade.on_main(path, upgrade.show(path, "main").replace("forge-db-ignore", "old-rule") + "\n")
    diagnostics = [f".claude/agents/{name}.md" for name in ("debugger", "security", "performance")]
    for path in diagnostics:
        previous = upgrade.show(path, "main").replace('model: "claude-sonnet-5-6"', 'model: "claude-opus-5-5"')
        assert 'model: "claude-opus-5-5"' in previous
        upgrade.on_main(path, previous + "\n")
    # History.story installs a reader model. Replace it with the earlier release's selection
    # and configure native Claude work so upgrade proves unused private SDKs stay absent.
    settings = re.sub(r"^(?:tools|workers|models\.grill\.claude) = .*\n", "", settings, flags=re.M)
    settings = ('tools = "claude"\nworkers = "claude"\n'
                'models.grill.claude = { model = "opus", effort = "medium" }\n'
                'models.explore.codex = { model = "gpt-6-luna", effort = "high" }\n' + settings)
    upgrade.on_main("forge.toml", settings)
    app_inputs = {"apps/mobile/package.json": '{"dependencies":{"expo":"*"}}',
                  "apps/ios/App.swift": "struct App {}",
                  "apps/api/app/catalog/models.py": (
                      'class Product(Base):\n    __tablename__ = "product"\n'
                      '    __table_args__ = {"schema": "catalog"}'),
                  "apps/api/tests/test_module_schemas.py": 'SCHEMAS = ["catalog", "orders"]',
                  ".forge/database-tests.toml": (
                      '[[groups]]\nname = "conversations"\n'
                      'tests = ["apps/api/test/conversations*.db.test.ts"]\n'
                      'source = ["apps/api/src/conversations/**"]\n'
                      'shared = ["prisma/schema.prisma"]\n'
                      'command = "devtools/scripts/test-db.sh --workspace api apps/api/test/conversations.db.test.ts"')}
    for path, content in app_inputs.items():
        upgrade.on_main(path, content)
    retired_fixture = ROOT / "tests/fixtures/simplified-technical-english"
    retired_guides = (
        ".claude/skills/forge/migrate-skill.md",
        ".codex/skills/forge/migrate-skill.md",
        *(f"{host}/skills/simplified-technical-english/{name}"
          for host in (".claude", ".codex")
          for name in ("SKILL.md", "LICENSE", "NOTICE.md", "references/writing-rules.md",
                       "references/substitutions.md", "examples/before-after.md", "scripts/ste_check.py")),
    )
    for path in retired_guides:
        if "/skills/simplified-technical-english/" in path:
            rel_name = path.split("/skills/simplified-technical-english/", 1)[1]
            content = (retired_fixture / rel_name).read_text(encoding="utf-8")
        else:
            content = "# Retired guide\n"
        upgrade.on_main(path, content)
    preserved_old_files = {
        "factory/forge.sh": "#!/bin/sh\necho old forge\n",
        ".gstack/config.json": '{"mode": "legacy"}\n',
    }
    for path, content in preserved_old_files.items():
        upgrade.on_main(path, content)
    # Seed an old parked item with a legacy automatic park and stale v1.0.0 pin before upgrading
    # so the upgrade itself must preserve the parked work until the installed runner recovers it.
    parked_item = "parked-old"
    parked_branch = f"fix/{parked_item}"
    parked_tree = tmp_path / f"repo-fix-{parked_item}"
    upgrade.repo.git("worktree", "add", "-q", "-b", parked_branch, str(parked_tree), "main")
    parked_state = json.dumps({
        "branch": parked_branch,
        "status": "started",
        "why": "Recover a parked fix after upgrade",
        "done_when": "The parked fix refreshes its pin and reaches ready",
        "kind": "mechanical",
        "steps": [{"step": "start", "at": "2026-11-10T00:00:00+00:00"}],
    })
    upgrade.env.commit(parked_tree, f".factory/fixes/{parked_item}.json", parked_state)
    upgrade.env.commit(
        parked_tree,
        "parked-old.txt",
        "Old parked work\n",
        "Old parked work\n\nProof list:\n- Done when: check: The parked fix refreshes its pin and reaches ready",
    )
    upgrade.repo.git("push", "-q", "-u", "origin", parked_branch, cwd=parked_tree)
    parked_head = upgrade.repo.git("rev-parse", "HEAD", cwd=parked_tree)
    parked_sig = hashlib.sha256(
        json.dumps([parked_head, (parked_tree / f".factory/fixes/{parked_item}.json").read_text("utf-8"), ""],
                   sort_keys=True).encode()
    ).hexdigest()
    runner_dir = upgrade.repo.path / ".git/forge"
    runner_dir.mkdir(parents=True, exist_ok=True)
    (runner_dir / "runner.json").write_text(
        json.dumps({"stopped": ["SHOP/T1", held], "told": {parked_item: parked_sig}}),
        encoding="utf-8",
    )
    (runner_dir / "runner.log").write_text(
        f'[stop {parked_item} {parked_sig}] "This fix pins Forge v1.0.0, but the default branch pins Forge {release}."\n',
        encoding="utf-8",
    )
    # Seed pre-upgrade legacy review records: one mechanical->model pair (must not count as a repeat)
    # and one confirmed clean->clean model pair (must stay readable under "unattributed").
    legacy_events = [
        {"id": "up-leg-mech-1", "item": "pre-upgrade-mech", "event": "review result", "round": 1,
         "outcome": "clean", "at": "2026-11-10T01:00:00+00:00"},
        {"id": "up-leg-mech-2", "item": "pre-upgrade-mech", "event": "review result", "round": 2,
         "outcome": "clean", "at": "2026-11-10T01:01:00+00:00"},
        {"id": "up-leg-mod-1", "item": "pre-upgrade-model", "event": "review result", "round": 1,
         "outcome": "clean", "at": "2026-11-10T02:00:00+00:00",
         "findings": [{"title": "Legacy advisory note", "priority": "P2", "file": "app.py"}]},
        {"id": "up-leg-mod-2", "item": "pre-upgrade-model", "event": "review result", "round": 2,
         "outcome": "clean", "at": "2026-11-10T02:01:00+00:00"},
        {"id": "up-leg-usage-known", "item": "pre-upgrade-usage", "event": "run end", "kind": "work",
         "run_id": "leg-known-1", "round": 1, "outcome": "completed", "at": "2026-11-10T03:00:00+00:00",
         "input_tokens": 120, "cached_input_tokens": 20, "output_tokens": 15},
        {"id": "up-leg-usage-missing", "item": "pre-upgrade-usage", "event": "run end", "kind": "work",
         "run_id": "leg-missing-1", "round": 2, "outcome": "completed", "at": "2026-11-10T03:05:00+00:00"},
    ]
    legacy_timings = [
        {"item": "pre-upgrade-mech", "step": "review", "round": 1,
         "start": "2026-11-10T00:59:59+00:00", "seconds": 1.0, "outcome": "clean"},
        {"item": "pre-upgrade-mech", "step": "review", "round": 2,
         "start": "2026-11-10T01:00:55+00:00", "seconds": 5.0, "outcome": "clean", "model": "gpt-5.3-codex"},
        {"item": "pre-upgrade-model", "step": "review", "round": 1,
         "start": "2026-11-10T01:59:55+00:00", "seconds": 5.0, "outcome": "clean", "model": "gpt-5.3-codex"},
        {"item": "pre-upgrade-model", "step": "review", "round": 2,
         "start": "2026-11-10T02:00:56+00:00", "seconds": 4.0, "outcome": "clean", "model": "gpt-5.3-codex"},
    ]
    with (runner_dir / "events.jsonl").open("a", encoding="utf-8") as handle:
        for row in legacy_events:
            handle.write(json.dumps(row) + "\n")
    with (runner_dir / "timings.jsonl").open("a", encoding="utf-8") as handle:
        for row in legacy_timings:
            handle.write(json.dumps(row) + "\n")
    # Seed a worktree-less pre-upgrade fix pushed only to origin so the installed runner must
    # discover and finish it on its first eligible pass after the upgrade lands on local main.
    orphan_item = "orphan-before-upgrade"
    orphan_branch = f"fix/{orphan_item}"
    orphan_tree = tmp_path / f"repo-fix-{orphan_item}"
    upgrade.repo.git("worktree", "add", "-q", "-b", orphan_branch, str(orphan_tree), "main")
    orphan_state = json.dumps({
        "branch": orphan_branch,
        "status": "started",
        "why": "Recover a worktree-less fix present before upgrade",
        "done_when": "The pre-upgrade orphan fix is picked up after upgrade",
        "kind": "mechanical",
        "steps": [{"step": "start", "at": "2026-11-10T00:00:00+00:00"}],
    })
    upgrade.env.commit(orphan_tree, f".factory/fixes/{orphan_item}.json", orphan_state)
    upgrade.env.commit(
        orphan_tree,
        "orphan-before-upgrade.txt",
        "Pre-upgrade orphan work\n",
        "Pre-upgrade orphan work\n\nProof list:\n- Done when: check: The pre-upgrade orphan fix is picked up after upgrade",
    )
    upgrade.repo.git("push", "-q", "-u", "origin", orphan_branch, cwd=orphan_tree)
    upgrade.repo.git("worktree", "remove", "--force", str(orphan_tree))
    upgrade.repo.git("branch", "-D", orphan_branch)
    upgrade.repo.git("update-ref", "-d", f"refs/remotes/origin/{orphan_branch}")
    assert not orphan_tree.exists()
    other = _other_repo(tmp_path, upgrade.repo.bin)
    hold_agents(upgrade.env)
    # Hold only the other repo's reader, not this upgrade's review service.
    review = Path(os.environ["AUTOREVIEW"])
    shutil.copyfile(review.with_name("autoreview-real"), review)
    processes = []
    try:
        reader, output = start(other.path, tmp_path / "read", other, "read", "SHOP")
        processes.append(reader)
        marker = upgrade.repo.bin / f"started-{worktree(other, 'story/SHOP').name}"
        _until(lambda: reader.poll() is not None or marker.exists(), "the reader")
        assert reader.poll() is None, output.read_text("utf-8")

        # Carry a pre-upgrade stuck-worker fix whose stop record lacks "at" (Plan read note 10).
        legacy_stuck = "legacy-stuck"
        upgrade.env.start(
            legacy_stuck, f"fix/{legacy_stuck}", f".factory/fixes/{legacy_stuck}.json",
            {"kind": "fix", "why": "Legacy stuck fix", "done_when": "Legacy stuck resolved",
             "stop": {"question": "Legacy stuck fix is stuck.\nChoose one: switch this item to Codex; keep Claude for one more round; or narrow or split it.", "tool": "claude"}},
            {"legacy-stuck.txt": "stuck\n"})
        reviews_before = upgrade.env.review_calls()
        if adopted:
            result = upgrade.run(release)
        else:
            # Upgrade runs the new release's sync, which moves Forge's old plugin and must leave
            # absent private SDKs uninstalled for a native Claude chat even with codex on PATH.
            plugins = SimpleNamespace(bin=tmp_path / "claude-plugins")
            plugins.bin.mkdir()
            _claude(plugins, markets=[{"name": "forge", "source": "github", "repo": "knacklabs/symphony-forge"}],
                    plugins=[{"id": "forge@forge", "version": "1.2.55", "scope": "user", "enabled": True}])
            _install(plugins.bin, "codex", f"#!{sys.executable}\nprint('codex-cli 0.1.0')\n")
            no_sdks = tmp_path / "upgrade-no-sdks"
            with monkeypatch.context() as local:
                local.delenv("CODEX_THREAD_ID", raising=False)
                local.setenv("CLAUDECODE", "1")
                local.setenv("FORGE_NO_RUNNER", "1")
                local.setenv("XDG_DATA_HOME", str(no_sdks))
                local.setenv("PATH", f"{plugins.bin}{os.pathsep}{os.environ['PATH']}")
                result = upgrade.run(release)
            assert not (no_sdks / "forge" / "claude-sdk").exists()
            assert not (no_sdks / "forge" / "codex-sdk").exists()
            assert not [call for call in upgrade.uv()
                        if call["args"][:2] == ["pip", "install"]
                        and call["args"][-1].startswith(("claude-agent-sdk==", "openai-codex=="))]
            assert [row["id"] for row in _state(plugins)["plugins"]] == [
                "symphony-forge@symphony-forge"], result.stdout + result.stderr
            assert [row["name"] for row in _state(plugins)["markets"]] == ["symphony-forge"]

        name = "upgrade-forge-to-" + release.replace(".", "-")
        assert_ready(upgrade, result, ours(upgrade, installed=False, release=release, name=name),
                     release=release, name=name, extra_fixes=(parked_item, legacy_stuck))
        installed = json.loads(upgrade.show(hooks, f"fix/{name}"))
        [kept, approval] = installed["forge-chat"]["PreInvocation"]
        assert kept == client_hook and "forge hook approval" in approval["command"]
        [startup] = installed["forge-chat"]["SessionStart"]
        assert "forge hook context" in startup["command"]
        tools = installed["forge-chat"]["PreToolUse"]
        assert [entry["matcher"] for entry in tools] == ["run_command", "manage_task"]
        for entry in tools:
            [guard] = entry["hooks"]
            assert "forge hook deny" in guard["command"]
        assert ('For GitHub merge protection settings, follow the "GitHub merge protection" '
                'section in .claude/skills/forge/SKILL.md or .codex/skills/forge/SKILL.md.') in result.stdout
        # A missing snapshot input would send generated skills to model review.
        assert upgrade.env.review_calls() == reviews_before
        for path, content in app_inputs.items():
            assert upgrade.show(path, f"fix/{name}") == content
        for path, content in preserved_old_files.items():
            assert upgrade.show(path, f"fix/{name}") == content.rstrip("\n")
        commit = upgrade.repo.git("log", "-1", "--format=%H", "--grep", f"^Upgrade Forge to {release}$",
                                  f"fix/{name}")
        status_lines = upgrade.repo.git("diff-tree", "--no-commit-id", "--name-status", "-r", commit).splitlines()
        deleted = {line.split("\t", 1)[1] for line in status_lines if line.startswith("D\t")}
        for path in retired_guides:
            assert path in deleted, status_lines
            assert subprocess.run(["git", "cat-file", "-e", f"fix/{name}:{path}"],
                                  cwd=upgrade.repo.path).returncode != 0
        for host in (".claude", ".codex"):
            assert subprocess.run(
                ["git", "cat-file", "-e", f"fix/{name}:{host}/skills/simplified-technical-english"],
                cwd=upgrade.repo.path).returncode != 0
        for host in (".claude", ".codex"):
            for skill in ("animate", "animate-expo", "write-swift"):
                assert f"name: {skill}" in upgrade.show(f"{host}/skills/{skill}/SKILL.md", commit)
        workflows = ".github/workflows"
        tests_workflow = upgrade.show(f"{workflows}/forge.yml", f"fix/{name}")
        review_workflow = upgrade.show(f"{workflows}/forge-review.yml", f"fix/{name}")
        triggers = yaml.load(tests_workflow, Loader=yaml.BaseLoader)["on"]
        assert triggers["push"]["branches"] == ["forge-batch/**"]
        [change_step] = re.findall(
            r'(?ms)^      - run: "forge test --change"\n(.*?)(?=^      - |\Z)',
            tests_workflow)
        assert "BASE_SHA: ${{ github.event.pull_request.base.sha }}" in change_step
        upgraded_claude = json.loads(upgrade.show(".claude/settings.json", f"fix/{name}"))
        [stop_hook] = upgraded_claude["hooks"]["SubagentStop"][0]["hooks"]
        assert stop_hook.get("async") is True and "forge hook usage" in stop_hook["command"]
        legacy_usage_check = subprocess.run(
            [sys.executable, "-c",
             "import json, sys; from pathlib import Path; "
             "from forge import run_usage; from forge.state import event_log; "
             "t = run_usage.totals(event_log.history_rows(Path(sys.argv[1])), item='pre-upgrade-usage'); "
             "assert t['attempts'] == 2 and t['with_usage'] == 1 and t['unknown'] == 1, t; "
             "assert t['tokens']['uncached_input_tokens'] == 100, t; "
             "assert t['tokens']['cache_read_tokens'] == 20, t; "
             "assert t['tokens']['output_tokens'] == 15, t",
             str(runner_dir)],
            capture_output=True, text=True,
        )
        assert legacy_usage_check.returncode == 0, legacy_usage_check.stdout + legacy_usage_check.stderr
        assert "pull_request_target:" not in tests_workflow
        assert "  merge_group:" in tests_workflow
        assert "  database-tests:" in tests_workflow
        assert "needs.docs-check.outputs.reuse != 'true'" in tests_workflow
        assert "REUSE: ${{ needs.docs-check.outputs.reuse }}" in tests_workflow
        assert "PARENT_CONCLUSION: ${{ needs.docs-check.outputs.parent-conclusion }}" in tests_workflow
        assert "python -I -S .forge/pr-database.py select" in tests_workflow
        assert upgrade.show(".forge/pr-database.py", f"fix/{name}") == (
            ROOT / "src/forge/workflows/pr_database.py").read_text(encoding="utf-8").rstrip("\n")
        upgraded_selector = upgrade.show(".forge/review-tests.py", f"fix/{name}")
        assert upgraded_selector == (ROOT / ".forge/review-tests.py").read_text(encoding="utf-8").rstrip("\n")
        selector_probe = tmp_path / "upgraded-selector-probe"
        selector_probe.mkdir()
        (selector_probe / ".forge").mkdir()
        (selector_probe / ".forge/review-tests.py").write_text(upgraded_selector + "\n", encoding="utf-8")
        for rel in ("src/forge/templates/skill.md", "site/templates/help.md"):
            target = selector_probe / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# before\n", encoding="utf-8")
        upgrade.repo.git("init", "-q", cwd=selector_probe)
        upgrade.repo.git("config", "user.email", "t@e.com", cwd=selector_probe)
        upgrade.repo.git("config", "user.name", "T", cwd=selector_probe)
        upgrade.repo.git("add", "-A", cwd=selector_probe)
        upgrade.repo.git("commit", "-qm", "base", cwd=selector_probe)
        probe_base = upgrade.repo.git("rev-parse", "HEAD", cwd=selector_probe)
        for rel, expected_shared in (("src/forge/templates/skill.md", "false"),
                                     ("site/templates/help.md", "true")):
            upgrade.repo.git("checkout", "--detach", probe_base, cwd=selector_probe)
            (selector_probe / rel).write_text("# after\n", encoding="utf-8")
            upgrade.repo.git("add", rel, cwd=selector_probe)
            upgrade.repo.git("commit", "-qm", f"edit {rel}", cwd=selector_probe)
            probe_head = upgrade.repo.git("rev-parse", "HEAD", cwd=selector_probe)
            probe_out = tmp_path / "upgraded-selector-output"
            probe_out.unlink(missing_ok=True)
            checked = subprocess.run(
                [sys.executable, ".forge/review-tests.py"],
                cwd=selector_probe,
                env=os.environ | {
                    "BASE_SHA": probe_base, "HEAD_SHA": probe_head,
                    "GITHUB_EVENT_NAME": "pull_request", "GITHUB_RUN_ATTEMPT": "2",
                    "GITHUB_OUTPUT": str(probe_out),
                },
                capture_output=True, text=True, timeout=30,
            )
            assert checked.returncode == 0, checked.stdout + checked.stderr
            probe_values = dict(line.split("=", 1) for line in probe_out.read_text(encoding="utf-8").splitlines())
            assert probe_values.get("shared-inputs") == expected_shared, rel
        assert "  workflow_run:" in review_workflow
        assert "  review-merge-group:" in review_workflow
        # The release fixture appends its marker to the source template. Both hosts
        # must receive that whole release template, including the marker.
        template = (ROOT / "src/forge/templates/skill.md").read_text(encoding="utf-8")
        assert "## GitHub merge protection" in template
        expected = (template + f"\n<!-- {MARK} {release} -->\n").strip() + release_appendix().rstrip("\n")
        for host in (".claude", ".codex"):
            folder = f"fix/{name}:{host}/skills/forge"
            guide = upgrade.repo.git("show", f"{folder}/SKILL.md")
            assert guide == expected
            assert "forge next --queue" in guide
            assert "forge next --move ITEM --before OTHER" in guide
            assert "forge next --move ITEM --after OTHER" in guide
            assert "Use `forge next --offline` for local runner status and saved owner stops." in guide
            assert "Use plain `forge next` for current GitHub status." in guide
            assert "install a private Codex or Claude SDK only for configured routes that use it" in guide
            assert "existing repos get them on `forge upgrade <release>`" in guide
            assert "pass mechanical review without a model" in guide
            assert "](prototype-reference.md#mainline-deploy)" in guide
            assert "](run-reference.md#slack-coordinator-setup)" in guide
            assert "`forge-slack` (`setup`, `listen --background`, `status`, `stop`, macOS/Linux/Windows)" in guide
            assert "`files:read`" in guide
            assert "unlisted bot mentions warn & count in `status`" in guide
            assert "item cards & anti-noise" in guide
            assert "forge migrate" not in guide
            assert "migrate-skill.md" not in guide
            assert "simplified-technical-english" not in guide
            assert "New and adopted repos get runner recovery from setup." in guide
            assert "(excluding upgrade's fix)." in guide
            assert "demonstrable substantial over-engineering" in " ".join(guide.split())
            assert "runs immediately on demand without joining the worker queue" in " ".join(guide.split())
            close_ref = " ".join(upgrade.repo.git("show", f"{folder}/close-reference.md").split())
            assert "An open P1 `Test:` or `Simpler:` finding on a fix goes back to the worker after the first blocked review." in close_ref
            assert "or with `F x H < 2 x C`, becomes a follow-up in Known issues" in close_ref
            assert_unfinished_work_guide(guide)
            settings_ref = upgrade.repo.git("show", f"{folder}/settings-reference.md")
            assert "Initial adoption keeps its new settings until its first pull request merges." in settings_ref
            assert "Initial migration" not in settings_ref
            assert "runs immediately on demand without joining the worker queue" in settings_ref
            assert "in an agent place" not in settings_ref
            deployment = upgrade.repo.git("show", f"{folder}/prototype-reference.md")
            assert "## Mainline Deploy\n" in deployment
            assert "Deploy dev, and wait until dev reports healthy" in deployment
            run_ref = upgrade.repo.git("show", f"{folder}/run-reference.md")
            assert "## Slack coordinator setup\n" in run_ref
            assert_regression_guides(guide, run_ref)
            slow_ci_ref = upgrade.repo.git("show", f"{folder}/slow-ci-reference.md")
            assert "### Related database tests on pull requests\n" in slow_ci_ref
            for token in (
                "forge-slack manifest", "forge-slack setup", "forge-slack status",
                "forge-slack stop", "listen --background", "[people]",
                "Shared-channel multi-project routing", "Active thread-follow replies",
                '"via": "thread_follow"', "Enriched item cards", "Unblocks:",
                "message.channels", "channels:history",
                "reactions:write", "reinstall the app to the workspace",
                "message.groups", "groups:history", "0600", "xapp-", "xoxb-",
                "coordinator_name", ".names]", "separate Slack app", "main = false",
                "Antigravity", "T3 Code · Codex", "T3 Code · Antigravity",
                "forge-slack listen", "forge-slack wait", "forge-slack bind",
                "codex resume", "--replace",
                "--session <session> --thread <thread_ts> --ack-ts <ts> --kind <kind>",
                "`fyi` (default for `forge-slack send`, including addressed `--to` messages), `ask` (pass explicit `--kind ask` or start the message with `[ask]`), `handoff`, `blocked`, `decision`, `claimed`, or `shipped`",
                "Slack-flattened single-line Block Kit fallback envelopes",
                "even when a human message begins with another user or bot mention",
                "dry developer wit", "zero puns", "starting work", "still running",
                "retrying CI", "thanks / got it",
                "never reply to incoming receipts whose `kind` is `fyi`, `claimed`, or `shipped`",
                "3 turns", "--kind decision", "approval or merge gates",
                "Shared repo `[slack]` defaults in `forge.toml`",
                'name = "Ukti"', "app display name shown in Slack card footers",
                "[slack.bots]", "[slack.people]", "Live config hot-reload",
                "files:read", "files.info", "meta.attachments", "attachment_tip",
                "7 days, 200 files, and 50 MiB",
                "dropped_unlisted_mentions",
                "forge-slack stop && forge-slack listen --background",
            ):
                assert token in run_ref, token
        queue = upgrade.repo.forge("next", "--queue", cwd=worktree(upgrade.repo, f"fix/{name}"))
        assert queue.returncode == 0, queue.stdout + queue.stderr
        assert queue.stdout.count(published_item) == 1, queue.stdout
        for path in diagnostics:
            front = upgrade.show(path, f"fix/{name}").split("---", 2)[1].splitlines()
            assert 'model: "claude-sonnet-5-6"' in front and 'effort: "high"' in front, path
        expected_settings = settings.replace('version = "v1.0.0"', f'version = "{release}"', 1)
        assert upgrade.show("forge.toml", f"fix/{name}") == expected_settings.rstrip("\n")
        assert rule in upgrade.show("AGENTS.md", f"fix/{name}")
        assert _settings(worktree(upgrade.repo, f"fix/{name}"), "explorer") == (
            ("gpt-6-luna", "high"), ("claude-haiku-5-5", "high"))
        assert not [call for call in upgrade.uv() if call["args"][:2] == ["tool", "install"]]
        assert reader.poll() is None, "Upgrade must leave the other repo's run alone"
    finally:
        finish(upgrade.repo, processes)
    assert all(process.returncode == 0 for process in processes)
    assert_rewritten_published_task_start(history, published_item, started_at)

    # Audit: this is the same release journey, now through the first fix after
    # landing the upgrade. A fresh setup cannot catch loss of coverage here.
    landed = upgrade.repo.git("rev-parse", f"fix/{name}")
    upgrade.repo.git("--git-dir", str(tmp_path / "remote.git"), "update-ref", "refs/heads/main", landed)
    upgrade.repo.git("pull", "-q", "--ff-only", "origin", "main")
    installed = upgrade.tmp / "releases" / release / "forge"
    assert installed.is_file()
    installed_repo = Repo(upgrade.repo.path, installed.parent)
    assert_boundary_guides(installed_repo.path)
    with monkeypatch.context() as fixture_time:
        fixture_time.setenv("FORGE_NOW", release_clock)
        full, trimmed = capture_board(installed_repo, tmp_path / "after-upgrade")
        assert assert_released_history(full, "ARCHIVE", tag) == before
        assert assert_released_history(trimmed, "ARCHIVE", tag) == before
        with live(upgrade.repo, command=installed) as url:
            assert assert_released_http(url, "ARCHIVE", tag, approved_plan) == before
            status, _, data = get(url, "/board.json?page=insights")
            assert status == 200
            groups = json.loads(data)["team"]["heaviest_merges"]["groups"]
            tokens_by_url = {row["url"]: row["tokens"] for group in groups for row in group["rows"]}
            assert tokens_by_url.get(merged_url) == 1250
    item, where = start_tracked_fix(upgrade.env, "after-upgrade")
    upgrade.env.open_pr("")
    upgrade.env.reviews(CLEAN)
    query = "apps/api/app/orders/report.sql"
    upgrade.env.commit(where, query, "SELECT id FROM catalog.product;\n")
    refused = installed_repo.forge("close", item)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert f"{query}:1 queries catalog.product" in refused.stderr
    upgrade.env.commit(where, query, "SELECT id FROM catalog.product; -- forge-db-ignore: reconcile old orders\n")
    closed = installed_repo.forge("close", item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Human touches: 0\n" in body(upgrade.env.gh_calls("pr", "edit")[-1])
    # A post-upgrade product edit triggers an attributed repeat review alongside legacy history.
    upgrade.env.reviews(CLEAN)
    upgrade.env.commit(where, query, "SELECT id FROM catalog.product WHERE id > 0; -- forge-db-ignore: reconcile old orders\n")
    repeat_closed = installed_repo.forge("close", item)
    assert repeat_closed.returncode == 0, repeat_closed.stdout + repeat_closed.stderr
    assert f"Running AI review for {item} again after a clean review: product code changed." in repeat_closed.stdout
    upgraded_board = installed_repo.forge("board", "--json")
    assert upgraded_board.returncode == 0, upgraded_board.stdout + upgraded_board.stderr
    board_payload = json.loads(upgraded_board.stdout)
    repeats = board_payload["review_repeats"]
    assert repeats["total"] == 2, repeats
    assert repeats["clean"] == 2
    assert repeats["blocked"] == 0
    assert repeats["failed"] == 0
    assert [entry["cause"] for entry in repeats["by_cause"]] == ["product code changed", "unattributed"]
    assert any(
        e["item"] == item and e["line"] == "Review clean (product code changed)"
        for e in board_payload["events"]
    ), board_payload["events"]
    # Pre-upgrade fix records without `regression` stay readable and `escapes` reports immediately.
    initial_escapes = board_payload["escapes"]
    assert initial_escapes["merged_changes"] > 0
    assert initial_escapes["counts"]["total_confirmed"] == 0
    assert initial_escapes["entries"] == []
    # A post-upgrade linked regression fix exercises --regression-of and --escape-kind and appears on the board.
    reg_slug = "post-upgrade-reg"
    reg_started = installed_repo.forge(
        "fix", "start", "Fix regression after upgrade", "--slug", reg_slug,
        "--done", "Regression is fixed", "--regression-of", landed, "--escape-kind", "fix-forward",
    )
    assert reg_started.returncode == 0, reg_started.stdout + reg_started.stderr
    reg_tree = upgrade.repo.path.with_name(f"{upgrade.repo.path.name}-fix-{reg_slug}")
    reg_added_commit = upgrade.repo.git("rev-parse", f"fix/{reg_slug}").strip()
    reg_amended = installed_repo.forge(
        "fix", "amend", reg_slug, "--escape-kind", "release-failure",
        "--because", "Release promotion failed after upgrade",
        cwd=reg_tree,
    )
    assert reg_amended.returncode == 0, reg_amended.stdout + reg_amended.stderr
    reg_commit = upgrade.repo.git("rev-parse", f"fix/{reg_slug}").strip()
    upgrade.repo.git("push", "-q", "origin", f"fix/{reg_slug}", cwd=reg_tree)
    upgrade.repo.git("--git-dir", str(tmp_path / "remote.git"), "update-ref", "refs/heads/main", reg_commit)
    upgrade.repo.git("--git-dir", str(tmp_path / "remote.git"), "update-ref", "-d", f"refs/heads/fix/{reg_slug}")
    upgrade.repo.git("pull", "-q", "--ff-only", "origin", "main")
    upgrade.repo.git("worktree", "remove", "--force", str(reg_tree))
    upgrade.repo.git("branch", "-D", f"fix/{reg_slug}")
    upgrade.repo.git("update-ref", "-d", f"refs/remotes/origin/fix/{reg_slug}")
    reg_board = installed_repo.forge("board", "--json")
    assert reg_board.returncode == 0, reg_board.stdout + reg_board.stderr
    reg_escapes = json.loads(reg_board.stdout)["escapes"]
    assert reg_escapes["counts"]["release_failures"] == 1
    assert reg_escapes["counts"]["total_confirmed"] == 1
    assert reg_escapes["entries"][0]["kind"] == "release-failure"
    assert reg_escapes["entries"][0]["origin_commit"] == landed
    assert reg_escapes["entries"][0]["fix_item"] == reg_slug
    assert reg_escapes["entries"][0]["fix_commit"] == reg_added_commit
    # Post-upgrade close enforces Simpler: and Adds work: F x H >= 2 x C and records final scores/dispositions.
    simpler_note = {
        **finding("P1", "Simpler: delete custom CSV parser → use csv.DictReader", query),
        "body": "Gain 4, Work 2, Harm 3\nRaise: Simplicity\nCase: normal use - Replace duplicate parser.",
    }
    below_work = {
        **finding("P1", "Retry transient lookup", query),
        "body": "Gain 4, Work 2, Harm 1\nAdds work: retry lookup; F 1 x H 2 = 2; 2 x C 2 = 4",
    }
    upgrade.env.reviews(blocked(simpler_note, below_work))
    upgrade.env.commit(where, query, "SELECT id FROM catalog.product WHERE id > 1; -- forge-db-ignore: reconcile old orders\n")
    simpler_blocked = installed_repo.forge("close", item)
    assert simpler_blocked.returncode == 1, simpler_blocked.stdout + simpler_blocked.stderr
    assert simpler_note["title"] in simpler_blocked.stderr
    assert "Does not block: Adds work below F x H >= 2 x C bar." in simpler_blocked.stdout
    post_events = [
        json.loads(line) for line in (runner_dir / "events.jsonl").read_text("utf-8").splitlines()
        if line.strip()
    ]
    latest_review = [e for e in post_events if e.get("item") == item and e.get("event") == "review result"][-1]
    assert latest_review["outcome"] == "blocked"
    recorded_by_title = {f["title"]: f for f in latest_review["findings"]}
    assert recorded_by_title[simpler_note["title"]] == {
        "title": simpler_note["title"], "priority": "P1", "file": query,
        "gain": 4, "work": 2, "harm": 3, "disposition": "blocked",
    }
    assert recorded_by_title[below_work["title"]] == {
        "title": below_work["title"], "priority": "P1", "file": query,
        "gain": 4, "work": 2, "harm": 1, "disposition": "follow_up",
        "follow_up_reason": "Adds work below F x H >= 2 x C bar.",
    }
    mixed_board = installed_repo.forge("board", "--json")
    assert mixed_board.returncode == 0, mixed_board.stdout + mixed_board.stderr
    # Post-upgrade close and work deliver updated reviewer (review.md) and builder (REVIEW_LOOP) instructions.
    upgrade_review_prompt = " ".join(upgrade.env.prompt().split())
    assert "Adds work: <what>; F <f> x H <h> = <p>; 2 x C <cost> = <doubled>" in upgrade_review_prompt
    assert "Extra defensive edge cases not promised by the Done-when line are added work" in upgrade_review_prompt
    assert "P1 `Simpler:` under `Raise: Simplicity`" in upgrade_review_prompt
    assert f"forge work {item}" in simpler_blocked.stderr
    upgrade.env.commit(where, query, "SELECT id FROM catalog.product WHERE id > 2; -- forge-db-ignore: reconcile old orders\n")
    upgrade.env.reviews(blocked(simpler_note))
    stopped_review = installed_repo.forge("close", item)
    assert stopped_review.returncode == 1, stopped_review.stdout + stopped_review.stderr
    assert "One more round, split or accept?" in stopped_review.stderr
    # Verify synced guides, hooks, host instruction, unverified refusal, and verified resolve.
    for rel in ("AGENTS.md", ".claude/skills/forge/SKILL.md", ".codex/skills/forge/SKILL.md",
                ".claude/skills/forge/run-reference.md", ".codex/skills/forge/run-reference.md"):
        guide = (upgrade.repo.path / rel).read_text(encoding="utf-8")
        for token in ("ask_question", "AskUserQuestion", "request_user_input", "--resolve", "forge-slack"):
            assert token in guide, (rel, token)
    from test_ask_tool import assert_hook_configs
    assert_hook_configs(upgrade.repo.path, "upgrade")
    assert "request_user_input" in stopped_review.stderr
    unverified_review = installed_repo.forge("close", item, "--resolve", "more", "--reason", "No proof")
    assert unverified_review.returncode == 1 and "Cannot verify owner's resolve choice" in unverified_review.stderr
    from test_close import answer_stop
    answer_stop(installed_repo, item, "more", cwd=where)
    more_round = installed_repo.forge("close", item, "--resolve", "more", "--reason", "Check upgraded builder brief")
    assert more_round.returncode == 0, more_round.stdout + more_round.stderr
    # Resolve the pre-upgrade stuck-worker stop that has no stop["at"] (Plan read note 10).
    legacy_stopped = installed_repo.forge("close", "legacy-stuck")
    assert legacy_stopped.returncode == 1 and "request_user_input" in legacy_stopped.stderr
    legacy_unverified = installed_repo.forge("close", "legacy-stuck", "--resolve", "same", "--reason", "No proof")
    assert legacy_unverified.returncode == 1 and "Cannot verify owner's resolve choice" in legacy_unverified.stderr
    answer_stop(installed_repo, "legacy-stuck", "same", kind="stuck", stop_tool="claude")
    legacy_resolved = installed_repo.forge("close", "legacy-stuck", "--resolve", "same", "--reason", "Keep Claude")
    assert legacy_resolved.returncode == 0, legacy_resolved.stdout + legacy_resolved.stderr
    builder_log = install_claude(upgrade.repo)
    upgraded_work = installed_repo.forge("work", item)
    assert upgraded_work.returncode == 0, upgraded_work.stdout + upgraded_work.stderr
    upgraded_brief = calls(builder_log)[-1]["brief"]
    assert (
        "When repairing a finding, choose the smallest sufficient fix and reuse any existing "
        "helper named in the finding"
    ) in upgraded_brief
    assert (
        "From round two, new blocking P1 `Simpler:` findings also stay open and wait for the "
        "owner's choice at the review limit."
    ) in upgraded_brief
    assert_regression_brief(upgraded_brief)

    # Post-upgrade Slack delivery rollout: accept deliver = "all", refuse invalid deliver,
    # keep existing slack.toml without deliver working, exercise the installed listener
    # with the offline Slack fixture to prove live deliver = "all" routing and unlisted
    # mention counting, and report null/unavailable against an older running listener.
    import tempfile as _tempfile
    from test_slack_ux2 import FAKE_THREAD_FOLLOW_CLIENT

    _sl_dir = "/tmp" if os.name == "posix" and Path("/tmp").is_dir() else None
    with _tempfile.TemporaryDirectory(prefix="upg-sl-", dir=_sl_dir) as _sl_tmp:
        slack_tmp = Path(_sl_tmp)
        slack_home = slack_tmp / "h"
        slack_xdg = slack_tmp / "c"
        slack_stub = slack_tmp / "s"
        slack_cfg_dir = slack_xdg / "forge"
        slack_cfg_dir.mkdir(parents=True, exist_ok=True)
        slack_home.mkdir(exist_ok=True)
        slack_stub.mkdir(exist_ok=True)
        (slack_stub / "sitecustomize.py").write_text(FAKE_THREAD_FOLLOW_CLIENT, encoding="utf-8")
        slack_events = slack_tmp / "events.jsonl"
        slack_done = slack_tmp / "done.log"
        installed_src = installed.parent / "src"
        clean_env = {
            k: v for k, v in os.environ.items()
            if k not in ("FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN")
        }
        slack_env = {
            **clean_env,
            "HOME": str(slack_home),
            "XDG_CONFIG_HOME": str(slack_xdg),
            "PYTHONPATH": os.pathsep.join([str(slack_stub), str(installed_src)]),
            "FORGE_TEST_POSTS": str(slack_tmp / "posts.jsonl"),
            "FORGE_TEST_EVENTS": str(slack_events),
            "FORGE_TEST_ACKS": str(slack_tmp / "acks.log"),
            "FORGE_TEST_DONE": str(slack_done),
            "FORGE_TEST_REACTIONS": str(slack_tmp / "reactions.jsonl"),
            "FORGE_TEST_BOT_USER_ID": "UBOT1",
            "FORGE_TEST_BOT_ID": "B1",
        }
        upgrade_repo_path = upgrade.repo.path
        slack_cfg = (
            'app_token = "xapp-UPG"\n'
            'bot_token = "xoxb-UPG"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\nB1 = "U1"\n\n'
            f'[projects.{json.dumps(str(upgrade_repo_path))}]\n'
            'channel = "C1"\n'
            'sessions = ["main"]\n'
        )
        slack_toml = slack_cfg_dir / "slack.toml"
        slack_toml.write_text(slack_cfg, encoding="utf-8")
        slack_toml.chmod(0o600)
        orig_forge_toml = (upgrade_repo_path / "forge.toml").read_text(encoding="utf-8")
        try:
            def _run_upgrade_slack(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, "-P", "-m", "forge.slack", *args],
                    cwd=upgrade_repo_path, env=slack_env, capture_output=True, text=True, timeout=15,
                )

            def _push_upgrade_event(ev_id: str, user_id: str, text: str, ts: str) -> None:
                payload = {
                    "team_id": "T1", "event_id": ev_id,
                    "event": {"type": "message", "channel": "C1", "user": user_id, "text": text, "ts": ts},
                }
                with slack_events.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"type": "event", "envelope_id": ev_id, "payload": payload}) + "\n")
                _wait_for(
                    lambda: slack_done.exists() and ev_id in slack_done.read_text(encoding="utf-8").splitlines(),
                    timeout=10,
                )

            # Existing slack.toml without deliver keeps working and stopped status reports 0.
            st_plain = _run_upgrade_slack("status", "--json")
            assert st_plain.returncode == 0, st_plain.stderr
            assert json.loads(st_plain.stdout)["dropped_unlisted_mentions"] == 0

            # Invalid deliver in forge.toml is refused loudly.
            (upgrade_repo_path / "forge.toml").write_text(
                orig_forge_toml + '\n[slack]\nchannel = "C1"\ndeliver = "invalid"\n',
                encoding="utf-8",
            )
            bad_deliver = _run_upgrade_slack("status", "--json")
            assert bad_deliver.returncode != 0
            assert "deliver" in bad_deliver.stderr

            # Valid deliver = "all" in forge.toml is accepted and surfaced.
            (upgrade_repo_path / "forge.toml").write_text(
                orig_forge_toml + '\n[slack]\nchannel = "C1"\ndeliver = "all"\n',
                encoding="utf-8",
            )
            good_deliver = _run_upgrade_slack("status", "--json")
            assert good_deliver.returncode == 0, good_deliver.stderr
            good_payload = json.loads(good_deliver.stdout)
            assert good_payload["projects"][0]["deliver"] == "all"
            assert good_payload["dropped_unlisted_mentions"] == 0

            # Start the installed listener against the upgraded checkout and legacy private
            # slack.toml (no deliver or bot_user_id) and verify live channel_all delivery and
            # dropped_unlisted_mentions counting through the CLI.
            if os.name == "posix":
                wait_proc: subprocess.Popen[str] | None = None
                try:
                    started_sl = _run_upgrade_slack("listen", "--background")
                    assert started_sl.returncode == 0, started_sl.stderr
                    live_st = _run_upgrade_slack("status", "--json")
                    assert live_st.returncode == 0, live_st.stderr
                    live_payload = json.loads(live_st.stdout)
                    assert live_payload["running"] is True
                    assert live_payload["projects"][0]["deliver"] == "all"
                    assert live_payload["dropped_unlisted_mentions"] == 0

                    wait_proc = subprocess.Popen(
                        [sys.executable, "-P", "-m", "forge.slack", "wait", "main"],
                        cwd=upgrade_repo_path, env=slack_env,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )

                    def _main_armed() -> bool:
                        st = _run_upgrade_slack("status", "--json")
                        if st.returncode != 0:
                            return False
                        return any(
                            s["session"] == "main" and s.get("mode") == "wait"
                            for s in json.loads(st.stdout)["sessions"]
                        )

                    _wait_for(_main_armed, timeout=10)
                    _push_upgrade_event("ev-upg-all", "U1", "post-upgrade ordinary message", "1700009001.000100")
                    wait_out, wait_err = wait_proc.communicate(timeout=5)
                    assert wait_proc.returncode == 0, wait_err
                    delivered = json.loads(wait_out)
                    assert delivered["event_id"] == "ev-upg-all"
                    assert delivered["via"] == "channel_all"
                    assert delivered["sender"] == "U1"

                    _push_upgrade_event("ev-upg-drop", "U_UNLISTED", "<@UBOT1> hello", "1700009002.000100")
                    drop_json = _run_upgrade_slack("status", "--json")
                    assert drop_json.returncode == 0, drop_json.stderr
                    assert json.loads(drop_json.stdout)["dropped_unlisted_mentions"] == 1
                    drop_txt = _run_upgrade_slack("status")
                    assert drop_txt.returncode == 0, drop_txt.stderr
                    assert "Dropped unlisted bot mentions: 1" in drop_txt.stdout
                finally:
                    if wait_proc is not None and wait_proc.poll() is None:
                        wait_proc.terminate()
                        wait_proc.wait(timeout=5)
                    _run_upgrade_slack("stop")

            # Older running listener omitting dropped_unlisted_mentions reports null / unavailable.
            old_ready = slack_tmp / "ready"
            old_script = (
                "import json, os, signal, sys\n"
                "from pathlib import Path\n"
                "from forge import slack_inbox\n"
                "inbox_path = slack_inbox.inbox(Path(sys.argv[1]), 'U1')\n"
                "stop = False\n"
                "def _sig(*_a):\n"
                "    global stop\n"
                "    stop = True\n"
                "signal.signal(signal.SIGTERM, _sig)\n"
                "with slack_inbox.open_inbox(inbox_path) as server:\n"
                "    server.settimeout(0.1)\n"
                "    Path(sys.argv[2]).write_text('ready', encoding='utf-8')\n"
                "    while not stop:\n"
                "        try:\n"
                "            conn, _ = server.accept()\n"
                "        except TimeoutError:\n"
                "            continue\n"
                "        with conn:\n"
                "            conn.recv(4096)\n"
                "            reply = {'ok': True, 'running': True, 'connected': True, 'pid': os.getpid(), 'sessions': []}\n"
                "            conn.sendall(json.dumps(reply).encode() + b'\\n')\n"
            )
            old_proc = subprocess.Popen(
                [sys.executable, "-P", "-c", old_script, str(slack_cfg_dir), str(old_ready)],
                cwd=upgrade_repo_path, env=slack_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                _wait_for(old_ready.exists, timeout=10)
                old_json_res = _run_upgrade_slack("status", "--json")
                assert old_json_res.returncode == 0, old_json_res.stderr
                assert json.loads(old_json_res.stdout)["dropped_unlisted_mentions"] is None
                old_txt_res = _run_upgrade_slack("status")
                assert old_txt_res.returncode == 0, old_txt_res.stderr
                assert (
                    "Dropped unlisted bot mentions: unavailable (older listener; "
                    "restart with: forge-slack stop && forge-slack listen --background)"
                ) in old_txt_res.stdout
            finally:
                old_proc.terminate()
                old_proc.wait(timeout=5)
        finally:
            (upgrade_repo_path / "forge.toml").write_text(orig_forge_toml, encoding="utf-8")

    # After upgrade, pause the unrelated after-upgrade fix through the CLI without recreating the
    # pre-upgrade legacy park, and observe the installed runner reclassify and recover parked-old
    # as well as pick up orphan-before-upgrade on its FIRST eligible pass without `forge next`
    # or a new start (independently of parked-old, after-upgrade, or timer rescans).
    assert not orphan_tree.exists()
    stopped_after = installed_repo.forge("stop", item)
    assert stopped_after.returncode == 0, stopped_after.stdout + stopped_after.stderr
    upgrade.env.open_pr("")
    upgrade.env.gh.respond("pr", "view", stdout=json.dumps({"url": "https://github.com/acme/shop/pull/7"}))
    upgrade.env.reviews(CLEAN, CLEAN, CLEAN, CLEAN)
    state_file = tmp_path / "config" / "forge" / "runner.json"
    release_others = tmp_path / "release-other-items"
    gh_path = upgrade.repo.bin / "gh"
    gh_original = gh_path.read_text(encoding="utf-8")
    hold_hook = (
        "import os as _hold_os, pathlib as _hold_p, time as _hold_t\n"
        f"_hold_cwd = _hold_os.getcwd()\n"
        f"if ({parked_item!r} in _hold_cwd or {item!r} in _hold_cwd) and not _hold_p.Path({release_others.as_posix()!r}).exists():\n"
        "    _hold_end = _hold_t.monotonic() + 60\n"
        f"    while not _hold_p.Path({release_others.as_posix()!r}).exists() and _hold_t.monotonic() < _hold_end:\n"
        "        _hold_t.sleep(0.05)\n"
    )
    first_nl = gh_original.index("\n") + 1
    gh_path.write_text(gh_original[:first_nl] + hold_hook + gh_original[first_nl:], encoding="utf-8")

    def _upgrade_runner_detail() -> str:
        log = (runner_dir / "runner.log").read_text("utf-8") if (runner_dir / "runner.log").exists() else ""
        outs = [f"--- {p.name} ---\n{p.read_text('utf-8', errors='replace')}"
                for p in sorted(runner_dir.glob("land-*.log"))]
        return f"LOG:\n{log}\nOUTS:\n" + "\n".join(outs)

    idle_site = tmp_path / "idle-site"
    idle_site.mkdir(exist_ok=True)
    (idle_site / "sitecustomize.py").write_text(
        "import os\n"
        "if hasattr(os, 'getloadavg'):\n"
        "    os.getloadavg = lambda: (0.0, 0.0, 0.0)\n"
        "try:\n"
        "    from forge import machine\n"
        "    machine.memory = lambda: dict(total_bytes=16_000_000_000, available_bytes=8_000_000_000)\n"
        "    machine.busy_runners = lambda: 0\n"
        "except Exception:\n"
        "    pass\n",
        encoding="utf-8",
    )
    try:
        with monkeypatch.context() as run_installed:
            run_installed.delenv("FORGE_NO_RUNNER", raising=False)
            run_installed.setenv("PYTHONPATH", os.pathsep.join(
                filter(None, (str(idle_site), os.environ.get("PYTHONPATH")))))
            run_installed.setenv("FORGE_RUNNER_TICK", "0.05")
            # Disable periodic timer rescans so orphan pickup must happen on the first eligible pass.
            run_installed.setenv("FORGE_RUNNER_PASS", "3600")
            run_installed.setenv("FORGE_NETWORK_RETRY_WAIT", "0.05")
            started_runner = installed_repo.forge("lanes")
            assert started_runner.returncode == 0, started_runner.stdout + started_runner.stderr
        # While parked-old and after-upgrade are still held in their first GitHub call (neither has
        # exited to trigger another pass) and timer rescans are disabled, orphan-before-upgrade must
        # already be picked up on the runner's first eligible pass and reach Ready.
        _wait_for(
            lambda: orphan_tree.is_dir()
            and (runner_dir / "runner.log").exists()
            and f"Ready: {orphan_item} has a clean review and green checks." in (runner_dir / "runner.log").read_text("utf-8"),
            timeout=60,
            detail=_upgrade_runner_detail,
        )
        log_during_first_pass = (runner_dir / "runner.log").read_text("utf-8")
        assert f"Ready: {parked_item}" not in log_during_first_pass, log_during_first_pass
        assert f"Ready: {item}" not in log_during_first_pass, log_during_first_pass
        # Now release parked-old and after-upgrade and confirm parked-old also completes recovery.
        release_others.touch()
        _wait_for(
            lambda: (runner_dir / "runner.log").exists()
            and f"Ready: {parked_item} has a clean review and green checks." in (runner_dir / "runner.log").read_text("utf-8")
            and f"{parked_item} is ready; a human merges its pull request" in installed_repo.forge("next", "--offline").stdout
            and f"{orphan_item} is ready; a human merges its pull request" in installed_repo.forge("next", "--offline").stdout,
            timeout=90,
            detail=_upgrade_runner_detail,
        )
        assert f'version = "{release}"' in (parked_tree / "forge.toml").read_text(encoding="utf-8")
        assert orphan_tree.is_dir()
        assert f'version = "{release}"' in (orphan_tree / "forge.toml").read_text(encoding="utf-8")
        assert f"[{name}]" not in (runner_dir / "runner.log").read_text("utf-8")
        offline_after = installed_repo.forge("next", "--offline")
        assert offline_after.returncode == 0, offline_after.stderr
        assert f"{parked_item} is ready; a human merges its pull request" in offline_after.stdout, offline_after.stdout
        assert f"{orphan_item} is ready; a human merges its pull request" in offline_after.stdout, offline_after.stdout
        assert "This fix pins Forge v1.0.0" not in offline_after.stdout, offline_after.stdout
        _wait_for(
            lambda: all(f"Started {item} on " in (runner_dir / "runner.log").read_text("utf-8")
                        for item in (first, last)),
            timeout=90,
            detail=_upgrade_runner_detail,
        )
        dispatched = (runner_dir / "runner.log").read_text("utf-8")
        assert dispatched.index(f"Started {first} on ") < dispatched.index(f"Started {last} on "), dispatched
        assert upgrade.repo.git("branch", "--list", f"task/{dispatch}-HELD") == "", dispatched
        assert f"Started {held} on " not in dispatched, dispatched
    finally:
        release_others.touch()
        gh_path.write_text(gh_original, encoding="utf-8")
        if state_file.is_file():
            pid = json.loads(state_file.read_text(encoding="utf-8")).get("pid")
            if isinstance(pid, int):
                try:
                    if os.name != "nt":
                        os.killpg(pid, signal.SIGTERM)
                    else:
                        os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
        _wait_for(lambda: _lock_is_free(_runner_lock(tmp_path)), timeout=30)
        state_file.unlink(missing_ok=True)
