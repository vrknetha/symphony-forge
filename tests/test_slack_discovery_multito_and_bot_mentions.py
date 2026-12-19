"""Prove Slack manifest scopes, channel roster discovery, multi-recipient --to, inline bot wakes, and synced guides.

Test-audit:
1. Protect five end-to-end contracts in `forge-slack` and synced coordinator guides:
   (a) `forge-slack manifest` includes `channels:read` and `users:read`, and `forge-slack --help`
       documents `groups:read` alongside `groups:history` for private channels;
   (b) `forge-slack setup`, `forge-slack send`, and `forge-slack listen` auto-discover channel human
       members (`[people]` name -> U...) via `conversations.members` and `users.info` merged under
       explicit overrides, degrade cleanly on `missing_scope` with a one-line scope tip, and `setup`
       prints discovered channel bot `B0...` IDs without auto-authorizing them in `[bots]`;
   (c) `slack_transport` wakes the primary `main = true` session when an authorized `[bots]` app
       mentions our user or bot ID inline without `--to`, in a multi-recipient envelope where another
       recipient is listed first, or inline in the body after another `--to` recipient, while ignoring
       unauthorized bots and self-posts unless addressed to another local session, preserving full
       delivered body text;
   (d) `forge-slack send` accepts multiple `--to` recipients (repeated `--to` or comma-separated)
       resolving names to `<@USER_ID>` tags and refusing `forge-all` combined with other targets;
   (e) synced coordinator guides (`SKILL.md` and `run-reference.md`) instruct coordinators to always
       tag people or bots with `<@USER_ID>` or `--to <name>` instead of plain names when expecting a
       reply, delivered to both new (`forge init`) and upgraded (`forge sync`) repos.
2. Removing `channels:read`/`users:read` from the manifest, skipping `conversations.members`/`users.info`
   discovery or letting discovered names overwrite explicit `[people]`, auto-writing discovered bots
   into `[bots]`, failing instead of printing a one-line scope tip on `missing_scope`, rejecting
   repeated or comma-separated `--to`, dropping inline or non-first authorized bot mentions, waking on
   bot self-posts, or omitting the guide wording fails the matching end-to-end test.
3. New; closest `tests/test_slack_ux2.py::test_1_guided_setup_and_people_name_addressing`,
   `tests/test_slack_flattened_envelopes_and_default_fyi.py::test_1_flattened_and_multiline_bot_envelopes_deliver_reliably`,
   and `tests/test_slack_flattened_envelopes_and_default_fyi.py::test_3_send_defaults_to_fyi_and_syncs_guides_for_new_and_upgraded_repos`;
   none of those tests cover `channels:read`/`users:read` manifest scopes, `conversations.members` +
   `users.info` roster discovery and `B0...` bot printing, `missing_scope` degradation, multi-recipient
   `--to`, authorized inline bot mentions without `--to`, or plain-name warning sync in `SKILL.md`.
4. No test-only production seam; exercises real `forge-slack manifest`, `forge-slack --help`,
   `forge-slack setup`, `forge-slack send`, `forge-slack listen`, `forge-slack wait`, `forge init`,
   and `forge sync` with only a fake Slack SDK edge.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

import pytest

from test_setup import _fresh_client
from test_slack_ux2 import _init_git_repo
from test_slack_wake import SOURCE, _read_line, _wait_until

STORY = "slack-roster-discovery-and-inline-mentions"

FAKE_ROSTER_SDK = """
import json
import os
from pathlib import Path
import sys
import threading
import types


class SlackClientError(Exception):
    pass


class SlackApiError(SlackClientError):
    def __init__(self, message, response):
        super().__init__(message)
        self.response = response


class _Resp(dict):
    def get(self, key, default=None):
        return super().get(key, default)


