"""Prove [slack] app name validation, private override, and Slack card footer fallback."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from test_slack_ux2 import FAKE_SETUP_WEB_CLIENT, _init_git_repo
from test_slack_wake import SOURCE

STORY = "fix-slack-card-app-name"


def _slack_env(
    home: Path,
    xdg: Path,
    fake_modules: Path,
    posts_log: Path,
) -> dict[str, str]:
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{SOURCE}",
        "FORGE_TEST_POSTS": str(posts_log),
    }
    for key in (
        "FORGE_SLACK_APP_TOKEN",
        "FORGE_SLACK_BOT_TOKEN",
        "CLAUDECODE",
        "CODEX_THREAD_ID",
        "ANTIGRAVITY_CONVERSATION_ID",
        "ANTIGRAVITY_APP_DATA_DIR",
        "T3_ACP_MCP_NODE",
    ):
        env.pop(key, None)
    return env


def _write_private_toml(xdg: Path, content: str) -> Path:
    forge_dir = xdg / "forge"
    forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = forge_dir / "slack.toml"
    path.write_text(content, encoding="utf-8")
    path.chmod(0o600)
    return path


def _run_slack(cwd: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "forge.slack", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _footer_text(post: dict) -> str:
    return post["blocks"][1]["elements"][0]["text"]


@pytest.mark.platform
def test_1_slack_card_footer_app_name_and_validation(repo, tmp_path):
    """[slack] name validates loudly, private slack.toml overrides it, and footers fall back name -> alias -> Symphony Forge."""
    version = repo.forge("--version").stdout.split()[-1]
    proj = _init_git_repo(tmp_path / "app-repo")
    subprocess.run(
        [
            "git", "-C", str(proj),
            "-c", "user.name=Ravi", "-c", "user.email=ravi@example.invalid",
            "commit", "--allow-empty", "-qm", "init",
        ],
        check=True,
    )

    # 1. Valid non-empty single-line [slack] name is accepted by forge.
    (proj / "forge.toml").write_text(
        f'version = "{version}"\n\n'
        '[slack]\n'
        'name = "  Ukti Studio  "\n'
        'channel = "C100"\n'
        'alias = "ukti"\n',
        encoding="utf-8",
    )
    ok_doc = repo.forge("doctor", cwd=proj)
    assert "[slack] table is not usable" not in ok_doc.stderr
    assert "'slack' is not a forge.toml key" not in ok_doc.stderr

    # 2. Invalid [slack] name values in forge.toml are refused loudly.
    invalid_values = ('""', '"   "', "123", '"Ukti\\nStudio"', '"Ukti\\rStudio"')
    for raw_val in invalid_values:
        (proj / "forge.toml").write_text(
            f'version = "{version}"\n\n[slack]\nname = {raw_val}\nchannel = "C100"\n',
            encoding="utf-8",
        )
        bad_doc = repo.forge("doctor", cwd=proj)
        assert bad_doc.returncode != 0, raw_val
        assert "slack.name must be a non-empty single-line string" in bad_doc.stderr, bad_doc.stderr

    if os.name != "posix":
        return

    home = tmp_path / "home"
    home.mkdir()
    xdg = tmp_path / "config"
    posts_log = tmp_path / "posts.jsonl"
    fake_modules = tmp_path / "fake"
    fake_modules.mkdir()
    (fake_modules / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")
    env = _slack_env(home, xdg, fake_modules, posts_log)

    base_private = (
        'app_token = "xapp-test-1"\n'
        'bot_token = "xoxb-test-1"\n'
        'team_id = "T1"\n'
        'user_id = "U1"\n'
        'machine = "dev-box"\n\n'
        '[bots]\n'
        'B1 = "U1"\n\n'
        '[people]\n'
        'ravi = "U1"\n\n'
    )

    # 3. forge-slack send shows stripped [slack] name from forge.toml in the card footer.
    (proj / "forge.toml").write_text(
        f'version = "{version}"\n\n'
        '[slack]\n'
        'name = "  Ukti Studio  "\n'
        'channel = "C100"\n'
        'alias = "ukti"\n',
        encoding="utf-8",
    )
    _write_private_toml(
        xdg,
        base_private
        + f'[projects.{json.dumps(str(proj.resolve()))}]\n'
        + 'sessions = ["main"]\n',
    )
    res_repo_name = _run_slack(proj, env, "send", "From repo name.")
    assert res_repo_name.returncode == 0, res_repo_name.stderr

    # 4. Private slack.toml project name overrides repo forge.toml [slack] name.
    _write_private_toml(
        xdg,
        base_private
        + f'[projects.{json.dumps(str(proj.resolve()))}]\n'
        + 'name = "Private Override"\n'
        + 'sessions = ["main"]\n',
    )
    res_priv_name = _run_slack(proj, env, "send", "From private override.")
    assert res_priv_name.returncode == 0, res_priv_name.stderr

    # 5. Without name, card footer falls back to alias.
    (proj / "forge.toml").write_text(
        f'version = "{version}"\n\n[slack]\nchannel = "C100"\nalias = "ukti"\n',
        encoding="utf-8",
    )
    _write_private_toml(
        xdg,
        base_private
        + f'[projects.{json.dumps(str(proj.resolve()))}]\n'
        + 'sessions = ["main"]\n',
    )
    res_alias = _run_slack(proj, env, "send", "From alias fallback.")
    assert res_alias.returncode == 0, res_alias.stderr

    # 6. Without name or alias, card footer falls back to Symphony Forge.
    (proj / "forge.toml").write_text(
        f'version = "{version}"\n\n[slack]\nchannel = "C100"\n',
        encoding="utf-8",
    )
    res_default = _run_slack(proj, env, "send", "From default fallback.")
    assert res_default.returncode == 0, res_default.stderr

    posts = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines()]
    assert len(posts) == 4
    assert _footer_text(posts[0]) == "⚒️ Ukti Studio · ravi (main) · dev-box"
    assert _footer_text(posts[1]) == "⚒️ Private Override · ravi (main) · dev-box"
    assert _footer_text(posts[2]) == "⚒️ ukti · ravi (main) · dev-box"
    assert _footer_text(posts[3]) == "⚒️ Symphony Forge · ravi (main) · dev-box"

    # 7. Invalid project name in private slack.toml or repo forge.toml is refused loudly by forge-slack.
    for raw_val in ('""', '"   "', "42", '"Bad\\nName"'):
        _write_private_toml(
            xdg,
            base_private
            + f'[projects.{json.dumps(str(proj.resolve()))}]\n'
            + f'name = {raw_val}\n'
            + 'sessions = ["main"]\n',
        )
        bad_priv = _run_slack(proj, env, "send", "Should fail.")
        assert bad_priv.returncode != 0, raw_val
        assert "non-empty single-line string" in bad_priv.stderr, bad_priv.stderr

    _write_private_toml(
        xdg,
        base_private
        + f'[projects.{json.dumps(str(proj.resolve()))}]\n'
        + 'sessions = ["main"]\n',
    )
    (proj / "forge.toml").write_text(
        f'version = "{version}"\n\n[slack]\nname = "Bad\\nRepo"\nchannel = "C100"\n',
        encoding="utf-8",
    )
    bad_repo = _run_slack(proj, env, "send", "Should fail.")
    assert bad_repo.returncode != 0
    assert "slack.name must be a non-empty single-line string" in bad_repo.stderr
