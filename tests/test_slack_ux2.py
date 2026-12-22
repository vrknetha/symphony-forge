"""Prove guided Slack setup, workspace-safe atomic merges, and [people] name addressing."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import tomllib

import pytest

from test_slack_wake import SOURCE, UUID_API, _wait_until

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

    def _log_call(self, method, **details):
        log_env = _os.environ.get("FORGE_TEST_API_CALLS")
        if not log_env:
            return
        with _Path(log_env).open("a", encoding="utf-8") as handle:
            handle.write(_json.dumps({"method": method, "token": self.token, **details}) + "\\n")

    def auth_test(self):
        self._log_call("auth_test")
        if _os.environ.get("FORGE_TEST_AUTH_VALUE_ERROR"):
            raise ValueError(f"Invalid header value b'Bearer {self.token}'")
        hold_ready = _os.environ.get("FORGE_TEST_HOLD_READY")
        hold_release = _os.environ.get("FORGE_TEST_HOLD_RELEASE")
        if hold_ready and hold_release:
            _Path(hold_ready).write_text("ready", encoding="utf-8")
            deadline = __import__("time").monotonic() + 10.0
            while not _Path(hold_release).exists() and __import__("time").monotonic() < deadline:
                __import__("time").sleep(0.02)
        auth_map = _json.loads(_os.environ.get("FORGE_TEST_AUTH_MAP", "{}"))
        entry = auth_map.get(self.token)
        if not entry:
            raise _SlackApiError("Slack error: invalid_auth", {"ok": False, "error": "invalid_auth"})
        if not entry.get("ok", True):
            code = entry.get("error", "invalid_auth")
            raise _SlackApiError(f"Slack error: {code}", {"ok": False, "error": code})
        return entry

    def conversations_history(self, *, channel, limit=1, **kwargs):
        self._log_call("conversations_history", channel=channel, limit=limit)
        access_map = _json.loads(_os.environ.get("FORGE_TEST_CHANNEL_ACCESS", "{}"))
        per_token = access_map.get(self.token, {})
        rule = per_token.get(channel)
        if rule == "ok":
            return {"ok": True, "messages": []}
        if isinstance(rule, dict):
            code = rule.get("error", "not_in_channel")
            payload = {"ok": False, "error": code}
            if rule.get("needed"):
                payload["needed"] = rule["needed"]
            raise _SlackApiError(f"Slack error: {code}", payload)
        raise _SlackApiError("Slack error: not_in_channel", {"ok": False, "error": "not_in_channel"})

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


def _extract_share_lines(stdout: str) -> tuple[str, str]:
    lines = stdout.splitlines()
    bot_idx = lines.index("  Under [bots]:")
    people_idx = lines.index("  Under [people]:")
    return lines[bot_idx + 1].strip(), lines[people_idx + 1].strip()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_1_guided_setup_and_people_name_addressing():
    import pty

    with tempfile.TemporaryDirectory(prefix="sux2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        posts_log = root / "posts.jsonl"
        calls_log = root / "api_calls.jsonl"
        stub = root / "stub"
        stub.mkdir()
        (stub / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")

        repo_a = _init_git_repo(root / "repo-a", user_name="Git Fallback Name")
        repo_b = _init_git_repo(root / "repo-b")

        app_1 = "xapp-1-first-secret"
        bot_1 = "xoxb-first-secret"
        app_2 = "xapp-2-replacement-secret"
        bot_2 = "xoxb-replacement-secret"
        bot_no_user = "xoxb-replacement-no-bot-user"
        bot_partial = "xoxb-partial-channels-secret"
        bot_missing_scope = "xoxb-missing-scope-secret"
        bot_other_team = "xoxb-other-workspace-secret"

        auth_map = {
            bot_1: {"ok": True, "team_id": "T1", "bot_id": "B1", "user_id": "UBOT1", "user": "ravi-bot"},
            bot_2: {"ok": True, "team_id": "T1", "bot_id": "B2", "user_id": "UBOT2", "user": "ravi-vm-bot"},
            bot_no_user: {"ok": True, "team_id": "T1", "bot_id": "B5", "user": "no-uid-bot"},
            bot_partial: {"ok": True, "team_id": "T1", "bot_id": "B3", "user_id": "UBOT3", "user": "partial-bot"},
            bot_missing_scope: {"ok": True, "team_id": "T1", "bot_id": "B4", "user_id": "UBOT4", "user": "scope-bot"},
            bot_other_team: {"ok": True, "team_id": "T_OTHER", "bot_id": "B_OTHER", "user_id": "UBOTO", "user": "other-bot"},
        }
        channel_access = {
            bot_1: {"C1": "ok"},
            bot_2: {"C1": "ok", "C2": "ok"},
            bot_no_user: {"C1": "ok", "C2": "ok"},
            bot_partial: {"C2": "ok"},
            bot_missing_scope: {"C1": {"error": "missing_scope", "needed": "channels:history"}},
            bot_other_team: {"C1": "ok", "C2": "ok"},
        }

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
            "FORGE_TEST_API_CALLS": str(calls_log),
            "FORGE_TEST_AUTH_MAP": json.dumps(auth_map),
            "FORGE_TEST_CHANNEL_ACCESS": json.dumps(channel_access),
        }

        def run_slack(
            *args: str,
            cwd: Path = repo_a,
            extra_env: dict[str, str] | None = None,
            stdin_text: str | None = None,
            start_new_session: bool = False,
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
                start_new_session=start_new_session,
            )

        def read_api_calls() -> list[dict]:
            if not calls_log.exists():
                return []
            return [json.loads(line) for line in calls_log.read_text(encoding="utf-8").splitlines() if line]

        # 1. CLI must never accept tokens as flags/args AND must never echo rejected secrets to stderr,
        #    including JSON payloads mistakenly passed as arguments to --tokens-stdin.
        for bad_args, leaked_values in (
            (
                ["setup", "--non-interactive", "--app-token", "xapp-leak-flag", "--user-id", "U1", "--channel", "C1"],
                ("xapp-leak-flag",),
            ),
            (
                ["setup", "--non-interactive", "--bot-token=xoxb-leak-eq", "--user-id", "U1", "--channel", "C1"],
                ("xoxb-leak-eq",),
            ),
            (
                ["setup", "--non-interactive", "xapp-leak-pos", "--user-id", "U1", "--channel", "C1"],
                ("xapp-leak-pos",),
            ),
            (
                [
                    "setup", "--non-interactive", "--tokens-stdin",
                    json.dumps({"app_token": "xapp-json-leak", "bot_token": "xoxb-json-leak"}),
                    "--user-id", "U1", "--channel", "C1",
                ],
                ("xapp-json-leak", "xoxb-json-leak"),
            ),
            (
                [
                    "setup", "--non-interactive",
                    '--tokens-stdin={"app_token":"raw-secret-a","bot_token":"raw-secret-b"}',
                    "--user-id", "U1", "--channel", "C1",
                ],
                ("raw-secret-a", "raw-secret-b"),
            ),
        ):
            refused_flag = run_slack(*bad_args)
            assert refused_flag.returncode != 0
            assert "Do not pass Slack tokens" in refused_flag.stderr
            combined = refused_flag.stdout + refused_flag.stderr
            for secret in leaked_values:
                assert secret not in combined

        # 2. Visible terminal input must fail closed for both interactive getpass (no echo control)
        #    and --tokens-stdin attached to an interactive PTY.
        no_tty_interactive = run_slack(
            "setup", "--user-id", "U1", "--channel", "C1",
            stdin_text="xapp-visible\nxoxb-visible\n",
            start_new_session=True,
        )
        assert no_tty_interactive.returncode == 1
        assert "Cannot hide terminal input" in no_tty_interactive.stderr
        assert "xapp-visible" not in no_tty_interactive.stdout + no_tty_interactive.stderr

        master_fd, slave_fd = pty.openpty()
        try:
            pty_proc = subprocess.run(
                [
                    sys.executable, "-m", "forge.slack",
                    "setup", "--non-interactive", "--tokens-stdin",
                    "--user-id", "U1", "--channel", "C1",
                ],
                cwd=repo_a,
                env=base_env,
                stdin=slave_fd,
                capture_output=True,
                text=True,
                timeout=15,
            )
        finally:
            os.close(slave_fd)
            os.close(master_fd)
        assert pty_proc.returncode == 1
        assert "interactive terminal" in pty_proc.stderr

        # 3. --tokens-stdin without --non-interactive refuses cleanly before reading stdin.
        stdin_without_flag = run_slack(
            "setup", "--tokens-stdin", "--user-id", "U1", "--channel", "C1",
            stdin_text=json.dumps({"app_token": app_1, "bot_token": bot_1}),
        )
        assert stdin_without_flag.returncode == 1
        assert "--non-interactive" in stdin_without_flag.stderr
        assert app_1 not in stdin_without_flag.stdout + stdin_without_flag.stderr
        assert bot_1 not in stdin_without_flag.stdout + stdin_without_flag.stderr

        # 3b. Embedded whitespace/control chars in tokens refuse BEFORE calling WebClient,
        #     and unexpected ValueError from Slack SDK / http.client is sanitized without leaking tokens.
        calls_log.unlink(missing_ok=True)
        multiline_bot = "xoxb-secret-line1\nX-Injected: secret-line2"
        tab_app = "xapp-secret\twith-tab"
        for bad_app, bad_bot, secrets in (
            (app_1, multiline_bot, ("xoxb-secret-line1", "secret-line2")),
            (tab_app, bot_1, ("xapp-secret", "with-tab")),
        ):
            bad_chars = run_slack(
                "setup", "--non-interactive", "--tokens-stdin",
                "--user-id", "U1", "--channel", "C1",
                stdin_text=json.dumps({"app_token": bad_app, "bot_token": bad_bot}),
            )
            assert bad_chars.returncode == 1
            assert "whitespace or control characters" in bad_chars.stderr
            combined = bad_chars.stdout + bad_chars.stderr
            for secret in secrets:
                assert secret not in combined
        assert read_api_calls() == []

        sdk_val_err = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={
                "FORGE_SLACK_APP_TOKEN": app_1,
                "FORGE_SLACK_BOT_TOKEN": bot_1,
                "FORGE_TEST_AUTH_VALUE_ERROR": "1",
            },
        )
        assert sdk_val_err.returncode == 1
        assert "Could not verify bot_token with Slack" in sdk_val_err.stderr
        assert bot_1 not in sdk_val_err.stdout + sdk_val_err.stderr

        # 3c. Missing required fields in --non-interactive refuse cleanly without hanging on stdin.
        missing_tokens = run_slack("setup", "--non-interactive", "--user-id", "U1", "--channel", "C1")
        assert missing_tokens.returncode == 1
        assert "FORGE_SLACK_APP_TOKEN" in missing_tokens.stderr

        missing_channel = run_slack(
            "setup", "--non-interactive", "--user-id", "U1",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_1, "FORGE_SLACK_BOT_TOKEN": bot_1},
        )
        assert missing_channel.returncode == 1
        assert "--channel" in missing_channel.stderr

        # 4. auth.test failure (unmapped bad token) refuses cleanly without leaking tokens.
        bad_bot_secret = "xoxb-unregistered-bad-secret"
        auth_fail = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_1, "FORGE_SLACK_BOT_TOKEN": bad_bot_secret},
        )
        assert auth_fail.returncode == 1
        assert "invalid_auth" in auth_fail.stderr
        assert app_1 not in auth_fail.stdout + auth_fail.stderr
        assert bad_bot_secret not in auth_fail.stdout + auth_fail.stderr

        # 5. not_in_channel (bot_1 is only in C1, not C9) and missing_scope refuse with guidance.
        not_in_ch = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C9",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_1, "FORGE_SLACK_BOT_TOKEN": bot_1},
        )
        assert not_in_ch.returncode == 1
        assert "/invite @ravi-bot" in not_in_ch.stderr

        missing_scope = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_1, "FORGE_SLACK_BOT_TOKEN": bot_missing_scope},
        )
        assert missing_scope.returncode == 1
        assert "channels:history" in missing_scope.stderr

        # 6. Existing slack.toml with absent/empty team_id refuses before overwriting.
        config_path = xdg / "forge" / "slack.toml"
        config_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        no_team_toml = (
            'app_token = "xapp-old"\n'
            'bot_token = "xoxb-old"\n'
            'user_id = "U1"\n\n'
            "[bots]\n"
            'B_TRUSTED = "U9"\n\n'
            f"[projects.{json.dumps(str(repo_a))}]\n"
            'channel = "C1"\n'
            'sessions = ["main"]\n'
        )
        config_path.write_text(no_team_toml, encoding="utf-8")
        config_path.chmod(0o600)
        missing_team = run_slack(
            "setup", "--non-interactive", "--user-id", "U1", "--channel", "C1",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_1, "FORGE_SLACK_BOT_TOKEN": bot_1},
        )
        assert missing_team.returncode == 1
        assert "missing a valid team_id" in missing_team.stderr
        assert config_path.read_text(encoding="utf-8") == no_team_toml
        config_path.unlink()

        # 7. Setup via protected env vars creates private 0600 slack.toml with exact tokens,
        #    verifies auth.test + conversations.history(C1), and prints valid TOML share lines
        #    (quoting dotted teammate names).
        calls_log.unlink(missing_ok=True)
        ok_env = run_slack(
            "setup", "--non-interactive",
            "--user-id", "U1",
            "--channel", "C1",
            "--session", "main",
            "--session", "ui",
            "--name", "ravi.k",
            "--machine", "ravi-mbp",
            extra_env={"FORGE_SLACK_APP_TOKEN": app_1, "FORGE_SLACK_BOT_TOKEN": bot_1},
        )
        assert ok_env.returncode == 0, ok_env.stderr
        assert app_1 not in ok_env.stdout + ok_env.stderr
        assert bot_1 not in ok_env.stdout + ok_env.stderr

        bot_share_line, people_share_line = _extract_share_lines(ok_env.stdout)
        assert bot_share_line == 'B1 = "U1"'
        assert people_share_line == '"ravi.k" = "U1"'

        # Verify teammate share snippet is valid TOML and works inside a teammate's slack.toml.
        teammate_xdg = root / "teammate-config"
        teammate_toml = (
            'app_token = "xapp-teammate"\n'
            'bot_token = "xoxb-teammate"\n'
            'team_id = "T1"\n'
            'user_id = "U2"\n\n'
            "[bots]\n"
            'B_TEAM = "U2"\n'
            f"{bot_share_line}\n\n"
            "[people]\n"
            'sakshi = "U2"\n'
            f"{people_share_line}\n\n"
            f"[projects.{json.dumps(str(repo_a))}]\n"
            'channel = "C1"\n'
            'sessions = ["main"]\n'
        )
        parsed_teammate = tomllib.loads(teammate_toml)
        assert parsed_teammate["bots"]["B1"] == "U1"
        assert parsed_teammate["people"]["ravi.k"] == "U1"
        (teammate_xdg / "forge").mkdir(mode=0o700, parents=True)
        tm_path = teammate_xdg / "forge" / "slack.toml"
        tm_path.write_text(teammate_toml, encoding="utf-8")
        tm_path.chmod(0o600)
        tm_send = run_slack(
            "send", "--to", "ravi.k", "Testing shared TOML snippet",
            extra_env={"XDG_CONFIG_HOME": str(teammate_xdg)},
        )
        assert tm_send.returncode == 0, tm_send.stderr
        posts_log.unlink(missing_ok=True)

        # Verify exact API calls and saved token values.
        assert read_api_calls() == [
            {"method": "auth_test", "token": bot_1},
            {"method": "conversations_history", "token": bot_1, "channel": "C1", "limit": 1},
        ]
        assert config_path.is_file()
        assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
        assert stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700
        parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
        assert parsed["app_token"] == app_1
        assert parsed["bot_token"] == bot_1
        assert parsed["team_id"] == "T1"
        assert parsed["user_id"] == "U1"
        assert parsed["machine"] == "ravi-mbp"
        assert parsed["bots"] == {"B1": "U1"}
        assert parsed["people"] == {"ravi.k": "U1"}
        assert parsed["projects"][str(repo_a)] == {"channel": "C1", "sessions": ["main", "ui"]}

        # 8. Workspace mismatch refuses loudly and leaves existing slack.toml untouched.
        original_bytes = config_path.read_bytes()
        mismatch = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": "xapp-other", "bot_token": bot_other_team}),
        )
        assert mismatch.returncode == 1
        assert "Workspace mismatch" in mismatch.stderr
        assert "T1" in mismatch.stderr and "T_OTHER" in mismatch.stderr
        assert config_path.read_bytes() == original_bytes

        # 9. Replacing bot credentials with a bot missing access to retained channel C1 refuses
        #    before overwriting and leaves existing slack.toml untouched.
        partial_replace = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_2, "bot_token": bot_partial}),
        )
        assert partial_replace.returncode == 1
        assert "C1" in partial_replace.stderr
        assert "/invite @partial-bot" in partial_replace.stderr
        assert config_path.read_bytes() == original_bytes

        # 10. Conflicting bot owner or teammate name reassignment refuses without modifying file.
        bot_conflict = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U2", "--channel", "C1",
            cwd=repo_a,
            stdin_text=json.dumps({"app_token": app_1, "bot_token": bot_1}),
        )
        assert bot_conflict.returncode == 1
        assert "B1 is already mapped to U1" in bot_conflict.stderr
        assert config_path.read_bytes() == original_bytes

        name_conflict = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U2", "--channel", "C2", "--name", "RAVI.K",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_2, "bot_token": bot_2}),
        )
        assert name_conflict.returncode == 1
        assert "already mapped to U1" in name_conflict.stderr
        assert config_path.read_bytes() == original_bytes

        # 11. Invalid merged config (second repo joining C1 without distinct aliases) refuses before writing.
        broken_merge = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C1",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_2, "bot_token": bot_2}),
        )
        assert broken_merge.returncode == 1
        assert "distinct alias" in broken_merge.stderr
        assert config_path.read_bytes() == original_bytes

        # 12. Valid second-project merge via --tokens-stdin with DISTINCT replacement credentials
        #     verifies both C2 and retained C1, updates explicit bot_user_id from UBOT1 -> UBOT2,
        #     writes new tokens, preserves existing entries, and sets main = false with --secondary and alias.
        with_explicit_bot_uid = config_path.read_text(encoding="utf-8").replace(
            'user_id = "U1"\n', 'user_id = "U1"\nbot_user_id = "UBOT1"\n', 1,
        )
        config_path.write_text(with_explicit_bot_uid, encoding="utf-8")
        config_path.chmod(0o600)
        calls_log.unlink(missing_ok=True)
        merged_ok = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            "--session", "vm-main", "--session", "vm-ui",
            "--alias", "mainline", "--secondary",
            "--name", "RAVI.K",  # identical registration (same U1) is allowed without duplicating
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_2, "bot_token": bot_2}),
        )
        assert merged_ok.returncode == 0, merged_ok.stderr
        assert app_2 not in merged_ok.stdout + merged_ok.stderr
        assert bot_2 not in merged_ok.stdout + merged_ok.stderr
        assert read_api_calls() == [
            {"method": "auth_test", "token": bot_2},
            {"method": "conversations_history", "token": bot_2, "channel": "C2", "limit": 1},
            {"method": "conversations_history", "token": bot_2, "channel": "C1", "limit": 1},
        ]
        merged = tomllib.loads(config_path.read_text(encoding="utf-8"))
        assert merged["app_token"] == app_2
        assert merged["bot_token"] == bot_2
        assert merged["bot_user_id"] == "UBOT2"
        assert merged["bots"] == {"B1": "U1", "B2": "U1"}
        assert merged["people"] == {"ravi.k": "U1"}
        assert merged["projects"][str(repo_a)] == {"channel": "C1", "sessions": ["main", "ui"]}
        assert merged["projects"][str(repo_b)] == {
            "channel": "C2",
            "sessions": ["vm-main", "vm-ui"],
            "alias": "mainline",
            "main": False,
        }

        # Replacing with a bot whose auth.test omits user_id removes the stale bot_user_id override.
        no_uid_replace = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_2, "bot_token": bot_no_user}),
        )
        assert no_uid_replace.returncode == 0, no_uid_replace.stderr
        assert "bot_user_id" not in tomllib.loads(config_path.read_text(encoding="utf-8"))

        # 12b. Concurrent setup sessions serialize final read/merge/validation/write so neither clobbers
        #      the other and a concurrent different-workspace setup is refused cleanly.
        conc_xdg = root / "concurrent-config"
        hold_ready = root / "hold-ready"
        hold_release = root / "hold-release"
        proc_a = subprocess.Popen(
            [
                sys.executable, "-m", "forge.slack",
                "setup", "--non-interactive",
                "--user-id", "U1", "--channel", "C1", "--session", "main", "--name", "Ravi",
            ],
            cwd=repo_a,
            env={
                **base_env,
                "XDG_CONFIG_HOME": str(conc_xdg),
                "FORGE_SLACK_APP_TOKEN": app_2,
                "FORGE_SLACK_BOT_TOKEN": bot_2,
                "FORGE_TEST_HOLD_READY": str(hold_ready),
                "FORGE_TEST_HOLD_RELEASE": str(hold_release),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_until(hold_ready.exists, message="concurrent setup A did not reach auth_test pause")
            # While setup A is paused (having initially seen no slack.toml), setup B writes repo_b.
            proc_b = run_slack(
                "setup", "--non-interactive",
                "--user-id", "U1", "--channel", "C2", "--session", "ops",
                cwd=repo_b,
                extra_env={
                    "XDG_CONFIG_HOME": str(conc_xdg),
                    "FORGE_SLACK_APP_TOKEN": app_2,
                    "FORGE_SLACK_BOT_TOKEN": bot_2,
                },
            )
            assert proc_b.returncode == 0, proc_b.stderr
            hold_release.write_text("go", encoding="utf-8")
            out_a, err_a = proc_a.communicate(timeout=15)
            assert proc_a.returncode == 0, err_a
            assert app_2 not in out_a + err_a and bot_2 not in out_a + err_a
        finally:
            if proc_a.poll() is None:
                proc_a.kill()
                proc_a.wait(timeout=5)
        conc_cfg = tomllib.loads((conc_xdg / "forge" / "slack.toml").read_text(encoding="utf-8"))
        assert set(conc_cfg["projects"]) == {str(repo_a), str(repo_b)}
        assert conc_cfg["projects"][str(repo_a)] == {"channel": "C1", "sessions": ["main"]}
        assert conc_cfg["projects"][str(repo_b)] == {"channel": "C2", "sessions": ["ops"]}

        # Concurrent different-workspace setup starting from no file must refuse after re-reading under lock.
        ws_xdg = root / "concurrent-ws-config"
        ws_ready = root / "ws-ready"
        ws_release = root / "ws-release"
        ws_proc_other = subprocess.Popen(
            [
                sys.executable, "-m", "forge.slack",
                "setup", "--non-interactive",
                "--user-id", "U1", "--channel", "C1",
            ],
            cwd=repo_a,
            env={
                **base_env,
                "XDG_CONFIG_HOME": str(ws_xdg),
                "FORGE_SLACK_APP_TOKEN": "xapp-other-ws",
                "FORGE_SLACK_BOT_TOKEN": bot_other_team,
                "FORGE_TEST_HOLD_READY": str(ws_ready),
                "FORGE_TEST_HOLD_RELEASE": str(ws_release),
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _wait_until(ws_ready.exists, message="concurrent other-workspace setup did not pause")
            ws_proc_t1 = run_slack(
                "setup", "--non-interactive",
                "--user-id", "U1", "--channel", "C2",
                cwd=repo_b,
                extra_env={
                    "XDG_CONFIG_HOME": str(ws_xdg),
                    "FORGE_SLACK_APP_TOKEN": app_2,
                    "FORGE_SLACK_BOT_TOKEN": bot_2,
                },
            )
            assert ws_proc_t1.returncode == 0, ws_proc_t1.stderr
            t1_bytes = (ws_xdg / "forge" / "slack.toml").read_bytes()
            ws_release.write_text("go", encoding="utf-8")
            _, ws_err = ws_proc_other.communicate(timeout=15)
            assert ws_proc_other.returncode == 1
            assert "Workspace mismatch" in ws_err
            assert (ws_xdg / "forge" / "slack.toml").read_bytes() == t1_bytes
        finally:
            if ws_proc_other.poll() is None:
                ws_proc_other.kill()
                ws_proc_other.wait(timeout=5)

        # 13. Repeating setup on existing secondary checkout repo_b without --session or --secondary
        #     preserves configured sessions, alias, main = false, AND any unknown TOML tables/sub-tables.
        extra_toml = (
            config_path.read_text(encoding="utf-8")
            + f"\n[projects.{json.dumps(str(repo_b))}.meta]\n"
            + 'owner_team = "platform"\n'
            + "priority = 2\n\n"
            + "[custom]\n"
            + 'note = "keep-me"\n'
            + "enabled = true\n\n"
            + "[custom.nested]\n"
            + "retries = 3\n\n"
            + "[[extra_hooks]]\n"
            + 'name = "audit"\n'
        )
        config_path.write_text(extra_toml, encoding="utf-8")
        config_path.chmod(0o600)
        refresh_ok = run_slack(
            "setup", "--non-interactive", "--tokens-stdin",
            "--user-id", "U1", "--channel", "C2",
            cwd=repo_b,
            stdin_text=json.dumps({"app_token": app_2, "bot_token": bot_2}),
        )
        assert refresh_ok.returncode == 0, refresh_ok.stderr
        refreshed = tomllib.loads(config_path.read_text(encoding="utf-8"))
        assert refreshed["projects"][str(repo_b)] == {
            "channel": "C2",
            "sessions": ["vm-main", "vm-ui"],
            "alias": "mainline",
            "main": False,
            "meta": {"owner_team": "platform", "priority": 2},
        }
        assert refreshed["custom"] == {"note": "keep-me", "enabled": True, "nested": {"retries": 3}}
        assert refreshed["extra_hooks"] == [{"name": "audit"}]

        # 14. [people] validation refuses invalid keys/values in slack.toml.
        good_text = config_path.read_text(encoding="utf-8")
        for bad_people in (
            '[people]\n"bad:name" = "U2"\n',
            '[people]\n"two words" = "U2"\n',
            '[people]\nsakshi = "NOT_A_USER"\n',
            '[people]\nsakshi = "U2"\nSakshi = "U3"\n',
        ):
            config_path.write_text(
                good_text.replace('[people]\n"ravi.k" = "U1"\n', bad_people),
                encoding="utf-8",
            )
            config_path.chmod(0o600)
            bad_cfg = run_slack("send", "--to", "forge-all", "Hello")
            assert bad_cfg.returncode == 1
            assert "[people]" in bad_cfg.stderr

        # Restore valid config and add Sakshi under [people].
        config_path.write_text(
            good_text.replace('[people]\n"ravi.k" = "U1"\n', '[people]\n"ravi.k" = "U1"\nsakshi = "U2"\n'),
            encoding="utf-8",
        )
        config_path.chmod(0o600)

        # 15. Friendly [people] name addressing: sakshi, @sakshi, "sakshi ui:", case-insensitive,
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
            assert "ravi.k (main)" in sig
            assert "U1" not in sig

        # 16. Unknown teammate name is refused loudly naming configured [people].
        unknown = run_slack("send", "--to", "alex", "Are you there?")
        assert unknown.returncode == 1
        assert "Unknown Slack person 'alex'" in unknown.stderr
        assert "ravi.k" in unknown.stderr and "sakshi" in unknown.stderr

        # 17. Guides stay within skill.md byte limit and document coordinator-managed CLI.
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


FAKE_LIFECYCLE_CLIENT = '''
import json as _json
import os as _os
from pathlib import Path as _Path
import threading as _threading
import time as _time
from types import SimpleNamespace as _SimpleNamespace
import slack_sdk as _slack_sdk
import slack_sdk.socket_mode as _socket_mode


class _StubWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self, **kwargs):
        return {"ok": True, "user_id": "UBOT1", "bot_id": "B1", "team_id": "T1"}

    def conversations_history(self, *, channel, limit=1, **kwargs):
        return {"ok": True, "messages": []}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}


class FakeLifecycleSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=False):
        assert auto_reconnect_enabled is True
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self._connected = False
        self._closed = False

    def is_connected(self):
        return self._connected

    def connect(self):
        fail_flag = _os.environ.get("FORGE_TEST_FAIL_CONNECT_FILE")
        if fail_flag and _Path(fail_flag).exists():
            raise RuntimeError(f"invalid_auth for {self.app_token}")
        hold_active = _os.environ.get("FORGE_TEST_CONNECT_HOLD_ACTIVE")
        hold_ready = _os.environ.get("FORGE_TEST_CONNECT_HOLD_READY")
        hold_release = _os.environ.get("FORGE_TEST_CONNECT_HOLD_RELEASE")
        if hold_active and hold_ready and hold_release and _Path(hold_active).exists():
            _Path(hold_ready).write_text(f"{_os.getpid()}\\n", encoding="utf-8")
            deadline = _time.monotonic() + 15.0
            while not _Path(hold_release).exists() and _time.monotonic() < deadline:
                _time.sleep(0.02)
        self._connected = True
        _threading.Thread(target=self._watch_events, daemon=True).start()

    def _watch_events(self):
        events_file = _Path(_os.environ["FORGE_TEST_EVENTS"])
        offset = 0
        while not self._closed:
            if events_file.exists():
                data = events_file.read_text(encoding="utf-8")
                if len(data) > offset:
                    chunk = data[offset:]
                    offset = len(data)
                    for line in chunk.splitlines():
                        if not line.strip():
                            continue
                        item = _json.loads(line)
                        kind = item.get("type")
                        if kind == "disconnect":
                            self._connected = False
                        elif kind == "reconnect":
                            self._connected = True
                        elif kind == "event":
                            req = _SimpleNamespace(
                                type="events_api",
                                envelope_id=item["envelope_id"],
                                payload=item["payload"],
                            )
                            self.socket_mode_request_listeners[0](self, req)
            _time.sleep(0.02)

    def send_socket_mode_response(self, response):
        acks = _os.environ.get("FORGE_TEST_ACKS")
        if acks:
            with _Path(acks).open("a", encoding="utf-8") as handle:
                handle.write(response.envelope_id + "\\n")

    def close(self):
        self._connected = False
        self._closed = True
        closed_file = _os.environ.get("FORGE_TEST_CLOSED")
        if closed_file:
            with _Path(closed_file).open("a", encoding="utf-8") as handle:
                handle.write(f"{_os.getpid()}\\n")
        fail_close = _os.environ.get("FORGE_TEST_FAIL_CLOSE_FILE")
        if fail_close and _Path(fail_close).exists():
            raise RuntimeError(f"socket close error for {self.app_token}")


_socket_mode.SocketModeClient = FakeLifecycleSocketModeClient
_slack_sdk.WebClient = _StubWebClient
'''


def _pid_is_test_listener(pid: int) -> bool:
    if Path("/proc").is_dir():
        proc_dir = Path(f"/proc/{pid}")
        try:
            if proc_dir.stat().st_uid != os.getuid():
                return False
            status_text = (proc_dir / "status").read_text(encoding="utf-8", errors="replace")
            for line in status_text.splitlines():
                if line.startswith("State:") and line.split(":", 1)[1].strip().startswith("Z"):
                    return False
            tokens = [
                part.decode("utf-8", errors="replace")
                for part in (proc_dir / "cmdline").read_bytes().split(b"\x00")
                if part
            ]
        except OSError:
            return False
        return "forge.slack" in tokens and tokens[-1:] == ["listen"]
    try:
        res = subprocess.run(
            ["ps", "-ww", "-o", "uid=,stat=,args=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    line = res.stdout.strip()
    if res.returncode != 0 or not line:
        return False
    parts = line.split(None, 2)
    if len(parts) < 3 or parts[1].startswith("Z"):
        return False
    try:
        if int(parts[0]) != os.getuid():
            return False
    except ValueError:
        return False
    return "forge.slack" in parts[2] and parts[2].rstrip().endswith("listen")


def _cleanup_inbox_listener(target_xdg: Path, user_id: str, base_env: dict[str, str], cwd: Path) -> None:
    clean_env = {**base_env, "XDG_CONFIG_HOME": str(target_xdg)}
    pid_path = target_xdg / "forge" / "slack" / f"listener-{user_id}.pid"
    subprocess.run(
        [sys.executable, "-P", "-m", "forge.slack", "stop"],
        cwd=cwd, env=clean_env, capture_output=True, text=True, timeout=15,
    )
    candidate_pids: list[int] = []
    st_res = subprocess.run(
        [sys.executable, "-P", "-m", "forge.slack", "status", "--json"],
        cwd=cwd, env=clean_env, capture_output=True, text=True, timeout=15,
    )
    if st_res.returncode == 0 and st_res.stdout.strip():
        try:
            st = json.loads(st_res.stdout)
            if isinstance(st.get("pid"), int):
                candidate_pids.append(st["pid"])
        except ValueError:
            pass
    if not candidate_pids and pid_path.exists():
        try:
            raw = int(pid_path.read_text(encoding="utf-8").strip())
            if raw > 0:
                candidate_pids.append(raw)
        except (OSError, ValueError):
            pass
    for pid in candidate_pids:
        if not _pid_is_test_listener(pid):
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
        try:
            _wait_until(
                lambda p=pid: not _pid_is_test_listener(p),
                timeout=5.0,
                message=f"listener pid {pid} did not exit on SIGTERM during cleanup",
            )
        except AssertionError:
            if _pid_is_test_listener(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_2_status_and_background_listener_lifecycle():
    with tempfile.TemporaryDirectory(prefix="sux2-life-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        xdg_other = root / "config-other"
        stub = root / "stub"
        stub.mkdir()
        (stub / "sitecustomize.py").write_text(FAKE_LIFECYCLE_CLIENT, encoding="utf-8")

        events_file = root / "events.jsonl"
        acks_file = root / "acks.log"
        closed_file = root / "closed.log"
        fail_flag = root / "fail_connect"
        fail_close_flag = root / "fail_close"
        hold_active = root / "hold_active"
        hold_ready = root / "hold_ready"
        hold_release = root / "hold_release"
        hijack_marker = root / "hijack.txt"

        repo_a = _init_git_repo(root / "repo-a")
        # Place a conflicting `forge` package inside the checkout to prove `-P` prevents
        # background startup from importing untrusted checkout code.
        decoy_pkg = repo_a / "forge"
        decoy_pkg.mkdir()
        (decoy_pkg / "__init__.py").write_text("", encoding="utf-8")
        (decoy_pkg / "slack.py").write_text(
            f"from pathlib import Path\n"
            f"Path({json.dumps(str(hijack_marker))}).write_text('hijacked', encoding='utf-8')\n"
            f"raise SystemExit(99)\n",
            encoding="utf-8",
        )

        app_secret = "xapp-life-secret-token"
        bot_secret = "xoxb-life-secret-token"

        def write_cfg(target_xdg: Path, *, user_id: str = "U1", channel: str = "C1") -> Path:
            fdir = target_xdg / "forge"
            fdir.mkdir(mode=0o700, parents=True, exist_ok=True)
            cfg = fdir / "slack.toml"
            cfg.write_text(
                f'app_token = "{app_secret}"\n'
                f'bot_token = "{bot_secret}"\n'
                'team_id = "T1"\n'
                f'user_id = "{user_id}"\n\n'
                "[bots]\n"
                f'B1 = "{user_id}"\n\n'
                f"[projects.{json.dumps(str(repo_a))}]\n"
                f'channel = "{channel}"\n'
                'sessions = ["main", "ui", "api"]\n',
                encoding="utf-8",
            )
            cfg.chmod(0o600)
            return fdir

        forge_dir = write_cfg(xdg, user_id="U1", channel="C1")
        other_forge_dir = write_cfg(xdg_other, user_id="U1", channel="C2")

        env = {
            **{
                k: v for k, v in os.environ.items()
                if k not in ("CODEX_THREAD_ID", "CLAUDECODE")
            },
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg),
            "PYTHONPATH": os.pathsep.join([str(stub), str(SOURCE)]),
            "FORGE_TEST_EVENTS": str(events_file),
            "FORGE_TEST_ACKS": str(acks_file),
            "FORGE_TEST_CLOSED": str(closed_file),
            "FORGE_TEST_FAIL_CONNECT_FILE": str(fail_flag),
            "FORGE_TEST_FAIL_CLOSE_FILE": str(fail_close_flag),
            "FORGE_TEST_CONNECT_HOLD_ACTIVE": str(hold_active),
            "FORGE_TEST_CONNECT_HOLD_READY": str(hold_ready),
            "FORGE_TEST_CONNECT_HOLD_RELEASE": str(hold_release),
        }

        def run_slack(
            *args: str,
            cwd: Path = repo_a,
            extra_env: dict[str, str] | None = None,
        ) -> subprocess.CompletedProcess[str]:
            run_env = {**env, **(extra_env or {})}
            return subprocess.run(
                [sys.executable, "-P", "-m", "forge.slack", *args],
                cwd=cwd,
                env=run_env,
                capture_output=True,
                text=True,
                timeout=20,
            )

        def status_json(extra_env: dict[str, str] | None = None) -> dict:
            res = run_slack("status", "--json", cwd=root, extra_env=extra_env)
            assert res.returncode == 0, res.stderr
            assert app_secret not in res.stdout and bot_secret not in res.stdout
            return json.loads(res.stdout)

        def closed_pids() -> list[int]:
            if not closed_file.exists():
                return []
            return [int(line.strip()) for line in closed_file.read_text(encoding="utf-8").splitlines() if line.strip()]

        def push_event(item: dict) -> None:
            with events_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(item) + "\n")

        def make_msg(event_id: str, ts: str, text: str) -> dict:
            return {
                "type": "event",
                "envelope_id": f"env-{event_id}",
                "payload": {
                    "team_id": "T1",
                    "event_id": event_id,
                    "event": {
                        "type": "message",
                        "channel": "C1",
                        "user": "U1",
                        "text": text,
                        "ts": ts,
                    },
                },
            }

        pid_path = forge_dir / "slack" / "listener-U1.pid"
        log_path = forge_dir / "slack" / "listener.log"
        child_procs: list[subprocess.Popen] = []

        try:
            # 1. Stopped status reports running: false cleanly with exit 0.
            stopped_initial = status_json()
            assert stopped_initial["running"] is False
            assert stopped_initial["connected"] is False
            assert stopped_initial["pid"] is None
            assert stopped_initial["projects"] == [{
                "path": str(repo_a),
                "channel": "C1",
                "main": True,
                "sessions": ["main", "ui", "api"],
            }]
            stopped_human = run_slack("status", cwd=root)
            assert stopped_human.returncode == 0
            assert "stopped" in stopped_human.stdout

            # 2. Failed Slack connect reports non-zero startup failure (never false success)
            #    and never leaks tokens in stderr or listener.log.
            fail_flag.write_text("fail", encoding="utf-8")
            failed_start = run_slack("listen", "--background")
            assert failed_start.returncode == 1
            assert "failed to start" in failed_start.stderr
            assert str(log_path) in failed_start.stderr
            assert app_secret not in failed_start.stdout + failed_start.stderr
            assert bot_secret not in failed_start.stdout + failed_start.stderr
            assert log_path.is_file()
            assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
            log_text = log_path.read_text(encoding="utf-8")
            assert app_secret not in log_text and bot_secret not in log_text
            assert not pid_path.exists()
            assert not hijack_marker.exists()
            assert status_json()["running"] is False
            fail_flag.unlink()

            # 3. Background startup waits until Slack actually connects (even while the local
            #    inbox socket is already answering status with connected=false), runs safely
            #    from a checkout with a conflicting `forge` package, and writes 0600 PID/log.
            hold_active.write_text("hold", encoding="utf-8")
            bg_proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "listen", "--background"],
                cwd=repo_a, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(bg_proc)
            _wait_until(
                lambda: hold_ready.exists() and status_json()["running"] is True,
                message="detached listener did not open inbox while holding connect()",
            )
            pending_st = status_json()
            assert pending_st["running"] is True
            assert pending_st["connected"] is False
            assert bg_proc.poll() is None, "listen --background must wait until Slack connects"

            hold_release.write_text("go", encoding="utf-8")
            bg_out, bg_err = bg_proc.communicate(timeout=15)
            assert bg_proc.returncode == 0, bg_err
            assert not hijack_marker.exists(), "background listener imported conflicting checkout package"
            hold_active.unlink(missing_ok=True)
            hold_ready.unlink(missing_ok=True)
            hold_release.unlink(missing_ok=True)

            assert pid_path.is_file()
            assert stat.S_IMODE(pid_path.stat().st_mode) == 0o600
            pid1 = int(pid_path.read_text(encoding="utf-8").strip())
            assert f"pid {pid1}" in bg_out

            st = status_json()
            assert st["running"] is True
            assert st["connected"] is True
            assert st["pid"] == pid1

            # 4. Duplicate background start is refused loudly.
            dup = run_slack("listen", "--background")
            assert dup.returncode == 1
            assert "already running" in dup.stderr

            # 5. Slack disconnect and reconnect toggle connected: false -> true.
            push_event({"type": "disconnect"})
            _wait_until(
                lambda: status_json()["connected"] is False,
                message="status did not report connected=false after disconnect",
            )
            push_event({"type": "reconnect"})
            _wait_until(
                lambda: status_json()["connected"] is True,
                message="status did not report connected=true after reconnect",
            )

            # 6. Arm wait (main), channel (ui), and Codex bind (api), then queue 2 unread
            #    messages on main while re-arming and verify status reports all modes and queued counts.
            wait_proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(wait_proc)

            chan_proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "channel", "ui"],
                cwd=repo_a, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(chan_proc)
            assert chan_proc.stdin is not None and chan_proc.stdout is not None
            chan_proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}) + "\n")
            chan_proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
            chan_proc.stdin.flush()
            init_reply = json.loads(chan_proc.stdout.readline())
            assert init_reply["id"] == 1

            bind_res = run_slack("bind", "api", "--thread", UUID_API)
            assert bind_res.returncode == 0, bind_res.stderr

            def sessions_map() -> dict[str, dict]:
                return {item["session"]: item for item in status_json()["sessions"]}

            _wait_until(
                lambda: (
                    sessions_map()["main"]["mode"] == "wait"
                    and sessions_map()["ui"]["mode"] == "channel"
                    and sessions_map()["api"]["mode"] == "codex"
                ),
                message="status did not report wait, channel, and codex sessions",
            )

            push_event(make_msg("ev-1", "1700000001.000100", "<@U1> First wake"))
            wait_out, wait_err = wait_proc.communicate(timeout=10)
            assert wait_proc.returncode == 0, wait_err
            assert json.loads(wait_out)["event_id"] == "ev-1"

            push_event(make_msg("ev-2", "1700000002.000100", "<@U1> Queued one"))
            push_event(make_msg("ev-3", "1700000003.000100", "<@U1> Queued two"))
            _wait_until(
                lambda: sessions_map()["main"]["queued"] == 2,
                message="status did not report 2 queued unread messages for main",
            )

            smap = sessions_map()
            assert smap["main"]["mode"] == "rearming"
            assert smap["main"]["queued"] == 2
            assert smap["ui"]["mode"] == "channel"
            assert smap["ui"]["armed"] is True
            assert smap["api"]["mode"] == "codex"
            assert smap["api"]["thread"] == UUID_API

            human_running = run_slack("status", cwd=root)
            assert human_running.returncode == 0
            assert f"running (pid {pid1})" in human_running.stdout
            assert "connected" in human_running.stdout
            assert "2 queued" in human_running.stdout
            assert "armed (channel)" in human_running.stdout
            assert "bound (codex)" in human_running.stdout

            chan_proc.stdin.close()
            chan_proc.wait(timeout=5)

            # 7. Start a second listener under a separate config (xdg_other) and verify:
            #    (a) tampering our PID file to point at the other listener while ours is running
            #        refuses loudly and signals neither;
            #    (b) stopping our listener closes pid1 specifically (verified by PID in closed.log);
            #    (c) stale PID files naming `forge-slack wait listen` OR the other config's live
            #        listener are cleaned safely without signaling them.
            other_env = {"XDG_CONFIG_HOME": str(xdg_other)}
            other_start = run_slack("listen", "--background", extra_env=other_env)
            assert other_start.returncode == 0, other_start.stderr
            other_pid = status_json(extra_env=other_env)["pid"]
            assert isinstance(other_pid, int) and other_pid != pid1

            pid_path.write_text(f"{other_pid}\n", encoding="utf-8")
            pid_path.chmod(0o600)
            wrong_owner = run_slack("stop")
            assert wrong_owner.returncode == 1
            assert f"owned by PID {pid1}" in wrong_owner.stderr
            assert status_json()["pid"] == pid1
            assert status_json(extra_env=other_env)["pid"] == other_pid

            pid_path.write_text(f"{pid1}\n", encoding="utf-8")
            pid_path.chmod(0o600)
            assert pid1 not in closed_pids()
            stopped = run_slack("stop")
            assert stopped.returncode == 0, stopped.stderr
            assert f"Stopped Slack listener (pid {pid1})" in stopped.stdout
            assert not pid_path.exists()
            assert not any(p.suffix == ".sock" for p in (forge_dir / "slack").iterdir())
            assert pid1 in closed_pids(), "SIGTERM shutdown did not close pid1 SocketModeClient"
            assert status_json()["running"] is False
            assert status_json(extra_env=other_env)["running"] is True

            already = run_slack("stop")
            assert already.returncode == 0
            assert "already stopped" in already.stdout

            # Stale PID naming another config's live listener must not signal it.
            pid_path.write_text(f"{other_pid}\n", encoding="utf-8")
            pid_path.chmod(0o600)
            stale_other = run_slack("stop")
            assert stale_other.returncode == 0
            assert "stale PID file" in stale_other.stdout
            assert not pid_path.exists()
            assert status_json(extra_env=other_env)["pid"] == other_pid

            # Stale PID naming a process with `forge-slack` and `listen` args (`wait listen`)
            # must also never be signaled.
            decoy = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)", "forge-slack", "wait", "listen"],
            )
            child_procs.append(decoy)
            pid_path.write_text(f"{decoy.pid}\n", encoding="utf-8")
            pid_path.chmod(0o600)
            stale_decoy = run_slack("stop")
            assert stale_decoy.returncode == 0
            assert "stale PID file" in stale_decoy.stdout
            assert not pid_path.exists()
            assert decoy.poll() is None, "forge-slack stop must never kill an unrelated process"
            decoy.terminate()
            decoy.wait(timeout=5)

            # Stop the separate-config listener cleanly.
            other_stop = run_slack("stop", extra_env=other_env)
            assert other_stop.returncode == 0, other_stop.stderr
            assert other_pid in closed_pids()
            assert status_json(extra_env=other_env)["running"] is False

            # 8. Older/unresponsive listener holding the inbox lock without status protocol:
            #    status reports running (not stopped) with guidance, stop refuses with guidance,
            #    and background start refuses.
            legacy_ready = root / "legacy_ready"
            legacy_script = (
                "import json, os, signal, socket, sys\n"
                "from pathlib import Path\n"
                "from forge import slack_inbox\n"
                "inbox_path = slack_inbox.inbox(Path(sys.argv[1]), 'U1')\n"
                "stop = False\n"
                "def _sig(_s, _f):\n"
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
                "            conn.sendall(json.dumps({'ok': False, 'error': 'Unknown Slack inbox action.'}).encode() + b'\\n')\n"
            )
            legacy_proc = subprocess.Popen(
                [sys.executable, "-P", "-c", legacy_script, str(forge_dir), str(legacy_ready)],
                cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(legacy_proc)
            _wait_until(legacy_ready.exists, message="legacy listener stub did not bind inbox")

            legacy_st = status_json()
            assert legacy_st["running"] is True
            assert legacy_st.get("status_unavailable") is True
            legacy_human = run_slack("status", cwd=root)
            assert legacy_human.returncode == 0
            assert "running (status unavailable" in legacy_human.stdout
            assert "Ctrl-C" in legacy_human.stdout

            legacy_stop = run_slack("stop")
            assert legacy_stop.returncode == 1
            assert "without a PID file" in legacy_stop.stderr
            assert "Ctrl-C" in legacy_stop.stderr

            legacy_bg = run_slack("listen", "--background")
            assert legacy_bg.returncode == 1
            assert "already running" in legacy_bg.stderr

            legacy_proc.terminate()
            legacy_proc.wait(timeout=5)
            assert status_json()["running"] is False

            # 9. Clean restart after stop succeeds with a fresh PID, and a close failure during
            #    SIGTERM is reported cleanly (never swallowed) while still removing socket and PID.
            restarted = run_slack("listen", "--background")
            assert restarted.returncode == 0, restarted.stderr
            pid2 = int(pid_path.read_text(encoding="utf-8").strip())
            assert pid2 != pid1
            st2 = status_json()
            assert st2["running"] is True and st2["connected"] is True and st2["pid"] == pid2
            assert pid2 not in closed_pids()

            fail_close_flag.write_text("boom", encoding="utf-8")
            close_fail_stop = run_slack("stop")
            assert close_fail_stop.returncode == 1
            assert "closing Slack Socket Mode failed" in close_fail_stop.stderr
            assert "RuntimeError" in close_fail_stop.stderr
            assert app_secret not in close_fail_stop.stdout + close_fail_stop.stderr
            assert bot_secret not in close_fail_stop.stdout + close_fail_stop.stderr
            assert pid2 in closed_pids()
            assert status_json()["running"] is False
            assert not pid_path.exists()
            assert not any(p.suffix == ".sock" for p in (forge_dir / "slack").iterdir())
            assert app_secret not in log_path.read_text(encoding="utf-8")
            fail_close_flag.unlink()

            # Final clean restart + clean stop (exit 0) after the close failure.
            restarted_clean = run_slack("listen", "--background")
            assert restarted_clean.returncode == 0, restarted_clean.stderr
            pid3 = int(pid_path.read_text(encoding="utf-8").strip())
            assert pid3 not in (pid1, pid2)
            assert pid3 not in closed_pids()
            final_stop = run_slack("stop")
            assert final_stop.returncode == 0, final_stop.stderr
            assert pid3 in closed_pids()
            assert status_json()["running"] is False
            assert not pid_path.exists()
        finally:
            hold_release.write_text("cleanup", encoding="utf-8")
            for proc in child_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            _cleanup_inbox_listener(xdg, "U1", env, root)
            _cleanup_inbox_listener(xdg_other, "U1", env, root)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_3_shared_channel_multi_project_routing():
    import queue as _queue
    import threading as _threading

    with tempfile.TemporaryDirectory(prefix="sux2-shared-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        stub = root / "stub"
        stub.mkdir()
        (stub / "sitecustomize.py").write_text(FAKE_LIFECYCLE_CLIENT, encoding="utf-8")

        events_file = root / "events.jsonl"
        acks_file = root / "acks.log"
        closed_file = root / "closed.log"
        codex_log = root / "codex.jsonl"

        fake_bin = root / "bin"
        fake_bin.mkdir()
        fake_codex = fake_bin / "codex"
        fake_codex.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "with Path(os.environ['FORGE_TEST_CODEX_LOG']).open('a', encoding='utf-8') as h:\n"
            "    h.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "print('resumed')\n",
            encoding="utf-8",
        )
        fake_codex.chmod(0o755)

        repo_ukti = _init_git_repo(root / "ukti")
        repo_ml = _init_git_repo(root / "mainline")

        app_secret = "xapp-shared-secret"
        bot_secret = "xoxb-shared-secret"

        env = {
            **{
                k: v for k, v in os.environ.items()
                if k not in ("FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN", "CODEX_THREAD_ID")
            },
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg),
            "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "PYTHONPATH": os.pathsep.join([str(stub), str(SOURCE)]),
            "FORGE_TEST_EVENTS": str(events_file),
            "FORGE_TEST_ACKS": str(acks_file),
            "FORGE_TEST_CLOSED": str(closed_file),
            "FORGE_TEST_CODEX_LOG": str(codex_log),
        }

        def run_slack(*args: str, cwd: Path = repo_ukti, extra_env: dict[str, str] | None = None):
            return subprocess.run(
                [sys.executable, "-P", "-m", "forge.slack", *args],
                cwd=cwd,
                env={**env, **(extra_env or {})},
                capture_output=True,
                text=True,
                timeout=15,
            )

        def write_cfg(toml_text: str) -> Path:
            cfg_dir = xdg / "forge"
            cfg_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            cfg_path = cfg_dir / "slack.toml"
            cfg_path.write_text(toml_text, encoding="utf-8")
            cfg_path.chmod(0o600)
            return cfg_path

        def base_toml(projects_block: str) -> str:
            return (
                f'app_token = "{app_secret}"\n'
                f'bot_token = "{bot_secret}"\n'
                'team_id = "T1"\n'
                'user_id = "U1"\n'
                'bot_user_id = "UBOT1"\n\n'
                "[bots]\n"
                'B1 = "U1"\n\n'
                f"{projects_block}"
            )

        def proj_block(path: Path, *, channel: str = "C1", sessions: list[str],
                       alias: str | None = None, main: bool | None = None) -> str:
            lines = [
                f"[projects.{json.dumps(str(path))}]",
                f'channel = "{channel}"',
                f"sessions = {json.dumps(sessions)}",
            ]
            if alias is not None:
                lines.append(f'alias = "{alias}"')
            if main is not None:
                lines.append(f"main = {'true' if main else 'false'}")
            return "\n".join(lines) + "\n\n"

        # 1. Config collision refusals and allowed exceptions on shared channel C1.
        refusal_cases = [
            (
                "missing alias",
                proj_block(repo_ukti, sessions=["ukti-main"], alias="ukti", main=True)
                + proj_block(repo_ml, sessions=["ml-main"], main=False),
                "distinct alias",
            ),
            (
                "duplicate alias",
                proj_block(repo_ukti, sessions=["ukti-main"], alias="ukti", main=True)
                + proj_block(repo_ml, sessions=["ml-main"], alias="ukti", main=False),
                "Duplicate alias",
            ),
            (
                "duplicate session",
                proj_block(repo_ukti, sessions=["main"], alias="ukti", main=True)
                + proj_block(repo_ml, sessions=["main"], alias="mainline", main=False),
                "Duplicate session",
            ),
            (
                "alias colliding with other project's session (alias first)",
                proj_block(repo_ukti, sessions=["ukti-main"], alias="ui", main=True)
                + proj_block(repo_ml, sessions=["ui"], alias="mainline", main=False),
                "collides across aliases and sessions",
            ),
            (
                "alias colliding with other project's session (session first)",
                proj_block(repo_ml, sessions=["ui"], alias="mainline", main=False)
                + proj_block(repo_ukti, sessions=["ukti-main"], alias="ui", main=True),
                "collides across aliases and sessions",
            ),
            (
                "alias colliding with own non-first session",
                proj_block(repo_ukti, sessions=["ukti-main", "ukti"], alias="ukti", main=True)
                + proj_block(repo_ml, sessions=["ml-main"], alias="mainline", main=False),
                "collides across aliases and sessions",
            ),
            (
                "two main = true projects on shared channel",
                proj_block(repo_ukti, sessions=["ukti-main"], alias="ukti", main=True)
                + proj_block(repo_ml, sessions=["ml-main"], alias="mainline", main=True),
                "main = false",
            ),
        ]
        for label, block, expected_err in refusal_cases:
            write_cfg(base_toml(block))
            res = run_slack("status", "--json")
            assert res.returncode == 1, f"expected refusal for {label}, got 0"
            assert expected_err in res.stderr, f"{label}: {res.stderr}"

        # Allowed exception: project's own alias matching its own FIRST session name.
        write_cfg(base_toml(
            proj_block(repo_ukti, sessions=["ukti", "ukti-ui"], alias="ukti", main=True)
            + proj_block(repo_ml, sessions=["mainline", "ml-ops"], alias="mainline", main=False),
        ))
        assert run_slack("status", "--json").returncode == 0

        # Single-project channel without alias keeps working unchanged, AND an existing
        # single-project channel whose alias matches a non-first session still validates.
        write_cfg(base_toml(proj_block(repo_ukti, sessions=["main", "ui"])))
        assert run_slack("status", "--json").returncode == 0
        write_cfg(base_toml(proj_block(repo_ukti, sessions=["main", "ui"], alias="ui")))
        assert run_slack("status", "--json").returncode == 0

        # 2. Interactive setup moving an existing primary repo (repo_ml on C2) onto repo_ukti's
        #    channel C1 must advertise [Y/n] and honor Enter as main = false (plus non-colliding defaults).
        import pty
        import select as _select
        import socket as _socket
        import time as _time

        write_cfg(base_toml(
            proj_block(repo_ukti, channel="C1", sessions=["main"], alias="ukti", main=True)
            + proj_block(repo_ml, channel="C2", sessions=["main"], main=True),
        ))
        master_fd, slave_fd = pty.openpty()
        pty_output = bytearray()
        interactive_proc = subprocess.Popen(
            [sys.executable, "-P", "-m", "forge.slack", "setup"],
            cwd=repo_ml, env=env,
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            start_new_session=True,
        )
        os.close(slave_fd)
        try:
            def _wait_prompt(needle: bytes, timeout: float = 10.0) -> None:
                deadline = _time.monotonic() + timeout
                while needle not in pty_output:
                    remaining = deadline - _time.monotonic()
                    assert remaining > 0, (
                        f"Timed out waiting for prompt {needle!r}; saw: "
                        f"{pty_output.decode('utf-8', errors='replace')!r}"
                    )
                    ready, _, _ = _select.select([master_fd], [], [], min(0.1, remaining))
                    if ready:
                        try:
                            chunk = os.read(master_fd, 4096)
                        except OSError:
                            break
                        if not chunk:
                            break
                        pty_output.extend(chunk)

            for expected_prompt, reply in (
                (b"Slack app-level token", f"{app_secret}\n".encode()),
                (b"Slack bot OAuth token", f"{bot_secret}\n".encode()),
                (b"Your Slack user ID", b"\n"),
                (b"Slack channel ID", b"C1\n"),
                (b"Session names", b"\n"),
                (b"Your friendly name", b"\n"),
                (b"Project alias", b"\n"),
                (b"Machine label", b"\n"),
                (b"Secondary machine/project (main = false)? [Y/n]: ", b"\n"),
            ):
                _wait_prompt(expected_prompt)
                os.write(master_fd, reply)
            interactive_proc.wait(timeout=15)
            while True:
                ready, _, _ = _select.select([master_fd], [], [], 0.1)
                if not ready:
                    break
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                pty_output.extend(chunk)
        finally:
            os.close(master_fd)
            if interactive_proc.poll() is None:
                interactive_proc.kill()
                interactive_proc.wait(timeout=5)
        pty_text = pty_output.decode("utf-8", errors="replace")
        assert interactive_proc.returncode == 0, pty_text
        moved_cfg = tomllib.loads((xdg / "forge" / "slack.toml").read_text(encoding="utf-8"))
        assert moved_cfg["projects"][str(repo_ml)] == {
            "channel": "C1", "sessions": ["mainline-main"], "alias": "mainline", "main": False,
        }

        # 2b. Second-repo `forge-slack setup` merge on existing channel C1:
        #    refusals leave existing slack.toml untouched; valid merge writes both repos.
        cfg_path = xdg / "forge" / "slack.toml"
        cfg_path.unlink()
        setup_env = {"FORGE_SLACK_APP_TOKEN": app_secret, "FORGE_SLACK_BOT_TOKEN": bot_secret}
        first_setup = run_slack(
            "setup", "--non-interactive",
            "--user-id", "U1", "--channel", "C1",
            "--alias", "ukti", "--session", "ukti-main", "--session", "ukti-ui",
            cwd=repo_ukti, extra_env=setup_env,
        )
        assert first_setup.returncode == 0, first_setup.stderr
        saved_after_first = cfg_path.read_bytes()

        for bad_flags, expected_msg in (
            (["--session", "ml-main", "--secondary"], "distinct alias"),
            (["--alias", "mainline", "--session", "ukti-main", "--secondary"], "Duplicate session"),
            (["--alias", "ukti-ui", "--session", "ml-main", "--secondary"], "collides across aliases"),
            (["--alias", "mainline", "--session", "ml-main"], "main = false"),
        ):
            bad_merge = run_slack(
                "setup", "--non-interactive",
                "--user-id", "U1", "--channel", "C1", *bad_flags,
                cwd=repo_ml, extra_env=setup_env,
            )
            assert bad_merge.returncode == 1, bad_flags
            assert expected_msg in bad_merge.stderr, (bad_flags, bad_merge.stderr)
            assert cfg_path.read_bytes() == saved_after_first

        second_setup = run_slack(
            "setup", "--non-interactive",
            "--user-id", "U1", "--channel", "C1",
            "--alias", "mainline", "--session", "ml-main", "--session", "ml-ops", "--secondary",
            cwd=repo_ml, extra_env=setup_env,
        )
        assert second_setup.returncode == 0, second_setup.stderr
        merged_cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        assert merged_cfg["projects"][str(repo_ukti)] == {
            "channel": "C1", "sessions": ["ukti-main", "ukti-ui"], "alias": "ukti",
        }
        assert merged_cfg["projects"][str(repo_ml)] == {
            "channel": "C1", "sessions": ["ml-main", "ml-ops"], "alias": "mainline", "main": False,
        }

        # 3. Live routing across two projects in one shared channel + restart ownership checks.
        child_procs: list[subprocess.Popen] = []

        def status_json() -> dict:
            res = run_slack("status", "--json")
            assert res.returncode == 0, res.stderr
            return json.loads(res.stdout)

        def sessions_map() -> dict[str, dict]:
            return {item["session"]: item for item in status_json()["sessions"]}

        def push_event(payload: dict, env_id: str) -> None:
            with events_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"type": "event", "envelope_id": env_id, "payload": payload}) + "\n")

        def make_human_msg(ev_id: str, ts: str, text: str) -> dict:
            return {
                "team_id": "T1", "event_id": ev_id,
                "event": {"type": "message", "channel": "C1", "user": "U1", "text": text, "ts": ts},
            }

        def make_bot_msg(ev_id: str, ts: str, text: str) -> dict:
            return {
                "team_id": "T1", "event_id": ev_id,
                "event": {
                    "type": "message", "subtype": "bot_message", "bot_id": "B1",
                    "channel": "C1", "text": text, "ts": ts,
                },
            }

        def read_codex_calls() -> list[list[str]]:
            if not codex_log.exists():
                return []
            return [json.loads(line) for line in codex_log.read_text(encoding="utf-8").splitlines() if line]

        def start_wait(cwd: Path, session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", session],
                cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(proc)
            _wait_until(
                lambda: sessions_map().get(session, {}).get("mode") == "wait",
                message=f"wait {session} did not arm",
            )
            return proc

        def start_channel(cwd: Path, session: str):
            proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "channel", session],
                cwd=cwd, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(proc)
            out_q: _queue.Queue[dict] = _queue.Queue()
            err_lines: list[str] = []

            def _read_out():
                assert proc.stdout is not None
                for line in proc.stdout:
                    if line.strip():
                        out_q.put(json.loads(line))

            def _read_err():
                assert proc.stderr is not None
                for line in proc.stderr:
                    err_lines.append(line)

            _threading.Thread(target=_read_out, daemon=True).start()
            _threading.Thread(target=_read_err, daemon=True).start()
            assert proc.stdin is not None
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n")
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
            proc.stdin.flush()
            init_resp = out_q.get(timeout=5)
            assert init_resp["id"] == 1
            _wait_until(
                lambda: sessions_map().get(session, {}).get("mode") == "channel",
                message=f"channel {session} did not arm",
            )
            return proc, out_q, err_lines

        try:
            started = run_slack("listen", "--background")
            assert started.returncode == 0, started.stderr

            # Bind Codex to ml-ops (repo_ml) and open Claude channel on ukti-ui (repo_ukti).
            bound = run_slack("bind", "ml-ops", "--thread", UUID_API, cwd=repo_ml)
            assert bound.returncode == 0, bound.stderr
            chan_proc, chan_q, chan_err = start_channel(repo_ukti, "ukti-ui")

            # (a) @user ukti: wakes ukti-main ONLY.
            w_ukti = start_wait(repo_ukti, "ukti-main")
            w_ml = start_wait(repo_ml, "ml-main")
            push_event(make_human_msg("ev-ukti", "1700000201.000100", "<@U1> ukti: check build"), "env-1")
            out_ukti, err_ukti = w_ukti.communicate(timeout=5)
            assert w_ukti.returncode == 0, err_ukti
            assert json.loads(out_ukti)["event_id"] == "ev-ukti"
            assert w_ml.poll() is None

            # (b) @user mainline: wakes ml-main ONLY.
            push_event(make_human_msg("ev-ml", "1700000202.000100", "<@U1> mainline: deploy check"), "env-2")
            out_ml, err_ml = w_ml.communicate(timeout=5)
            assert w_ml.returncode == 0, err_ml
            assert json.loads(out_ml)["event_id"] == "ev-ml"

            # (c) @user ukti-ui: wakes ukti-ui channel.
            push_event(make_human_msg("ev-ui", "1700000203.000100", "<@U1> ukti-ui: check button"), "env-3")
            ui_notif = chan_q.get(timeout=5)
            assert ui_notif["params"]["meta"]["event_id"] == "ev-ui"

            # (d) Bare <@U1> wakes ONLY the single main = true project's first session (ukti-main).
            w_ukti = start_wait(repo_ukti, "ukti-main")
            w_ml = start_wait(repo_ml, "ml-main")
            push_event(make_human_msg("ev-bare", "1700000204.000100", "<@U1> status check"), "env-4")
            out_bare, _ = w_ukti.communicate(timeout=5)
            assert json.loads(out_bare)["event_id"] == "ev-bare"
            assert w_ml.poll() is None

            # (e) forge-all from bot session ukti-main wakes ml-main, ukti-ui, and ml-ops (skips ukti-main).
            w_ukti = start_wait(repo_ukti, "ukti-main")
            before_codex = len(read_codex_calls())
            push_event(
                make_bot_msg(
                    "ev-all", "1700000205.000100",
                    "forge-all\nFrom U1 ukti-main\n[fyi] Shared release ready.",
                ),
                "env-5",
            )
            out_ml_all, _ = w_ml.communicate(timeout=5)
            assert json.loads(out_ml_all)["event_id"] == "ev-all"
            ui_all = chan_q.get(timeout=5)
            assert ui_all["params"]["meta"]["event_id"] == "ev-all"
            _wait_until(
                lambda: len(read_codex_calls()) == before_codex + 1,
                message="forge-all did not deliver to ml-ops Codex binding",
            )
            assert w_ukti.poll() is None
            w_ukti.terminate()
            w_ukti.wait(timeout=5)

            # 4. Restart listener after swapping session ownership between repo_ukti and repo_ml:
            #    - persisted Codex binding for ml-ops (saved checkout repo_ml) is dropped on restart
            #    - reconnecting Claude channel for ukti-ui (started from repo_ukti) is rejected
            assert run_slack("stop").returncode == 0
            write_cfg(base_toml(
                proj_block(repo_ukti, sessions=["ukti-main", "ml-ops"], alias="ukti", main=False)
                + proj_block(repo_ml, sessions=["ml-main", "ukti-ui"], alias="mainline", main=False),
            ))
            restarted = run_slack("listen", "--background")
            assert restarted.returncode == 0, restarted.stderr

            # (a) Persisted Codex binding for ml-ops was dropped with a warning; status is unarmed.
            smap = sessions_map()
            assert smap["ml-ops"]["mode"] == "unarmed"
            log_text = (xdg / "forge" / "slack" / "listener.log").read_text(encoding="utf-8")
            assert "Dropped persisted Codex binding for session ml-ops" in log_text
            codex_before_moved = len(read_codex_calls())
            push_event(make_human_msg("ev-moved-codex", "1700000206.000100", "<@U1> ml-ops: ping"), "env-6")
            _wait_until(
                lambda: "env-6" in acks_file.read_text(encoding="utf-8"),
                message="ev-moved-codex was not acked",
            )
            assert len(read_codex_calls()) == codex_before_moved

            # (b) Reconnecting Claude channel for ukti-ui (from repo_ukti) was rejected.
            _wait_until(
                lambda: any("no longer owns Slack session ukti-ui" in line for line in chan_err),
                message="reconnecting stale Claude channel was not rejected on checkout mismatch",
            )
            assert sessions_map()["ukti-ui"]["mode"] == "unarmed"
            push_event(make_human_msg("ev-moved-ui", "1700000207.000100", "<@U1> ukti-ui: ping"), "env-7")
            _wait_until(
                lambda: "env-7" in acks_file.read_text(encoding="utf-8"),
                message="ev-moved-ui was not acked",
            )
            assert chan_q.empty()

            # (b2) Repeated pre-upgrade missing-checkout channel retries are all refused AND
            #      duplicate listener warnings are suppressed to a single log entry.
            inbox_sock = next(p for p in (xdg / "forge" / "slack").iterdir() if p.suffix == ".sock")
            for _ in range(5):
                with _socket.socket(_socket.AF_UNIX) as sock:
                    sock.settimeout(3.0)
                    sock.connect(str(inbox_sock))
                    sock.sendall(
                        json.dumps({
                            "action": "channel", "channel": "C1", "session": "ukti-ui", "replace": False,
                        }).encode() + b"\n"
                    )
                    with sock.makefile("rb") as sock_stream:
                        raw_reply = sock_stream.readline()
                reply = json.loads(raw_reply)
                assert reply["ok"] is False
                assert reply["code"] == "checkout_mismatch"
                assert "omitted its checkout path" in reply["error"]
            log_after_retries = (xdg / "forge" / "slack" / "listener.log").read_text(encoding="utf-8")
            assert log_after_retries.count("without a checkout path") == 1

            # (c) With both projects main = false, bare <@U1> wakes nobody, while <@U1> mainline: wakes ml-main.
            w_ukti_2 = start_wait(repo_ukti, "ukti-main")
            w_ml_2 = start_wait(repo_ml, "ml-main")
            push_event(make_human_msg("ev-bare-none", "1700000208.000100", "<@U1> nobody home"), "env-8")
            _wait_until(
                lambda: "env-8" in acks_file.read_text(encoding="utf-8"),
                message="ev-bare-none was not acked",
            )
            push_event(make_human_msg("ev-ml-2", "1700000209.000100", "<@U1> mainline: wake up"), "env-9")
            out_ml_2, _ = w_ml_2.communicate(timeout=5)
            assert json.loads(out_ml_2)["event_id"] == "ev-ml-2"
            assert w_ukti_2.poll() is None
            w_ukti_2.terminate()
            w_ukti_2.wait(timeout=5)

            assert chan_proc.stdin is not None
            chan_proc.stdin.close()
            chan_proc.wait(timeout=5)
            assert run_slack("stop").returncode == 0

            # 4b. Single-project channel with alias matching a secondary session (`alias = "ui"`,
            #     `sessions = ["main", "ui"]`) must start cleanly and still route `<@U1> ui:` to `ui`.
            write_cfg(base_toml(proj_block(repo_ukti, sessions=["main", "ui"], alias="ui")))
            single_start = run_slack("listen", "--background")
            assert single_start.returncode == 0, single_start.stderr
            w_single_main = start_wait(repo_ukti, "main")
            w_single_ui = start_wait(repo_ukti, "ui")
            push_event(make_human_msg("ev-single-ui", "1700000210.000100", "<@U1> ui: reach ui"), "env-10")
            out_single_ui, err_single_ui = w_single_ui.communicate(timeout=5)
            assert w_single_ui.returncode == 0, err_single_ui
            assert json.loads(out_single_ui)["event_id"] == "ev-single-ui"
            assert w_single_main.poll() is None
            w_single_main.terminate()
            w_single_main.wait(timeout=5)
            assert run_slack("stop").returncode == 0
        finally:
            for proc in child_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            _cleanup_inbox_listener(xdg, "U1", env, root)

        # 5. Guides stay under 61,500 bytes and document shared channels.
        repo_root = SOURCE.parent
        assert len((repo_root / "src/forge/templates/skill.md").read_bytes()) < 61_500
        ref_text = (repo_root / "src/forge/templates/run-reference.md").read_text(encoding="utf-8")
        assert "Shared-channel multi-project routing" in ref_text
        assert "restart any pre-upgrade `forge-slack channel` session" in ref_text
        for synced in (
            repo_root / ".claude/skills/forge/run-reference.md",
            repo_root / ".codex/skills/forge/run-reference.md",
        ):
            assert synced.read_text(encoding="utf-8") == ref_text


FAKE_THREAD_FOLLOW_CLIENT = '''
import json as _json
import os as _os
from pathlib import Path as _Path
import threading as _threading
import time as _time
from types import SimpleNamespace as _SimpleNamespace
import slack_sdk as _slack_sdk
import slack_sdk.socket_mode as _socket_mode

_real_monotonic = _time.monotonic


def _fake_monotonic():
    offset_file = _os.environ.get("FORGE_TEST_CLOCK_OFFSET")
    if offset_file:
        p = _Path(offset_file)
        if p.exists():
            try:
                return _real_monotonic() + float(p.read_text(encoding="utf-8").strip())
            except ValueError:
                pass
    return _real_monotonic()


_time.monotonic = _fake_monotonic


class _ThreadFollowWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self, **kwargs):
        bot_uid = _os.environ.get("FORGE_TEST_BOT_USER_ID", "UBOT1")
        bot_id = _os.environ.get("FORGE_TEST_BOT_ID", "B1")
        return {"ok": True, "user_id": bot_uid, "bot_id": bot_id, "team_id": "T1"}

    def conversations_history(self, *, channel, limit=1, **kwargs):
        return {"ok": True, "messages": []}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        log_env = _os.environ.get("FORGE_TEST_REACTIONS")
        if log_env:
            with _Path(log_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({"op": "add", "channel": channel, "ts": timestamp, "name": name}) + "\\n")
        return {"ok": True}

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        log_env = _os.environ.get("FORGE_TEST_REACTIONS")
        if log_env:
            with _Path(log_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({"op": "remove", "channel": channel, "ts": timestamp, "name": name}) + "\\n")
        return {"ok": True}

    def chat_postMessage(self, *, channel, text, thread_ts=None, blocks=None, **kwargs):
        log_path = _Path(_os.environ["FORGE_TEST_POSTS"])
        existing = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
        seq = len(existing) + 1
        ts = f"1700000500.{seq:06d}"
        entry = {
            "channel": channel,
            "text": text,
            "blocks": blocks,
            "ts": ts,
            "thread_ts": thread_ts,
        }
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(_json.dumps(entry) + "\\n")
        pre_spec = _os.environ.get("FORGE_TEST_PRE_RETURN_SPEC")
        if pre_spec:
            spec = _json.loads(_Path(pre_spec).read_text(encoding="utf-8"))
            event_payload = {
                "team_id": "T1",
                "event_id": spec["event_id"],
                "event": {
                    "type": "message",
                    "subtype": "bot_message",
                    "bot_id": spec["bot_id"],
                    "channel": channel,
                    "text": text,
                    "ts": ts,
                    "thread_ts": thread_ts or ts,
                },
            }
            for ev_file in spec["events_files"]:
                with _Path(ev_file).open("a", encoding="utf-8") as handle:
                    handle.write(_json.dumps({
                        "type": "event",
                        "envelope_id": spec["envelope_id"],
                        "payload": event_payload,
                    }) + "\\n")
            for done_file in spec["done_files"]:
                deadline = _real_monotonic() + 10.0
                done_path = _Path(done_file)
                while _real_monotonic() < deadline:
                    if done_path.exists() and spec["envelope_id"] in done_path.read_text(encoding="utf-8").splitlines():
                        break
                    _time.sleep(0.02)
        return {"ok": True, "channel": channel, "ts": ts}


class _ThreadFollowSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=False):
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self._connected = False
        self._closed = False

    def is_connected(self):
        return self._connected

    def connect(self):
        self._connected = True
        _threading.Thread(target=self._watch_events, daemon=True).start()

    def _watch_events(self):
        events_file = _Path(_os.environ["FORGE_TEST_EVENTS"])
        done_file = _os.environ.get("FORGE_TEST_DONE")
        offset = 0
        while not self._closed:
            if events_file.exists():
                data = events_file.read_text(encoding="utf-8")
                if len(data) > offset:
                    chunk = data[offset:]
                    offset = len(data)
                    for line in chunk.splitlines():
                        if not line.strip():
                            continue
                        item = _json.loads(line)
                        if item.get("type") == "event":
                            req = _SimpleNamespace(
                                type="events_api",
                                envelope_id=item["envelope_id"],
                                payload=item["payload"],
                            )
                            self.socket_mode_request_listeners[0](self, req)
                            if done_file:
                                with _Path(done_file).open("a", encoding="utf-8") as handle:
                                    handle.write(item["envelope_id"] + "\\n")
            _time.sleep(0.02)

    def send_socket_mode_response(self, response):
        acks = _os.environ.get("FORGE_TEST_ACKS")
        if acks:
            with _Path(acks).open("a", encoding="utf-8") as handle:
                handle.write(response.envelope_id + "\\n")

    def close(self):
        self._connected = False
        self._closed = True


_socket_mode.SocketModeClient = _ThreadFollowSocketModeClient
_slack_sdk.WebClient = _ThreadFollowWebClient
'''


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_4_active_thread_follow_replies():
    with tempfile.TemporaryDirectory(prefix="sux2-tf-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        stub = root / "stub"
        stub.mkdir()
        (stub / "sitecustomize.py").write_text(FAKE_THREAD_FOLLOW_CLIENT, encoding="utf-8")

        repo_dir = _init_git_repo(root / "repo-main", user_name="Ravi")
        posts_log = root / "posts.jsonl"
        clock_offset = root / "clock-offset.txt"

        # Two listeners in the same workspace/channel:
        # Listener A (U1, B1, sessions=["main", "ui"]), Listener B (U2, B2, sessions=["main", "ops"]).
        xdg_a = root / "cfg-a"
        xdg_b = root / "cfg-b"
        events_a = root / "events-a.jsonl"
        events_b = root / "events-b.jsonl"
        acks_a = root / "acks-a.log"
        acks_b = root / "acks-b.log"
        done_a = root / "done-a.log"
        done_b = root / "done-b.log"
        reactions_a = root / "reactions-a.jsonl"
        reactions_b = root / "reactions-b.jsonl"

        def _write_listener_cfg(xdg_dir: Path, *, user_id: str, bot_user_id: str, sessions: list[str]) -> None:
            cfg_dir = xdg_dir / "forge"
            cfg_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            cfg_path = cfg_dir / "slack.toml"
            cfg_path.write_text(
                f'app_token = "xapp-{user_id}"\n'
                f'bot_token = "xoxb-{user_id}"\n'
                'team_id = "T1"\n'
                f'user_id = "{user_id}"\n'
                f'bot_user_id = "{bot_user_id}"\n\n'
                "[bots]\n"
                'B1 = "U1"\n'
                'B2 = "U2"\n\n'
                "[people]\n"
                'ravi = "U1"\n'
                'sakshi = "U2"\n'
                'alex = "U3"\n\n'
                f"[projects.{json.dumps(str(repo_dir))}]\n"
                'channel = "C1"\n'
                f"sessions = {json.dumps(sessions)}\n",
                encoding="utf-8",
            )
            cfg_path.chmod(0o600)

        _write_listener_cfg(xdg_a, user_id="U1", bot_user_id="UBOT1", sessions=["main", "ui"])
        _write_listener_cfg(xdg_b, user_id="U2", bot_user_id="UBOT2", sessions=["main", "ops"])

        clean_env = {
            k: v for k, v in os.environ.items()
            if k not in (
                "FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN",
                "T3_ACP_MCP_NODE", "ANTIGRAVITY_CONVERSATION_ID",
                "ANTIGRAVITY_APP_DATA_DIR", "CODEX_THREAD_ID", "CLAUDECODE",
            )
            and not k.startswith("T3_CODE_")
        }
        env_a = {
            **clean_env,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg_a),
            "PYTHONPATH": os.pathsep.join([str(stub), str(SOURCE)]),
            "FORGE_TEST_POSTS": str(posts_log),
            "FORGE_TEST_EVENTS": str(events_a),
            "FORGE_TEST_ACKS": str(acks_a),
            "FORGE_TEST_DONE": str(done_a),
            "FORGE_TEST_REACTIONS": str(reactions_a),
            "FORGE_TEST_BOT_USER_ID": "UBOT1",
            "FORGE_TEST_BOT_ID": "B1",
            "FORGE_TEST_CLOCK_OFFSET": str(clock_offset),
        }
        env_b = {
            **clean_env,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg_b),
            "PYTHONPATH": os.pathsep.join([str(stub), str(SOURCE)]),
            "FORGE_TEST_POSTS": str(posts_log),
            "FORGE_TEST_EVENTS": str(events_b),
            "FORGE_TEST_ACKS": str(acks_b),
            "FORGE_TEST_DONE": str(done_b),
            "FORGE_TEST_REACTIONS": str(reactions_b),
            "FORGE_TEST_BOT_USER_ID": "UBOT2",
            "FORGE_TEST_BOT_ID": "B2",
        }

        child_procs: list[subprocess.Popen] = []

        def run_slack(env: dict[str, str], *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            run_env = {**env, **(extra_env or {})}
            return subprocess.run(
                [sys.executable, "-P", "-m", "forge.slack", *args],
                cwd=repo_dir, env=run_env, capture_output=True, text=True, timeout=15,
            )

        def status_sessions(env: dict[str, str]) -> dict[str, dict]:
            res = run_slack(env, "status", "--json")
            assert res.returncode == 0, res.stderr
            return {item["session"]: item for item in json.loads(res.stdout)["sessions"]}

        def start_wait(env: dict[str, str], session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-P", "-m", "forge.slack", "wait", session],
                cwd=repo_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            child_procs.append(proc)
            _wait_until(
                lambda: status_sessions(env).get(session, {}).get("mode") == "wait",
                message=f"wait {session} did not arm",
            )
            return proc

        def push_and_wait(targets: list[tuple[Path, Path]], env_id: str, payload: dict) -> None:
            record = json.dumps({"type": "event", "envelope_id": env_id, "payload": payload}) + "\n"
            for ev_file, _ in targets:
                with ev_file.open("a", encoding="utf-8") as handle:
                    handle.write(record)
            for _, done_file in targets:
                _wait_until(
                    lambda df=done_file: df.exists() and env_id in df.read_text(encoding="utf-8").splitlines(),
                    message=f"event {env_id} did not finish processing",
                )

        def human_payload(ev_id: str, user: str, text: str, ts: str, thread_ts: str | None = None) -> dict:
            ev: dict[str, object] = {"type": "message", "channel": "C1", "user": user, "text": text, "ts": ts}
            if thread_ts is not None:
                ev["thread_ts"] = thread_ts
            return {"team_id": "T1", "event_id": ev_id, "event": ev}

        def bot_payload(ev_id: str, bot_id: str, text: str, ts: str, thread_ts: str | None = None) -> dict:
            ev: dict[str, object] = {
                "type": "message", "subtype": "bot_message", "bot_id": bot_id,
                "channel": "C1", "text": text, "ts": ts,
            }
            if thread_ts is not None:
                ev["thread_ts"] = thread_ts
            return {"team_id": "T1", "event_id": ev_id, "event": ev}

        def read_reactions(path: Path) -> list[dict]:
            if not path.exists():
                return []
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

        def read_posts() -> list[dict]:
            if not posts_log.exists():
                return []
            return [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines() if line]

        try:
            assert run_slack(env_a, "listen", "--background").returncode == 0
            assert run_slack(env_b, "listen", "--background").returncode == 0

            # 1. Full flow with a distinct human teammate listed in [people] (alex = U3, no bot in [bots]):
            #    human question -> coordinator ordinary answer (--to alex) -> unaddressed human
            #    follow-up from U3 wakes ONLY Listener A main with via="thread_follow" + eyes reaction,
            #    while an unlisted human (U_STRANGER) stays ignored.
            w_a_main = start_wait(env_a, "main")
            w_a_ui = start_wait(env_a, "ui")
            w_b_main = start_wait(env_b, "main")
            t1 = "1700000601.000100"
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-1",
                human_payload("ev-tf-1", "U3", "<@U1> check build", t1),
            )
            r1 = json.loads(w_a_main.communicate(timeout=5)[0])
            assert r1["event_id"] == "ev-tf-1"
            assert r1["sender"] == "U3"
            assert "via" not in r1
            assert w_a_ui.poll() is None
            assert w_b_main.poll() is None

            # Coordinator replies to human teammate (--to alex) in thread t1; send + echoed bot event keep tracking.
            ans = run_slack(
                env_a, "send", "--to", "alex", "--session", "main",
                "--thread", t1, "--ack-ts", t1, "Build is green.",
            )
            assert ans.returncode == 0, ans.stderr
            last_post = read_posts()[-1]
            assert last_post["text"].splitlines()[0] == "<@U3>"
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-1-ans",
                bot_payload("ev-tf-1-ans", "B1", last_post["text"], last_post["ts"], t1),
            )

            # Teammate U3 posts an unaddressed follow-up in thread t1 -> wakes ONLY Listener A main with via="thread_follow".
            w_a_main = start_wait(env_a, "main")
            t1_followup = "1700000601.000200"
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-2",
                human_payload("ev-tf-2", "U3", "thanks, can you also check tests?", t1_followup, t1),
            )
            r2 = json.loads(w_a_main.communicate(timeout=5)[0])
            assert r2["event_id"] == "ev-tf-2"
            assert r2["sender"] == "U3"
            assert r2["via"] == "thread_follow"
            assert r2["thread_ts"] == t1
            assert w_a_ui.poll() is None
            assert w_b_main.poll() is None
            assert any(
                r["op"] == "add" and r["ts"] == t1_followup and r["name"] == "eyes"
                for r in read_reactions(reactions_a)
            )

            # Unlisted stranger (not in user_id, [bots], or [people]) wakes NOBODY even in an active thread.
            w_a_main = start_wait(env_a, "main")
            push_and_wait(
                [(events_a, done_a)], "tf-stranger-ign",
                human_payload("ev-tf-stranger", "U_STRANGER", "random reply", "1700000601.000220", t1),
            )
            assert w_a_main.poll() is None

            # Coordinator-initiated unaddressed thread root (--to omitted) tracks its returned ts.
            root_send = run_slack(env_a, "send", "--session", "main", "Release checklist started.")
            assert root_send.returncode == 0, root_send.stderr
            root_ts = json.loads(root_send.stdout)["thread_ts"]
            push_and_wait(
                [(events_a, done_a)], "tf-root-follow",
                human_payload("ev-tf-root-follow", "U3", "include the migration note", "1700000601.000250", root_ts),
            )
            r_root = json.loads(w_a_main.communicate(timeout=5)[0])
            assert r_root["event_id"] == "ev-tf-root-follow"
            assert r_root["sender"] == "U3"
            assert r_root["via"] == "thread_follow"

            # Self-session (B1/U1 main) and unlisted bot replies stay silent, while listed bot B2
            # wakes main with via="thread_follow" (and leaves ui silent).
            w_a_main = start_wait(env_a, "main")
            push_and_wait(
                [(events_a, done_a)], "tf-bot-ign",
                bot_payload("ev-tf-bot-ign", "B1", "From U1 main\n[fyi] automated update", "1700000601.000300", t1),
            )
            push_and_wait(
                [(events_a, done_a)], "tf-bot-unlisted",
                bot_payload("ev-tf-bot-unlisted", "B_UNLISTED", "unlisted bot reply in thread", "1700000601.000350", t1),
            )
            assert w_a_main.poll() is None
            assert w_a_ui.poll() is None
            push_and_wait(
                [(events_a, done_a)], "tf-bot-plain",
                bot_payload("ev-tf-bot-plain", "B2", "plain bot reply in thread", "1700000601.000400", t1),
            )
            r_bot = json.loads(w_a_main.communicate(timeout=5)[0])
            assert r_bot["event_id"] == "ev-tf-bot-plain"
            assert r_bot["sender"] == "U2"
            assert r_bot["via"] == "thread_follow"
            assert r_bot["kind"] == "ask"
            assert "sender_session" not in r_bot
            assert w_a_ui.poll() is None
            w_a_main = start_wait(env_a, "main")

            # Unaddressed top-level human message (not a thread reply) wakes NOBODY.
            push_and_wait(
                [(events_a, done_a)], "tf-top-ign",
                human_payload("ev-tf-top-ign", "U3", "general channel chat", "1700000601.000500"),
            )
            assert w_a_main.poll() is None

            # 2. Two-listener human handoff: human hands thread t1 from Listener A to Listener B,
            #    then posts an untagged follow-up -> ONLY Listener B wakes, Listener A stays silent.
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-handoff-human",
                human_payload("ev-tf-ho-h", "U3", "<@U2> can you take over this thread?", "1700000601.000600", t1),
            )
            rb1 = json.loads(w_b_main.communicate(timeout=5)[0])
            assert rb1["event_id"] == "ev-tf-ho-h"
            assert w_a_main.poll() is None

            w_b_main = start_wait(env_b, "main")
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-handoff-follow",
                human_payload("ev-tf-ho-f", "U3", "here are the logs", "1700000601.000700", t1),
            )
            rb2 = json.loads(w_b_main.communicate(timeout=5)[0])
            assert rb2["event_id"] == "ev-tf-ho-f"
            assert rb2["via"] == "thread_follow"
            assert w_a_main.poll() is None
            assert w_a_ui.poll() is None

            # 3. Local same-laptop handoff (main -> ui) in BOTH event orderings:
            # 3a. Send-then-event ordering on thread t_loc1.
            t_loc1 = "1700000602.000100"
            push_and_wait([(events_a, done_a)], "tf-loc1-init", human_payload("ev-loc1-init", "U1", "<@U1> start", t_loc1))
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-loc1-init"

            w_a_main = start_wait(env_a, "main")
            ho_send1 = run_slack(
                env_a, "send", "--to", "ravi ui:", "--session", "main",
                "--thread", t_loc1, "--kind", "handoff", "Handing UI work over.",
            )
            assert ho_send1.returncode == 0, ho_send1.stderr
            ho_post1 = read_posts()[-1]
            push_and_wait(
                [(events_a, done_a)], "tf-loc1-ho",
                bot_payload("ev-loc1-ho", "B1", ho_post1["text"], ho_post1["ts"], t_loc1),
            )
            assert json.loads(w_a_ui.communicate(timeout=5)[0])["event_id"] == "ev-loc1-ho"
            assert w_a_main.poll() is None

            w_a_ui = start_wait(env_a, "ui")
            push_and_wait(
                [(events_a, done_a)], "tf-loc1-follow",
                human_payload("ev-loc1-follow", "U1", "use the compact layout", "1700000602.000200", t_loc1),
            )
            r_loc1 = json.loads(w_a_ui.communicate(timeout=5)[0])
            assert r_loc1["event_id"] == "ev-loc1-follow"
            assert r_loc1["via"] == "thread_follow"
            assert w_a_main.poll() is None

            # 3b. Event-then-send ordering on thread t_loc2:
            #     Event arrives & tracks ui BEFORE slack_post.send calls untrack_thread(..., session="main").
            t_loc2 = "1700000603.000100"
            push_and_wait([(events_a, done_a)], "tf-loc2-init", human_payload("ev-loc2-init", "U1", "<@U1> start 2", t_loc2))
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-loc2-init"

            w_a_main = start_wait(env_a, "main")
            w_a_ui = start_wait(env_a, "ui")
            pre_spec_local = root / "pre-local.json"
            pre_spec_local.write_text(json.dumps({
                "event_id": "ev-loc2-ho",
                "envelope_id": "tf-loc2-ho",
                "bot_id": "B1",
                "events_files": [str(events_a)],
                "done_files": [str(done_a)],
            }), encoding="utf-8")
            ho_send2 = run_slack(
                env_a, "send", "--to", "ravi ui:", "--session", "main",
                "--thread", t_loc2, "--kind", "handoff", "Handing over before send returns.",
                extra_env={"FORGE_TEST_PRE_RETURN_SPEC": str(pre_spec_local)},
            )
            assert ho_send2.returncode == 0, ho_send2.stderr
            assert json.loads(w_a_ui.communicate(timeout=5)[0])["event_id"] == "ev-loc2-ho"
            assert w_a_main.poll() is None

            # Untagged human follow-up MUST still wake ui (untrack session="main" did not erase ui!).
            w_a_ui = start_wait(env_a, "ui")
            push_and_wait(
                [(events_a, done_a)], "tf-loc2-follow",
                human_payload("ev-loc2-follow", "U1", "looks sharp", "1700000603.000200", t_loc2),
            )
            r_loc2 = json.loads(w_a_ui.communicate(timeout=5)[0])
            assert r_loc2["event_id"] == "ev-loc2-follow"
            assert r_loc2["via"] == "thread_follow"
            assert w_a_main.poll() is None

            # 4. Outgoing remote coordinator handoff (Listener A main -> Listener B ops) in BOTH event orders:
            # 4a. Send-then-event on t_rem1.
            t_rem1 = "1700000604.000100"
            push_and_wait([(events_a, done_a)], "tf-rem1-init", human_payload("ev-rem1-init", "U1", "<@U1> deploy", t_rem1))
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-rem1-init"

            w_a_main = start_wait(env_a, "main")
            w_b_ops = start_wait(env_b, "ops")
            rem_send1 = run_slack(
                env_a, "send", "--to", "sakshi ops:", "--session", "main",
                "--thread", t_rem1, "--kind", "handoff", "Over to ops.",
            )
            assert rem_send1.returncode == 0, rem_send1.stderr
            rem_post1 = read_posts()[-1]
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-rem1-ho",
                bot_payload("ev-rem1-ho", "B1", rem_post1["text"], rem_post1["ts"], t_rem1),
            )
            assert json.loads(w_b_ops.communicate(timeout=5)[0])["event_id"] == "ev-rem1-ho"
            assert w_a_main.poll() is None

            w_b_ops = start_wait(env_b, "ops")
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-rem1-follow",
                human_payload("ev-rem1-follow", "U1", "ship to staging", "1700000604.000200", t_rem1),
            )
            r_rem1 = json.loads(w_b_ops.communicate(timeout=5)[0])
            assert r_rem1["event_id"] == "ev-rem1-follow"
            assert r_rem1["via"] == "thread_follow"
            assert w_a_main.poll() is None

            # 4b. Event-then-send on t_rem2.
            t_rem2 = "1700000605.000100"
            push_and_wait([(events_a, done_a)], "tf-rem2-init", human_payload("ev-rem2-init", "U1", "<@U1> deploy 2", t_rem2))
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-rem2-init"

            w_a_main = start_wait(env_a, "main")
            w_b_ops = start_wait(env_b, "ops")
            pre_spec_rem = root / "pre-rem.json"
            pre_spec_rem.write_text(json.dumps({
                "event_id": "ev-rem2-ho",
                "envelope_id": "tf-rem2-ho",
                "bot_id": "B1",
                "events_files": [str(events_a), str(events_b)],
                "done_files": [str(done_a), str(done_b)],
            }), encoding="utf-8")
            rem_send2 = run_slack(
                env_a, "send", "--to", "sakshi ops:", "--session", "main",
                "--thread", t_rem2, "--kind", "handoff", "Over to ops (event first).",
                extra_env={"FORGE_TEST_PRE_RETURN_SPEC": str(pre_spec_rem)},
            )
            assert rem_send2.returncode == 0, rem_send2.stderr
            assert json.loads(w_b_ops.communicate(timeout=5)[0])["event_id"] == "ev-rem2-ho"
            assert w_a_main.poll() is None

            w_b_ops = start_wait(env_b, "ops")
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-rem2-follow",
                human_payload("ev-rem2-follow", "U1", "confirmed on staging", "1700000605.000200", t_rem2),
            )
            r_rem2 = json.loads(w_b_ops.communicate(timeout=5)[0])
            assert r_rem2["event_id"] == "ev-rem2-follow"
            assert r_rem2["via"] == "thread_follow"
            assert w_a_main.poll() is None

            # 5. Tracked thread followed by forge-all broadcast AND replies from BOTH listeners ->
            #    thread stays ambiguous so untagged human reply wakes NOBODY until one coordinator
            #    is explicitly addressed again.
            t_bc = "1700000606.000100"
            push_and_wait([(events_a, done_a)], "tf-bc-init", human_payload("ev-bc-init", "U3", "<@U1> check release", t_bc))
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-bc-init"

            w_a_main = start_wait(env_a, "main")
            w_a_ui = start_wait(env_a, "ui")
            w_b_main = start_wait(env_b, "main")
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-bc-all",
                human_payload("ev-bc-all", "U3", "forge-all pause deploys", "1700000606.000200", t_bc),
            )
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-bc-all"
            assert json.loads(w_a_ui.communicate(timeout=5)[0])["event_id"] == "ev-bc-all"
            assert json.loads(w_b_main.communicate(timeout=5)[0])["event_id"] == "ev-bc-all"

            # Both listeners reply in-thread to the broadcast (one with --to alex, one unaddressed).
            bc_reply_a = run_slack(
                env_a, "send", "--to", "alex", "--session", "main",
                "--thread", t_bc, "Listener A paused.",
            )
            assert bc_reply_a.returncode == 0, bc_reply_a.stderr
            bc_post_a = read_posts()[-1]
            bc_reply_b = run_slack(
                env_b, "send", "--session", "main",
                "--thread", t_bc, "Listener B paused.",
            )
            assert bc_reply_b.returncode == 0, bc_reply_b.stderr
            bc_post_b = read_posts()[-1]
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-bc-ra",
                bot_payload("ev-bc-ra", "B1", bc_post_a["text"], bc_post_a["ts"], t_bc),
            )
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-bc-rb",
                bot_payload("ev-bc-rb", "B2", bc_post_b["text"], bc_post_b["ts"], t_bc),
            )

            w_a_main = start_wait(env_a, "main")
            w_a_ui = start_wait(env_a, "ui")
            w_b_main = start_wait(env_b, "main")
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-bc-silent",
                human_payload("ev-bc-silent", "U3", "anyone seeing errors?", "1700000606.000300", t_bc),
            )
            assert w_a_main.poll() is None
            assert w_a_ui.poll() is None
            assert w_b_main.poll() is None

            # Explicitly address ui -> re-tracks ui on Listener A, so next untagged reply wakes ui only.
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-bc-pick",
                human_payload("ev-bc-pick", "U3", "<@U1> ui: take this thread", "1700000606.000400", t_bc),
            )
            assert json.loads(w_a_ui.communicate(timeout=5)[0])["event_id"] == "ev-bc-pick"
            assert w_a_main.poll() is None
            assert w_b_main.poll() is None

            w_a_ui = start_wait(env_a, "ui")
            push_and_wait(
                [(events_a, done_a), (events_b, done_b)], "tf-bc-resumed",
                human_payload("ev-bc-resumed", "U3", "fix the header spacing", "1700000606.000500", t_bc),
            )
            r_bc = json.loads(w_a_ui.communicate(timeout=5)[0])
            assert r_bc["event_id"] == "ev-bc-resumed"
            assert r_bc["via"] == "thread_follow"
            assert w_a_main.poll() is None
            assert w_b_main.poll() is None

            # 6. 24-hour TTL expiry: follow-up at 20h (before original deadline) wakes main without
            #    extending the deadline; follow-up at 25h (after original deadline) wakes NOBODY.
            t_ttl = "1700000607.000100"
            push_and_wait([(events_a, done_a)], "tf-ttl-init", human_payload("ev-ttl-init", "U3", "<@U1> track ttl", t_ttl))
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-ttl-init"

            w_a_main = start_wait(env_a, "main")
            clock_offset.write_text("72000\n", encoding="utf-8")
            push_and_wait(
                [(events_a, done_a)], "tf-ttl-before",
                human_payload("ev-ttl-before", "U3", "still tracking at 20h?", "1700000607.000200", t_ttl),
            )
            r_ttl_before = json.loads(w_a_main.communicate(timeout=5)[0])
            assert r_ttl_before["event_id"] == "ev-ttl-before"
            assert r_ttl_before["via"] == "thread_follow"

            # Coordinator replies at 20h -> must still respect original 24h deadline.
            ttl_ans = run_slack(
                env_a, "send", "--to", "alex", "--session", "main",
                "--thread", t_ttl, "Still on it.",
            )
            assert ttl_ans.returncode == 0, ttl_ans.stderr
            ttl_post = read_posts()[-1]
            push_and_wait(
                [(events_a, done_a)], "tf-ttl-ans",
                bot_payload("ev-ttl-ans", "B1", ttl_post["text"], ttl_post["ts"], t_ttl),
            )

            w_a_main = start_wait(env_a, "main")
            clock_offset.write_text("90000\n", encoding="utf-8")
            push_and_wait(
                [(events_a, done_a)], "tf-ttl-expired",
                human_payload("ev-ttl-expired", "U3", "still following after 24h?", "1700000607.000300", t_ttl),
            )
            assert w_a_main.poll() is None

            # Explicit mention after expiry wakes main and starts a fresh 24h window.
            push_and_wait(
                [(events_a, done_a)], "tf-ttl-rearm",
                human_payload("ev-ttl-rearm", "U3", "<@U1> waking again", "1700000607.000400", t_ttl),
            )
            assert json.loads(w_a_main.communicate(timeout=5)[0])["event_id"] == "ev-ttl-rearm"
            clock_offset.unlink(missing_ok=True)

            # Stop both listeners cleanly.
            for proc in child_procs:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            assert run_slack(env_a, "stop").returncode == 0
            assert run_slack(env_b, "stop").returncode == 0
        finally:
            for proc in child_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            _cleanup_inbox_listener(xdg_a, "U1", env_a, root)
            _cleanup_inbox_listener(xdg_b, "U2", env_b, root)

        # 7. Guides stay under 61,500 bytes and document active thread-follow replies.
        repo_root = SOURCE.parent
        assert len((repo_root / "src/forge/templates/skill.md").read_bytes()) < 61_500
        ref_text = (repo_root / "src/forge/templates/run-reference.md").read_text(encoding="utf-8")
        assert "Active thread-follow replies" in ref_text
        assert '"via": "thread_follow"' in ref_text
        for synced in (
            repo_root / ".claude/skills/forge/run-reference.md",
            repo_root / ".codex/skills/forge/run-reference.md",
        ):
            assert synced.read_text(encoding="utf-8") == ref_text


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_5_enriched_item_cards_and_verified_unblocks():
    with tempfile.TemporaryDirectory(prefix="sux2-cards-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "config"
        posts_log = root / "posts.jsonl"
        stub = root / "stub"
        stub.mkdir()
        (stub / "sitecustomize.py").write_text(FAKE_SETUP_WEB_CLIENT, encoding="utf-8")

        def git(cwd: Path, *args: str, date: str | None = None) -> str:
            env = {**os.environ}
            if date is not None:
                env["GIT_AUTHOR_DATE"] = date
                env["GIT_COMMITTER_DATE"] = date
            proc = subprocess.run(
                ["git", *args],
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            return proc.stdout.strip()

        def init_committed_repo(path: Path, *, branch: str = "main") -> Path:
            path.mkdir(parents=True, exist_ok=True)
            git(path, "init", "-q", "-b", branch)
            git(path, "config", "user.name", "Ravi")
            git(path, "config", "user.email", "ravi@example.com")
            return path.resolve()

        # Repo 1: real origin/main with story plans GC06 and GC07.
        bare = root / "origin.git"
        bare.mkdir()
        git(bare, "init", "-q", "--bare", "-b", "main")
        repo = init_committed_repo(root / "shop")
        git(repo, "remote", "add", "origin", str(bare))

        plan_gc06 = (
            "# Release checkout\n\n"
            "## What changes for you\n\n"
            "- Checkout ships cleanly.\n\n"
            "## Done when\n\n"
            "1. All parts land.\n\n"
            "## Tasks\n\n"
            "New moving parts: none\n\n"
            "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
            "| PART-A | Part A | First prerequisite | 1 | `a.py` | `tests/test_a.py` | none | no | |\n"
            "| PART-B | Part B | Second prerequisite | 1 | `b.py` | `tests/test_b.py` | none | no | |\n"
            "| EARLY | Early | Already merged dependent | 1 | `e.py` | `tests/test_e.py` | PART-A | no | |\n"
            "| RELEASE | Release | Waits for A and B | 1 | `r.py` | `tests/test_r.py` | PART-A, PART-B | no | |\n"
            "| LATER | Later | Waits for Release | 1 | `l.py` | `tests/test_l.py` | RELEASE | no | |\n\n"
            "## Risks\n\n"
            "Risks: none one-way.\n"
        )
        plan_gc07 = (
            "# Followup story\n\n"
            "## What changes for you\n\n"
            "- Cross-story followup lands.\n\n"
            "## Done when\n\n"
            "1. Followup lands.\n\n"
            "## Tasks\n\n"
            "New moving parts: none\n\n"
            "| ID | Name | What it delivers | Covers | Scope | Tests | After | User-facing | Developer |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
            "| FOLLOWUP | Followup | Cross-story dependent | 1 | `f.py` | `tests/test_f.py` | GC06/PART-A, GC06/PART-B | no | |\n\n"
            "## Risks\n\n"
            "Risks: none one-way.\n"
        )

        (repo / "plans").mkdir(parents=True)
        (repo / "plans/GC06.md").write_text(plan_gc06, encoding="utf-8")
        (repo / "plans/GC07.md").write_text(plan_gc07, encoding="utf-8")
        git(repo, "add", "plans/GC06.md", "plans/GC07.md")
        git(repo, "commit", "-q", "-m", "Add plans", date="2026-12-15T09:00:00Z")
        git(repo, "push", "-q", "-u", "origin", "main")
        git(repo, "remote", "set-head", "origin", "main")

        # Repo 2: missing default branch and missing plan (only branch `wip`),
        # plus GitHub HTTPS origin to verify events.jsonl-only PR URL derivation.
        repo_unverified = init_committed_repo(root / "no-main", branch="wip")
        git(repo_unverified, "remote", "add", "origin", "https://github.com/acme/other.git")
        (repo_unverified / "README.md").write_text("hi\n", encoding="utf-8")
        git(repo_unverified, "add", "README.md")
        git(repo_unverified, "commit", "-q", "-m", "Init wip", date="2026-12-15T09:00:00Z")

        # Write local Forge records matching close.py:1085 and board_facts.py:369-387.
        forge_dir = repo / ".git/forge"
        forge_dir.mkdir(parents=True, exist_ok=True)
        (forge_dir / "events.jsonl").write_text(
            json.dumps({
                "id": "ev-pr-628",
                "item": "GC06/PART-A",
                "event": "pull request published",
                "at": "2026-12-15T09:30:00+00:00",
                "round": 1,
                "number": 628,
            }) + "\n",
            encoding="utf-8",
        )
        (forge_dir / "prs-cache.json").write_text(
            json.dumps({
                "at": "2026-12-15T09:35:00+00:00",
                "open_snapshot": [
                    {
                        "number": 629,
                        "url": "https://github.com/acme/shop/pull/629",
                        "headRefName": "task/GC06-PART-B",
                        "state": "OPEN",
                    },
                ],
                "data": {
                    "open": [],
                    "weeks": [
                        {
                            "start": "2026-12-14T00:00:00+00:00",
                            "complete": True,
                            "prs": [
                                {
                                    "number": 628,
                                    "url": "https://github.com/acme/shop/pull/628",
                                    "headRefName": "task/GC06-PART-A",
                                    "state": "MERGED",
                                },
                            ],
                        },
                    ],
                },
            }),
            encoding="utf-8",
        )

        # Repo 2 has events.jsonl only (no prs-cache.json) and GitHub origin URL.
        other_forge_dir = repo_unverified / ".git/forge"
        other_forge_dir.mkdir(parents=True, exist_ok=True)
        (other_forge_dir / "events.jsonl").write_text(
            json.dumps({
                "id": "ev-pr-701",
                "item": "GC06/PART-A",
                "event": "pull request published",
                "at": "2026-12-15T09:30:00+00:00",
                "round": 1,
                "number": 701,
            }) + "\n",
            encoding="utf-8",
        )

        cfg_dir = xdg / "forge"
        cfg_dir.mkdir(parents=True)
        cfg_file = cfg_dir / "slack.toml"
        cfg_file.write_text(
            'app_token = "xapp-1-cards"\n'
            'bot_token = "xoxb-cards"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n'
            'machine = "laptop"\n\n'
            '[bots]\n'
            'B1 = "U1"\n\n'
            '[people]\n'
            'ravi = "U1"\n\n'
            f'[projects."{repo}"]\n'
            'channel = "C1"\n'
            'sessions = ["main"]\n\n'
            f'[projects."{repo_unverified}"]\n'
            'channel = "C2"\n'
            'sessions = ["main"]\n',
            encoding="utf-8",
        )
        os.chmod(cfg_file, 0o600)

        env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg),
            "PYTHONPATH": os.pathsep.join((str(stub), str(SOURCE))),
            "FORGE_TEST_POSTS": str(posts_log),
        }

        def send_card(cwd: Path, *args: str) -> dict:
            before = len(posts_log.read_text(encoding="utf-8").splitlines()) if posts_log.exists() else 0
            proc = subprocess.run(
                [sys.executable, "-m", "forge.slack", "send", *args],
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            assert proc.returncode == 0, proc.stdout + proc.stderr
            lines = posts_log.read_text(encoding="utf-8").splitlines()
            assert len(lines) == before + 1
            return json.loads(lines[-1])

        def section_text(post: dict) -> str:
            return post["blocks"][0]["text"]["text"]

        def meta_text(post: dict) -> str:
            # PR links and Unblocks now render in a separate context block above the signature footer.
            blocks = post["blocks"]
            if len(blocks) == 3 and blocks[1]["type"] == "context":
                element = blocks[1]["elements"][0]
                assert element["type"] == "mrkdwn"
                return element["text"]
            return ""

        # 1. Shipped item NOT yet merged on origin/main -> clickable PR link shown in metadata context, Unblocks omitted.
        p1 = send_card(repo, "--kind", "shipped", "--item", "GC06/PART-A", "Shipped PART-A.")
        assert "<https://github.com/acme/shop/pull/628|PR #628>" in meta_text(p1)
        assert "<https://github.com/acme/shop/pull/628|PR #628>" not in section_text(p1)
        assert "Unblocks:" not in meta_text(p1)

        # 2. Merge PART-A and EARLY (at T1), leaving PART-B unmerged.
        tasks_dir = repo / ".factory/stories/GC06/tasks"
        tasks_dir.mkdir(parents=True, exist_ok=True)
        (tasks_dir / "PART-A.json").write_text(json.dumps({"branch": "task/GC06-PART-A", "status": "done"}), encoding="utf-8")
        (tasks_dir / "EARLY.json").write_text(json.dumps({"branch": "task/GC06-EARLY", "status": "done"}), encoding="utf-8")
        git(repo, "add", ".factory/stories/GC06/tasks/PART-A.json", ".factory/stories/GC06/tasks/EARLY.json")
        git(repo, "commit", "-q", "-m", "Merge PART-A and EARLY", date="2026-12-15T10:00:00Z")
        git(repo, "push", "-q", "origin", "main")

        # PART-A is merged, EARLY is already merged, PART-B is still unmerged -> Unblocks omitted.
        p2 = send_card(repo, "--kind", "shipped", "--item", "GC06/PART-A", "Shipped PART-A.")
        assert "<https://github.com/acme/shop/pull/628|PR #628>" in meta_text(p2)
        assert "Unblocks:" not in meta_text(p2)
        assert "GC06/EARLY" not in meta_text(p2)
        assert "GC06/RELEASE" not in meta_text(p2)

        # 3. Merge PART-B (at T2 > T1). Now both prerequisites of RELEASE and FOLLOWUP are merged,
        # and PART-B is the last prerequisite to merge.
        (tasks_dir / "PART-B.json").write_text(json.dumps({"branch": "task/GC06-PART-B", "status": "done"}), encoding="utf-8")
        git(repo, "add", ".factory/stories/GC06/tasks/PART-B.json")
        git(repo, "commit", "-q", "-m", "Merge PART-B", date="2026-12-15T11:00:00Z")
        git(repo, "push", "-q", "origin", "main")

        p3 = send_card(repo, "--kind", "shipped", "--item", "GC06/PART-B", "Merged PART-B.")
        m3 = meta_text(p3)
        assert m3 == "<https://github.com/acme/shop/pull/629|PR #629> · Unblocks: GC06/RELEASE, GC07/FOLLOWUP"
        assert "Unblocks:" not in section_text(p3)
        assert "GC06/EARLY" not in m3
        assert "GC06/LATER" not in m3

        # 4. Delayed shipped card for earlier prerequisite PART-A (T1 < T2) must NOT credit PART-A.
        p4 = send_card(repo, "--kind", "shipped", "--item", "GC06/PART-A", "Late shipped notice for PART-A.")
        m4 = meta_text(p4)
        assert "<https://github.com/acme/shop/pull/628|PR #628>" in m4
        assert "Unblocks:" not in m4

        # 5. Non-shipped kind shows PR link without Unblocks.
        p5 = send_card(repo, "--kind", "fyi", "--item", "GC06/PART-B", "Heads up on PART-B.")
        m5 = meta_text(p5)
        assert "<https://github.com/acme/shop/pull/629|PR #629>" in m5
        assert "Unblocks:" not in m5

        # 6. Body deduplication: do not repeat PR #629 or GC06/RELEASE already in body.
        p6 = send_card(repo, "--kind", "shipped", "--item", "GC06/PART-B", "Merged PR #629 — GC06/RELEASE is ready.")
        m6 = meta_text(p6)
        assert m6 == "Unblocks: GC07/FOLLOWUP"
        assert "<https://github.com/acme/shop/pull/629|PR #629>" not in m6

        p7 = send_card(
            repo, "--kind", "shipped", "--item", "GC06/PART-B",
            "Merged https://github.com/acme/shop/pull/629; unblocks GC06/RELEASE and GC07/FOLLOWUP.",
        )
        assert len(p7["blocks"]) == 2  # section + signature footer only; no duplicate metadata context block

        # 7. Missing default branch / missing plan omits Unblocks cleanly while still deriving PR URL
        # from events.jsonl + GitHub origin remote when prs-cache.json is absent.
        p8 = send_card(repo_unverified, "--kind", "shipped", "--item", "GC06/PART-A", "Shipped without main.")
        m8 = meta_text(p8)
        assert "<https://github.com/acme/other/pull/701|PR #701>" in m8
        assert "Unblocks:" not in m8

        # 8. Unknown item without local PR records omits metadata cleanly.
        p9 = send_card(repo, "--kind", "fyi", "--item", "GC06/LATER", "Queued for later.")
        assert len(p9["blocks"]) == 2

        # 9. Guides stay under 61,500 bytes and document enriched item cards.
        repo_root = SOURCE.parent
        assert len((repo_root / "src/forge/templates/skill.md").read_bytes()) < 61_500
        ref_text = (repo_root / "src/forge/templates/run-reference.md").read_text(encoding="utf-8")
        assert "Enriched item cards" in ref_text
        assert "Unblocks:" in ref_text
        for synced in (
            repo_root / ".claude/skills/forge/run-reference.md",
            repo_root / ".codex/skills/forge/run-reference.md",
        ):
            assert synced.read_text(encoding="utf-8") == ref_text