class WebClient:
    def __init__(self, token=None, **kwargs):
        self.token = token

    def auth_test(self):
        auth_map = json.loads(os.environ.get("FORGE_TEST_AUTH_MAP", "{}"))
        if self.token in auth_map:
            return _Resp(auth_map[self.token])
        return _Resp({
            "ok": True,
            "team_id": "T1",
            "bot_id": "B1",
            "user_id": os.environ.get("FORGE_TEST_BOT_USER_ID", "UBOT1"),
            "user": "forge-bot",
        })

    def conversations_history(self, **kwargs):
        return _Resp({"ok": True, "messages": [], "has_more": False})

    def conversations_members(self, channel=None, cursor=None, limit=200):
        scope_map = json.loads(os.environ.get("FORGE_TEST_MEMBERS_SCOPE", "{}"))
        if self.token in scope_map:
            err = scope_map[self.token]
            raise SlackApiError(err["error"], _Resp({"ok": False, **err}))
        pages = json.loads(os.environ.get("FORGE_TEST_CHANNEL_MEMBERS", "{}")).get(channel, [])
        idx = int(cursor) if cursor else 0
        if idx >= len(pages):
            return _Resp({"ok": True, "members": [], "response_metadata": {"next_cursor": ""}})
        next_cursor = str(idx + 1) if idx + 1 < len(pages) else ""
        return _Resp({
            "ok": True,
            "members": pages[idx],
            "response_metadata": {"next_cursor": next_cursor},
        })

    def users_info(self, user=None):
        scope_map = json.loads(os.environ.get("FORGE_TEST_USERS_SCOPE", "{}"))
        if self.token in scope_map:
            err = scope_map[self.token]
            raise SlackApiError(err["error"], _Resp({"ok": False, **err}))
        users = json.loads(os.environ.get("FORGE_TEST_USERS_INFO", "{}"))
        if user not in users:
            raise SlackApiError("user_not_found", _Resp({"ok": False, "error": "user_not_found"}))
        return _Resp({"ok": True, "user": users[user]})

    def chat_postMessage(self, **kwargs):
        log_path = os.environ.get("FORGE_TEST_POSTS")
        if log_path:
            with Path(log_path).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"token": self.token, **kwargs}) + "\\n")
        return _Resp({"ok": True, "ts": "1700003000.000100"})

    def reactions_add(self, **kwargs):
        log_path = os.environ.get("FORGE_TEST_REACTIONS")
        if log_path:
            with Path(log_path).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"op": "add", **kwargs}) + "\\n")
        return _Resp({"ok": True})

    def reactions_remove(self, **kwargs):
        return _Resp({"ok": True})


class SocketModeResponse:
    def __init__(self, envelope_id):
        self.envelope_id = envelope_id


class SocketModeClient:
    def __init__(self, app_token=None, **kwargs):
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self.message_listeners = []
        self.on_close_listeners = []
        self._connected = False
        self._stop = threading.Event()
        self._reader = None

    def is_connected(self):
        return self._connected

    def send_socket_mode_response(self, response):
        pass

    def connect(self):
        self._connected = True
        ready = os.environ.get("FORGE_TEST_READY")
        if ready:
            Path(ready).write_text("ready\\n", encoding="utf-8")

        def pump():
            for raw in sys.stdin:
                if self._stop.is_set():
                    break
                item = json.loads(raw)
                req = types.SimpleNamespace(
                    envelope_id=item.get("envelope_id", "env"),
                    type="events_api",
                    payload=item["payload"],
                )
                for listener in list(self.socket_mode_request_listeners):
                    listener(self, req)

        self._reader = threading.Thread(target=pump, daemon=True)
        self._reader.start()

    def close(self):
        self._connected = False
        self._stop.set()


sdk = types.ModuleType("slack_sdk")
sdk.WebClient = WebClient
errors_mod = types.ModuleType("slack_sdk.errors")
errors_mod.SlackApiError = SlackApiError
errors_mod.SlackClientError = SlackClientError
sm_mod = types.ModuleType("slack_sdk.socket_mode")
sm_mod.SocketModeClient = SocketModeClient
sm_resp_mod = types.ModuleType("slack_sdk.socket_mode.response")
sm_resp_mod.SocketModeResponse = SocketModeResponse

