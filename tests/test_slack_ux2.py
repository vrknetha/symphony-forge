"""Prove guided Slack setup, workspace-safe atomic merges, and [people] name addressing."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import tomllib

import pytest

from test_slack_wake import SOURCE

STORY = "FORGE-SLACK-UX-2"

FAKE_SETUP_WEB_CLIENT = '''
import json as _json
import os as _os
from pathlib import Path as _Path
import slack_sdk as _slack_sdk
from slack_sdk.errors import SlackApiError as _SlackApiError


class FakeSetupWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self):
        fail = _os.environ.get("FORGE_TEST_AUTH_FAIL")
        if fail:
            raise _SlackApiError(f"Slack error: {fail}", {"ok": False, "error": fail})
        raw = _os.environ.get("FORGE_TEST_AUTH_MAP")
        if raw:
            mapping = _json.loads(raw)
            if self.token in mapping:
                return mapping[self.token]
        return {
            "ok": True,
            "team_id": _os.environ.get("FORGE_TEST_TEAM_ID", "T1"),
            "bot_id": _os.environ.get("FORGE_TEST_BOT_ID", "B1"),
            "user_id": _os.environ.get("FORGE_TEST_BOT_USER_ID", "UBOT1"),
            "user": _os.environ.get("FORGE_TEST_BOT_NAME", "forge-bot"),
        }

    def conversations_history(self, *, channel, limit=1, **kwargs):
        err = _os.environ.get("FORGE_TEST_CHANNEL_ERROR")
        if err:
            payload = {"ok": False, "error": err}
            needed = _os.environ.get("FORGE_TEST_CHANNEL_NEEDED")
            if needed:
                payload["needed"] = needed
            raise _SlackApiError(f"Slack error: {err}", payload)
        return {"ok": True, "messages": []}

    def chat_postMessage(self, *, channel, text, thread_ts=None, blocks=None, **kwargs):
        log_path = _Path(_os.environ["FORGE_TEST_POSTS"])
        existing = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
        seq = len(existing) + 1
        ts = f"1700000100.{seq:06d}"
        entry = {
            "channel": channel,
            "text": text,
            "blocks": blocks,
            "ts": ts,
            "thread_ts": thread_ts,
        }
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(_json.dumps(entry) + "\\n")
        return {"ok": True, "channel": channel, "ts": ts}


_slack_sdk.WebClient = FakeSetupWebClient
'''


def _init_git_repo(path: Path, *, user_name: str | None = None) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    if user_name is not None:
        subprocess.run(["git", "config", "user.name", user_name], cwd=path, check=True)
    return path.resolve()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_1_guided_setup_and_people_name_addressing():
    with tempfile.TemporaryDirectory(prefix="sux2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        posts_log = root / "posts.jsonl"
        stub = root / "stub"
        stub.mkdir()
        (stub / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")

        repo_a = _init_git_repo(root / "repo-a", user_name="Git Fallback Name")
        repo_b = _init_git_repo(root / "repo-b")

        base_env = {
            **{
                k: v for k, v in os.environ.items()
                if k not in (
                    "FORGE_SLACK_APP_TOKEN",
                    "FORGE_SLACK_BOT_TOKEN",
                    "T3_ACP_MCP_NODE",
                    "ANTIGRAVITY_CONVERSATION_ID",
                    "ANTIGRAVITY_APP_DATA_DIR",
                    "CODEX_THREAD_ID",
                    "CLAUDECODE",
                )
                and not k.startswith("T3_CODE_")
            },
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg),
            "PYTHONPATH": os.pathsep.join([str(stub), str(SOURCE)]),
            "FORGE_TEST_POSTS": str(posts_log),
        }

        def run_slack(
            *args: str,
            cwd: Path = repo_a,
            extra_env: dict[str, str] | None = None,
            stdin_text: str | None = None,
        ) -> subprocess.CompletedProcess[str]:
            env = {**base_env, **(extra_env or {})}
            return subprocess.run(
                [sys.executable, "-m", "forge.slack", *args],
                cwd=cwd,
                env=env,
                input=stdin_text,
                capture_output=True,
                text=True,
                timeout=15,
            )

        app_secret = "xapp-1-secret-setup-token"
        bot_secret = "xoxb-secret-setup-token"

        # 1. CLI must never accept app_token or bot_token as command-line flags (CWE-214).
        for bad_flag in ("--app-token", "--bot-token"):
            refused_flag = run_slack(
                "setup", "--non-interactive", bad_flag, "xapp-leak",
                "--user-id", "U1", "--channel", "C1",
            )
            assert refused_flag.returncode != 0
            assert "unrecognized arguments" in refused_flag.stderr

        # 2. Missing required fields in --non-interactive refuse cleanly without hanging on stdin.
        missing_tokens = run_slack("setup", "--non-interactive", "--user-id", "U1", "--channel", "C1")
        assert missing_tokens.returncode == 1
        assert "FORGE_SLACK_APP_TOKEN" in missing_tokens.stderr

        missing_channel = run_slack(
            "setup", "--non-interactive", "--user-id", "U1",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_secret, "FORGE_SLACK_BOT_TOKEN": bot_secret},
        )
        assert missing_channel.returncode == 1
        assert "--channel" in missing_channel.stderr

        # 3. auth.test failure refuses cleanly without leaking tokens.
        auth_fail = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={
                "FORGE_SLACK_APP_TOKEN": app_secret,
                "FORGE_SLACK_BOT_TOKEN": bot_secret,
                "FORGE_TEST_AUTH_FAIL": "invalid_auth",
            },
        )
        assert auth_fail.returncode == 1
        assert "invalid_auth" in auth_fail.stderr
        assert app_secret not in auth_fail.stdout + auth_fail.stderr
        assert bot_secret not in auth_fail.stdout + auth_fail.stderr

        # 4. not_in_channel and missing_scope refuse with actionable guidance.
        not_in_ch = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={
                "FORGE_SLACK_APP_TOKEN": app_secret,
                "FORGE_SLACK_BOT_TOKEN": bot_secret,
                "FORGE_TEST_BOT_NAME": "ravi-bot",
                "FORGE_TEST_CHANNEL_ERROR": "not_in_channel",
            },
        )
        assert not_in_ch.returncode == 1
        assert "/invite @ravi-bot" in not_in_ch.stderr

        missing_scope = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={
                "FORGE_SLACK_APP_TOKEN": app_secret,
                "FORGE_SLACK_BOT_TOKEN": bot_secret,
                "FORGE_TEST_CHANNEL_ERROR": "missing_scope",
                "FORGE_TEST_CHANNEL_NEEDED": "channels:history",
            },
        )
        assert missing_scope.returncode == 1
        assert "channels:history" in missing_scope.stderr

        # 5. Setup via protected environment variables creates private 0600 slack.toml
        #    and prints a token-free teammate share snippet.
        ok_env = run_slack(
            "setup", "--non-interactive",
            "--user-id", "U1",
            "--channel", "C1",
            "--session", "main",
            "--session", "ui",
            "--name", "Ravi",
            "--machine", "ravi-mbp",
            extra_env={
                "FORGE_SLACK_APP_TOKEN": app_secret,
                "FORGE_SLACK_BOT_TOKEN": bot_secret,
                "FORGE_TEST_TEAM_ID": "T1",
                "FORGE_TEST_BOT_ID": "B1",
                "FORGE_TEST_BOT_USER_ID": "UBOT1",
            },
        )
        assert ok_env.returncode == 0, ok_env.stderr
        assert app_secret not in ok_env.stdout + ok_env.stderr
        assert bot_secret not in ok_env.stdout + ok_env.stderr
        assert 'B1 = "U1"' in ok_env.stdout
        assert 'Ravi = "U1"' in ok_env.stdout

        config_path = xdg / "forge" / "slack.toml"
        assert config_path.is_file()
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700
        parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
        assert parsed["team_id"] == "T1"
        assert parsed["user_id"] == "U1"
        assert parsed["machine"] == "ravi-mbp"
        assert parsed["bots"] == {"B1": "U1"}
        assert parsed["people"] == {"Ravi": "U1"}
        assert parsed["projects"][str(repo_a)] == {"channel": "C1", "sessions": ["main", "ui"]}

        # 6. Workspace mismatch refuses loudly and leaves existing slack.toml untouched.
        original_bytes = config_path.read_bytes()
        mismatch = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": "xapp-other", "bot_token": "xoxb-other"}),
            extra_env={"FORGE_TEST_TEAM_ID": "T_OTHER", "FORGE_TEST_BOT_ID": "B_OTHER"},
        )
        assert mismatch.returncode == 1
        assert "Workspace mismatch" in mismatch.stderr
        assert "T1" in mismatch.stderr and "T_OTHER" in mismatch.stderr
        assert config_path.read_bytes() == original_bytes

        # 7. Invalid merged config (duplicate channel C1 on repo_b) refuses before writing
        #    and leaves existing slack.toml intact.
        broken_merge = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C1",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_secret, "bot_token": bot_secret}),
            extra_env={"FORGE_TEST_TEAM_ID": "T1", "FORGE_TEST_BOT_ID": "B1"},
        )
        assert broken_merge.returncode == 1
        assert "distinct channel" in broken_merge.stderr
        assert config_path.read_bytes() == original_bytes

        # 8. Valid second-project merge via --tokens-stdin preserves existing [bots], [people],
        #    and repo_a, and sets main = false with --secondary and alias.
        merged_ok = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            "--session", "vm-main", "--alias", "mainline", "--secondary",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_secret, "bot_token": bot_secret}),
            extra_env={"FORGE_TEST_TEAM_ID": "T1", "FORGE_TEST_BOT_ID": "B1"},
        )
        assert merged_ok.returncode == 0, merged_ok.stderr
        assert app_secret not in merged_ok.stdout + merged_ok.stderr
        assert bot_secret not in merged_ok.stdout + merged_ok.stderr
        merged = tomllib.loads(config_path.read_text(encoding="utf-8"))
        assert merged["bots"] == {"B1": "U1"}
        assert merged["people"] == {"Ravi": "U1"}
        assert merged["projects"][str(repo_a)] == {"channel": "C1", "sessions": ["main", "ui"]}
        assert merged["projects"][str(repo_b)] == {
            "channel": "C2",
            "sessions": ["vm-main"],
            "alias": "mainline",
            "main": False,
        }

        # 9. [people] validation refuses invalid keys/values in slack.toml.
        good_text = config_path.read_text(encoding="utf-8")
        for bad_people in (
            '[people]\n"bad:name" = "U2"\n',
            '[people]\n"two words" = "U2"\n',
            '[people]\nsakshi = "NOT_A_USER"\n',
            '[people]\nsakshi = "U2"\nSakshi = "U3"\n',
        ):
            config_path.write_text(
                good_text.replace('[people]\nRavi = "U1"\n', bad_people),
                encoding="utf-8",
            )
            config_path.chmod(0o600)
            bad_cfg = run_slack("send", "--to", "forge-all", "Hello")
            assert bad_cfg.returncode == 1
            assert "[people]" in bad_cfg.stderr

        # Restore valid config and add Sakshi under [people].
        config_path.write_text(
            good_text.replace('[people]\nRavi = "U1"\n', '[people]\nRavi = "U1"\nsakshi = "U2"\n'),
            encoding="utf-8",
        )
        config_path.chmod(0o600)

        # 10. Friendly [people] name addressing: sakshi, @sakshi, "sakshi ui:", case-insensitive,
        #     raw <@U2>, forge-all, and readable signature (while wire From line stays U1).
        cases = [
            ("sakshi", "<@U2>"),
            ("@sakshi", "<@U2>"),
            ("sakshi ui:", "<@U2> ui:"),
            ("@Sakshi ui:", "<@U2> ui:"),
            ("<@U2>", "<@U2>"),
            ("forge-all", "forge-all"),
        ]
        for raw_to, expected_line1 in cases:
            sent = run_slack("send", "--to", raw_to, "--session", "main", f"Ping via {raw_to}")
            assert sent.returncode == 0, sent.stderr

        posts = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines() if line]
        assert len(posts) == len(cases)
        for post, (raw_to, expected_line1) in zip(posts, cases):
            lines = post["text"].splitlines()
            assert lines[0] == expected_line1, (raw_to, lines)
            assert lines[1] == "From U1 main"
            sig = post["blocks"][1]["elements"][0]["text"]
            assert "Ravi (main)" in sig
            assert "U1" not in sig

        # 11. Unknown teammate name is refused loudly naming configured [people].
        unknown = run_slack("send", "--to", "alex", "Are you there?")
        assert unknown.returncode == 1
        assert "Unknown Slack person 'alex'" in unknown.stderr
        assert "Ravi" in unknown.stderr and "sakshi" in unknown.stderr

        # 12. Guides stay within skill.md byte limit and document coordinator-managed CLI.
        repo_root = SOURCE.parent
        skill_bytes = (repo_root / "src/forge/templates/skill.md").read_bytes()
        assert len(skill_bytes) < 61_500, f"skill.md is {len(skill_bytes)} bytes"
        ref_text = (repo_root / "src/forge/templates/run-reference.md").read_text(encoding="utf-8")
        assert "Users do not run `forge-slack` CLI commands themselves" in ref_text
        assert "forge-slack setup --non-interactive" in ref_text
        assert "request_secret" in ref_text
        for synced in (
            repo_root / ".claude/skills/forge/run-reference.md",
            repo_root / ".codex/skills/forge/run-reference.md",
        ):
            assert synced.read_text(encoding="utf-8") == ref_text