sys.modules["slack_sdk"] = sdk
sys.modules["slack_sdk.errors"] = errors_mod
sys.modules["slack_sdk.socket_mode"] = sm_mod
sys.modules["slack_sdk.socket_mode.response"] = sm_resp_mod
"""


def _base_env(home: Path, xdg: Path, fake_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(xdg),
        "PYTHONPATH": os.pathsep.join([str(fake_dir), str(SOURCE)]),
    }
    for key in ("FORGE_SLACK_APP_TOKEN", "FORGE_SLACK_BOT_TOKEN"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def _stop_proc(proc: subprocess.Popen) -> tuple[str, str]:
    if proc.poll() is None:
        proc.terminate()
    try:
        return proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.communicate(timeout=5)


def _send_event(proc: subprocess.Popen, event_id: str, event: dict[str, object]) -> None:
    payload = {"team_id": "T1", "event_id": event_id, "event": event}
    assert proc.stdin is not None
    proc.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
    proc.stdin.flush()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_1_manifest_and_help_include_discovery_and_private_channel_scopes():
    """forge-slack manifest adds channels:read and users:read, and help documents groups:read alongside groups:history."""
    env = {**os.environ, "PYTHONPATH": str(SOURCE)}
    manifest_proc = subprocess.run(
        [sys.executable, "-m", "forge.slack", "manifest"],
        env=env, capture_output=True, text=True, timeout=10,
    )
    assert manifest_proc.returncode == 0, manifest_proc.stderr
    manifest = json.loads(manifest_proc.stdout)
    bot_scopes = manifest["oauth_config"]["scopes"]["bot"]
    for scope in ("chat:write", "channels:history", "channels:read", "users:read", "reactions:write"):
        assert scope in bot_scopes, f"manifest missing scope {scope}"

    help_proc = subprocess.run(
        [sys.executable, "-m", "forge.slack", "--help"],
        env=env, capture_output=True, text=True, timeout=10,
    )
    assert help_proc.returncode == 0, help_proc.stderr
    assert "channels:read" in help_proc.stdout
    assert "users:read" in help_proc.stdout
    assert "groups:history" in help_proc.stdout
    assert "groups:read" in help_proc.stdout


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="forge-slack requires a Unix system")
def test_2_setup_and_send_discover_channel_members_bots_and_multi_to():
    """setup/send auto-discover channel humans under explicit overrides, print B0... bots, support multi --to, and degrade on missing_scope."""
    with tempfile.TemporaryDirectory(prefix="srd2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        xdg = root / "cfg"
        fake_dir = root / "fake"
        fake_dir.mkdir()
        (fake_dir / "sitecustomize.py").write_text(FAKE_ROSTER_SDK, encoding="utf-8")
        posts_log = root / "posts.jsonl"
        checkout = _init_git_repo(root / "repo")

        bot_full = "xoxb-full-scopes"
        bot_old = "xoxb-old-missing-scope"
        auth_map = {
            bot_full: {"ok": True, "team_id": "T1", "bot_id": "B1", "user_id": "UBOT1", "user": "ravi-bot"},
            bot_old: {"ok": True, "team_id": "T1", "bot_id": "B1", "user_id": "UBOT1", "user": "ravi-bot"},
        }
        channel_members = {
            "C1": [
                ["U1", "U2", "UBOT1", "USLACKBOT"],
                ["U3", "U4", "U5", "U_DEL", "UBOT2"],
            ],
        }
        users_info = {
            "U1": {"id": "U1", "is_bot": False, "name": "ravi", "profile": {"display_name": "Ravi"}},
            "U2": {"id": "U2", "is_bot": False, "name": "sakshi.k", "profile": {"display_name": "sakshi"}},
            "U3": {"id": "U3", "is_bot": False, "name": "alex.m", "profile": {"display_name": "Alex"}},
            "U4": {"id": "U4", "is_bot": False, "name": "sam.s", "profile": {"real_name": "Sam Smith"}},
            "U5": {"id": "U5", "is_bot": False, "name": "sam.j", "profile": {"real_name": "Sam Jones"}},
            "U_DEL": {"id": "U_DEL", "is_bot": False, "deleted": True, "name": "gone"},
            "UBOT1": {"id": "UBOT1", "is_bot": True, "name": "ravi-bot", "profile": {"bot_id": "B1"}},
            "UBOT2": {
                "id": "UBOT2",
                "is_bot": True,
                "name": "sakshi-bot",
                "real_name": "Sakshi Forge",
                "profile": {"bot_id": "B0SAKSHI"},
            },
        }
        env = _base_env(home, xdg, fake_dir, {
            "FORGE_TEST_AUTH_MAP": json.dumps(auth_map),
            "FORGE_TEST_CHANNEL_MEMBERS": json.dumps(channel_members),
            "FORGE_TEST_USERS_INFO": json.dumps(users_info),
            "FORGE_TEST_MEMBERS_SCOPE": json.dumps({
                bot_old: {"error": "missing_scope", "needed": "channels:read"},
            }),
            "FORGE_TEST_POSTS": str(posts_log),
        })

        def run_slack(*args: str, extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-m", "forge.slack", *args],
                cwd=checkout, env={**env, **(extra or {})},
                capture_output=True, text=True, timeout=15,
            )

        # 1. Setup auto-discovers channel humans into [people] under explicit --name override,
        #    and prints discovered B0... bot ID without auto-authorizing it in [bots].
        setup_ok = run_slack(
            "setup", "--non-interactive",
            "--user-id", "U1", "--channel", "C1", "--name", "rk",
            extra={"FORGE_SLACK_APP_TOKEN": "xapp-1", "FORGE_SLACK_BOT_TOKEN": bot_full},
        )
        assert setup_ok.returncode == 0, setup_ok.stderr
        assert "B0SAKSHI" in setup_ok.stdout
        assert "not auto-authorized" in setup_ok.stdout
        assert "Sakshi Forge" in setup_ok.stdout

        saved = tomllib.loads((xdg / "forge/slack.toml").read_text(encoding="utf-8"))
        assert saved["bots"] == {"B1": "U1"}
        assert "B0SAKSHI" not in saved["bots"]
        assert saved["people"]["rk"] == "U1"
        assert "Ravi" not in saved["people"]  # explicit override for U1 wins
        assert saved["people"]["sakshi"] == "U2"
        assert saved["people"]["Alex"] == "U3"
        assert saved["people"]["sam.s"] == "U4"
        assert saved["people"]["sam.j"] == "U5"
        assert "gone" not in saved["people"]

        # 2. Runtime send auto-discovers channel humans merged under explicit overrides,
        #    and supports both repeated --to and comma-separated --to recipients.
        minimal_toml = (
            'app_token = "xapp-1"\n'
            f'bot_token = "{bot_full}"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n\n'
            '[people]\n'
            'rk = "U1"\n'
            'alex = "U999"\n\n'
            f'[projects.{json.dumps(str(checkout))}]\n'
            'channel = "C1"\n'
            'sessions = ["main", "ui"]\n'
        )
        cfg_file = xdg / "forge/slack.toml"
        cfg_file.write_text(minimal_toml, encoding="utf-8")
        cfg_file.chmod(0o600)

        # Repeated --to: sakshi (auto-discovered -> U2) + alex (explicit override -> U999)
        rep = run_slack("send", "--to", "sakshi", "--to", "alex", "--kind", "ask", "Please review PR #12")
        assert rep.returncode == 0, rep.stderr

        # Comma-separated --to with session token: "sakshi, sam.s ui:"
        comma = run_slack("send", "--to", "sakshi, sam.s ui:", "Check both builds")
        assert comma.returncode == 0, comma.stderr

        # forge-all combined with another recipient is refused loudly.
        bad_mix = run_slack("send", "--to", "forge-all", "--to", "sakshi", "No mix")
        assert bad_mix.returncode == 1
        assert "forge-all" in bad_mix.stderr

        posts = [json.loads(line) for line in posts_log.read_text(encoding="utf-8").splitlines() if line]
        assert len(posts) == 2
        assert posts[0]["text"] == "<@U2> <@U999>\nFrom U1 main\n[ask] Please review PR #12"
        assert posts[0]["blocks"][0]["text"]["text"] == "<@U2> <@U999> · *❓ Question*\nPlease review PR #12"
        assert posts[1]["text"] == "<@U2> <@U4> ui:\nFrom U1 main\n[fyi] Check both builds"
        assert posts[1]["blocks"][0]["text"]["text"] == "<@U2> <@U4> ui: · *💬 Heads up*\nCheck both builds"

        # 3. Older app missing channels:read degrades cleanly in both setup and send with one-line scope tip.
        setup_old = run_slack(
            "setup", "--non-interactive",
            "--user-id", "U1", "--channel", "C1", "--name", "rk",
            extra={"FORGE_SLACK_APP_TOKEN": "xapp-1", "FORGE_SLACK_BOT_TOKEN": bot_old},
        )
        assert setup_old.returncode == 0, setup_old.stderr
        assert "channels:read" in setup_old.stdout
        assert "users:read" in setup_old.stdout

        send_old = run_slack("send", "--to", "alex", "Explicit override still works")
        assert send_old.returncode == 0, send_old.stderr
        assert "channels:read" in send_old.stderr
        assert "users:read" in send_old.stderr


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_3_listen_discovers_humans_and_wakes_on_inline_and_multi_recipient_bot_mentions():
    """listen auto-discovers human members, wakes main on inline/non-first authorized bot mentions with full text, ignores self-posts, and degrades on missing_scope."""
    with tempfile.TemporaryDirectory(prefix="srd3-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        fake_dir = root / "fake"
        fake_dir.mkdir()
        (fake_dir / "sitecustomize.py").write_text(FAKE_ROSTER_SDK, encoding="utf-8")
        checkout = _init_git_repo(root / "repo")

        cfg = root / "cfg"
        forge_dir = cfg / "forge"
        forge_dir.mkdir(mode=0o700, parents=True)
        cfg_file = forge_dir / "slack.toml"
        cfg_file.write_text(
            'app_token = "xapp-1"\n'
            'bot_token = "xoxb-full"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n'
            'bot_user_id = "UBOT1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n'
            'B2 = "U2"\n\n'
            '[people]\n'
            'alex = "U999"\n\n'
            f'[projects.{json.dumps(str(checkout))}]\n'
            'channel = "C1"\n'
            'sessions = ["main", "ui"]\n',
            encoding="utf-8",
        )
        cfg_file.chmod(0o600)

        # Peer coordinator config (U2, session ops) to capture real CLI unaddressed send output.
        peer_cfg = root / "cfg-peer"
        peer_forge_dir = peer_cfg / "forge"
        peer_forge_dir.mkdir(mode=0o700, parents=True)
        peer_cfg_file = peer_forge_dir / "slack.toml"
        peer_cfg_file.write_text(
            'app_token = "xapp-2"\n'
            'bot_token = "xoxb-peer"\n'
            'team_id = "T1"\n'
            'user_id = "U2"\n\n'
            '[bots]\n'
            'B2 = "U2"\n\n'
            f'[projects.{json.dumps(str(checkout))}]\n'
            'channel = "C1"\n'
            'sessions = ["ops"]\n',
            encoding="utf-8",
        )
        peer_cfg_file.chmod(0o600)
        peer_posts_log = root / "peer-posts.jsonl"

        ready = root / "ready.flag"
        channel_members = {"C1": [["U1", "U2", "U3", "U4", "UBOT1", "UBOT2"]]}
        users_info = {
            "U1": {"id": "U1", "is_bot": False, "name": "ravi", "profile": {"display_name": "Ravi"}},
            "U2": {"id": "U2", "is_bot": False, "name": "sakshi", "profile": {"display_name": "Sakshi"}},
            "U3": {"id": "U3", "is_bot": False, "name": "alex", "profile": {"display_name": "Alex"}},
            "U4": {"id": "U4", "is_bot": False, "name": "maya", "profile": {"display_name": "Maya"}},
            "UBOT1": {"id": "UBOT1", "is_bot": True, "name": "ravi-bot", "profile": {"bot_id": "B1"}},
            "UBOT2": {"id": "UBOT2", "is_bot": True, "name": "sakshi-bot", "profile": {"bot_id": "B2"}},
        }
        env = _base_env(home, cfg, fake_dir, {
            "FORGE_TEST_READY": str(ready),
            "FORGE_TEST_CHANNEL_MEMBERS": json.dumps(channel_members),
            "FORGE_TEST_USERS_INFO": json.dumps(users_info),
        })
        peer_env = _base_env(home, peer_cfg, fake_dir, {
            "FORGE_TEST_POSTS": str(peer_posts_log),
            "FORGE_TEST_CHANNEL_MEMBERS": json.dumps(channel_members),
            "FORGE_TEST_USERS_INFO": json.dumps(users_info),
        })
        listener = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "listen"],
            cwd=checkout, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        waiters: list[subprocess.Popen] = []

        def arm_wait(session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=env,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        try:
            _wait_until(ready.exists)

            # 1. Listener merges discovered members under explicit [people] overrides:
            #    - non-conflicting discovered human U4 (Maya) wakes main;
            #    - displaced discovered human U3 (Alex, overridden by explicit alex = "U999") is ignored;
            #    - explicit override human U999 wakes main.
            w = arm_wait("main")
            human_text = "<@U1> Hey from auto-discovered channel member"
            _send_event(listener, "ev-human-disc", {
                "type": "message", "channel": "C1", "user": "U4",
                "text": human_text, "ts": "1700004001.000100",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-human-disc"
            assert rec["text"] == human_text

            w = arm_wait("main")
            _send_event(listener, "ev-human-displaced", {
                "type": "message", "channel": "C1", "user": "U3",
                "text": "<@U1> Displaced discovered Alex should not wake",
                "ts": "1700004001.000150",
            })
            override_text = "<@U1> Explicit override Alex should wake"
            _send_event(listener, "ev-human-override", {
                "type": "message", "channel": "C1", "user": "U999",
                "text": override_text, "ts": "1700004001.000160",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-human-override"
            assert rec["sender"] == "U999"
            assert rec["text"] == override_text

            # 2. Real CLI unaddressed `forge-slack send` (no --to) mentioning our user ID inline
            #    wakes main with full delivered text and parsed kind.
            cli_send = subprocess.run(
                [
                    sys.executable, "-m", "forge.slack", "send",
                    "--session", "ops", "--kind", "handoff",
                    "Hey <@U4> and <@U1>, please review PR #42",
                ],
                cwd=checkout, env=peer_env, capture_output=True, text=True, timeout=15,
            )
            assert cli_send.returncode == 0, cli_send.stderr
            cli_posted = json.loads(peer_posts_log.read_text(encoding="utf-8").splitlines()[-1])["text"]

            w = arm_wait("main")
            _send_event(listener, "ev-bot-cli-unaddr", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": cli_posted, "ts": "1700004001.000200",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-cli-unaddr"
            assert rec["kind"] == "handoff"
            assert rec["sender"] == "U2"
            assert rec["text"] == cli_posted

            # 2b. Unaddressed bot messages with a `From <USER_ID> <session>` sender prefix
            #     (multi-line and flattened) wake main with full text, sender_session, and
            #     parsed kind (sender header does not interfere with kind parsing), while
            #     spoofed or self `From` prefixes are ignored.
            w = arm_wait("main")
            _send_event(listener, "ev-from-spoof", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": "From U9 ops\n[ask] <@U1> spoofed owner",
                "ts": "1700004001.000220",
            })
            _send_event(listener, "ev-from-self", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B1", "text": "From U1 main\n[ask] <@U1> self from-prefix",
                "ts": "1700004001.000230",
            })
            from_ml_text = "From U2 ops\n[fyi] Heads up <@U1>, staging build is green"
            _send_event(listener, "ev-bot-from-ml", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": from_ml_text, "ts": "1700004001.000240",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-from-ml"
            assert rec["sender"] == "U2"
            assert rec["sender_session"] == "ops"
            assert rec["kind"] == "fyi"
            assert rec["text"] == from_ml_text

            w = arm_wait("main")
            from_flat_text = "From U2 ops [handoff] <@UBOT1> please take over QA"
            _send_event(listener, "ev-bot-from-flat", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": from_flat_text, "ts": "1700004001.000250",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-from-flat"
            assert rec["sender"] == "U2"
            assert rec["sender_session"] == "ops"
            assert rec["kind"] == "handoff"
            assert rec["text"] == from_flat_text

            # 3. Authorized bot B2 mentions our bot user ID inline WITHOUT --to -> wakes main with full body.
            w = arm_wait("main")
            inline_bot_text = "[fyi] Status update for <@UBOT1> on release cut"
            _send_event(listener, "ev-bot-inline-bot", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": inline_bot_text, "ts": "1700004001.000300",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-inline-bot"
            assert rec["kind"] == "fyi"
            assert rec["text"] == inline_bot_text

            # 4. Authorized bot B2 sends multi-recipient --to with another recipient listed first
            #    (multi-line AND Slack-flattened) -> wakes main with full body.
            w = arm_wait("main")
            multi_text = "<@U3> <@U1>\nFrom U2 ops\n[ask] Both check staging logs"
            _send_event(listener, "ev-bot-multi-ml", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": multi_text, "ts": "1700004001.000400",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-multi-ml"
            assert rec["kind"] == "ask"
            assert rec["text"] == multi_text

            w = arm_wait("main")
            flat_multi_text = "<@U3> <@UBOT1> From U2 ops [handoff] Flattened multi-recipient handoff"
            _send_event(listener, "ev-bot-multi-flat", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": flat_multi_text, "ts": "1700004001.000500",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-multi-flat"
            assert rec["kind"] == "handoff"
            assert rec["text"] == flat_multi_text

            # 5. Authorized bot B2 addresses another recipient first and mentions us inline in body -> wakes main.
            w = arm_wait("main")
            other_first_text = "<@U3>\nFrom U2 ops\n[ask] <@U3> cc <@U1> can you confirm?"
            _send_event(listener, "ev-bot-other-first", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": other_first_text, "ts": "1700004001.000600",
            })
            out, err = w.communicate(timeout=5)
            assert w.returncode == 0, err
            rec = json.loads(out)
            assert rec["event_id"] == "ev-bot-other-first"
            assert rec["kind"] == "ask"
            assert rec["text"] == other_first_text

            # 6. Self-posts (without --to or addressed to another user mentioning us inline) and
            #    unauthorized bots are ignored; self-post addressed to another local session (ui) wakes ui.
            w_main = arm_wait("main")
            w_ui = arm_wait("ui")
            _send_event(listener, "ev-self-inline-uid", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B1", "text": "[ask] <@U1> self note without --to", "ts": "1700004001.000700",
            })
            _send_event(listener, "ev-self-inline-bot", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B1", "text": "[ask] <@UBOT1> self bot mention", "ts": "1700004001.000800",
            })
            _send_event(listener, "ev-self-other-cc", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B1", "text": "<@U3>\nFrom U1 main\n[fyi] cc <@U1> self", "ts": "1700004001.000900",
            })
            _send_event(listener, "ev-rogue-inline", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B_ROGUE", "text": "[ask] <@U1> unauthorized bot", "ts": "1700004001.001000",
            })
            self_other_sess = "<@U3> <@U1> ui:\nFrom U1 main\n[handoff] Passing UI work to ui session"
            _send_event(listener, "ev-self-to-ui", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B1", "text": self_other_sess, "ts": "1700004001.001100",
            })
            sentinel = "[fyi] <@U1> sentinel after ignored self-posts"
            _send_event(listener, "ev-sentinel", {
                "type": "message", "subtype": "bot_message", "channel": "C1",
                "bot_id": "B2", "text": sentinel, "ts": "1700004001.001200",
            })

            out_ui, err_ui = w_ui.communicate(timeout=5)
            assert w_ui.returncode == 0, err_ui
            rec_ui = json.loads(out_ui)
            assert rec_ui["event_id"] == "ev-self-to-ui"
            assert rec_ui["text"] == self_other_sess

            out_m, err_m = w_main.communicate(timeout=5)
            assert w_main.returncode == 0, err_m
            rec_m = json.loads(out_m)
            assert rec_m["event_id"] == "ev-sentinel"
            assert rec_m["text"] == sentinel
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            _stop_proc(listener)

        # 7. Listener with missing_scope degrades cleanly, logs one-line scope tip, and stays healthy.
        cfg_old = root / "cfg-old"
        forge_old = cfg_old / "forge"
        forge_old.mkdir(mode=0o700, parents=True)
        old_file = forge_old / "slack.toml"
        old_file.write_text(
            'app_token = "xapp-old"\n'
            'bot_token = "xoxb-old"\n'
            'team_id = "T1"\n'
            'user_id = "U1"\n'
            'bot_user_id = "UBOT1"\n\n'
            '[bots]\n'
            'B1 = "U1"\n\n'
            '[people]\n'
            'alex = "U3"\n\n'
            f'[projects.{json.dumps(str(checkout))}]\n'
            'channel = "C1"\n'
            'sessions = ["main"]\n',
            encoding="utf-8",
        )
        old_file.chmod(0o600)
        ready_old = root / "ready-old.flag"
        env_old = _base_env(home, cfg_old, fake_dir, {
            "FORGE_TEST_READY": str(ready_old),
            "FORGE_TEST_MEMBERS_SCOPE": json.dumps({
                "xoxb-old": {"error": "missing_scope", "needed": "channels:read"},
            }),
        })
        old_listener = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "listen"],
            cwd=checkout, env=env_old,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        old_waiter: subprocess.Popen | None = None
        try:
            _wait_until(ready_old.exists)
            old_waiter = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=env_old,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            assert _read_line(old_waiter.stderr) == "Waiting for Slack messages on session main."
            fallback_text = "<@U1> Explicit people still wake on missing_scope"
            _send_event(old_listener, "ev-old-ok", {
                "type": "message", "channel": "C1", "user": "U3",
                "text": fallback_text, "ts": "1700004002.000100",
            })
            out_o, err_o = old_waiter.communicate(timeout=5)
            assert old_waiter.returncode == 0, err_o
            assert json.loads(out_o)["text"] == fallback_text
        finally:
            if old_waiter is not None and old_waiter.poll() is None:
                old_waiter.terminate()
                old_waiter.wait(timeout=5)
            _, old_stderr = _stop_proc(old_listener)
        assert "channels:read" in old_stderr
        assert "users:read" in old_stderr


def test_4_synced_guides_warn_against_plain_names_for_new_and_upgraded_repos(repo, gh, tmp_path):
    """Both new (forge init) and upgraded (forge sync) repos get plain-name tagging rules in SKILL.md and run-reference.md."""
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    run_ref_tokens = (
        "channels:read",
        "users:read",
        "groups:read",
        "Always tag with `<@USER_ID>` or `--to <name>` when expecting a reply",
        "plain names",
        "repeating `--to`",
        "comma-separated",
    )
    skill_tokens = (
        "<@USER_ID>",
        "--to <name>",
        "plain names",
    )

    for host in (".claude", ".codex"):
        run_ref = (client / host / "skills/forge/run-reference.md").read_text(encoding="utf-8")
        for token in run_ref_tokens:
            assert token in run_ref, f"new repo {host} run-reference.md missing {token!r}"
        skill = (client / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
        for token in skill_tokens:
            assert token in skill, f"new repo {host} SKILL.md missing {token!r}"

    # Simulate an older repo with stale guides on a work branch and verify forge sync upgrades both files.
    subprocess.run(["git", "checkout", "-qb", "fix/upgrade-guides"], cwd=client, check=True)
    for host in (".claude", ".codex"):
        (client / host / "skills/forge/run-reference.md").write_text("# Old run-reference\n", encoding="utf-8")
        (client / host / "skills/forge/SKILL.md").write_text("# Old SKILL\n", encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr

    for host in (".claude", ".codex"):
        run_ref = (client / host / "skills/forge/run-reference.md").read_text(encoding="utf-8")
        for token in run_ref_tokens:
            assert token in run_ref, f"upgraded repo {host} run-reference.md missing {token!r}"
        skill = (client / host / "skills/forge/SKILL.md").read_text(encoding="utf-8")
        for token in skill_tokens:
            assert token in skill, f"upgraded repo {host} SKILL.md missing {token!r}"
