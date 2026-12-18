"""Prove that two independent Slack connections wake their local sessions."""
import json
import os
from pathlib import Path
import queue
import signal
import stat
import subprocess
import sys
import tempfile
import threading

import pytest

STORY = "FORGE-SLACK-1"
SOURCE = Path(__file__).resolve().parents[1] / "src"


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_1_two_listeners_deliver_in_project_and_isolate_their_local_sessions(monkeypatch):
    with tempfile.TemporaryDirectory(prefix="s-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        main_checkout = root / "main"
        linked_worktree = root / "linked"
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(root / "config"))
        subprocess.run(["git", "init", "-q", str(main_checkout)], check=True)
        subprocess.run(
            ["git", "-C", str(main_checkout), "-c", "user.name=Test", "-c",
             "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(main_checkout), "worktree", "add", "-qb", "pilot",
             str(linked_worktree)], check=True,
        )

        roots = [root / "alice", root / "bob"]

        def write_config(config_root, user_id):
            directory = config_root / "forge"
            directory.mkdir(mode=0o700, parents=True)
            path = directory / "slack.toml"
            path.write_text(
                f'''app_token = "xapp-{user_id}"
bot_token = "xoxb-{user_id}"
team_id = "T1"
user_id = "{user_id}"

[bots]
B1 = "U1"
B2 = "U2"

[projects.{json.dumps(str(main_checkout.resolve()))}]
channel = "C1"
sessions = ["pilot"]
''',
                encoding="utf-8",
            )
            path.chmod(0o600)
            return path

        broad_config_root = root / "broad"
        broad_config = write_config(broad_config_root, "U1")
        broad_config.chmod(0o644)

        base_env = {
            **os.environ,
            "HOME": str(home),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }
        refused = subprocess.run(
            [sys.executable, "-m", "forge.slack", "listen"], cwd=main_checkout,
            env={**base_env, "XDG_CONFIG_HOME": str(broad_config_root)},
            capture_output=True, text=True, timeout=5,
        )
        assert refused.returncode == 1
        assert "0600" in refused.stderr
        assert "xapp-U1" not in refused.stderr
        assert "xoxb-U1" not in refused.stderr

        for config_root, user_id in zip(roots, ("U1", "U2")):
            write_config(config_root, user_id)

        for command in ("wait", "channel"):
            refused = subprocess.run(
                [sys.executable, "-m", "forge.slack", command, "pilot"], cwd=home,
                env={**base_env, "XDG_CONFIG_HOME": str(roots[0])},
                capture_output=True, text=True, timeout=5,
            )
            assert refused.returncode == 1
            assert f"Run forge-slack {command} from a project checkout." in refused.stderr
            assert "Traceback" not in refused.stderr

        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(
            '''import json
import os
import sys
import threading
from types import SimpleNamespace
from pathlib import Path
import slack_sdk
import slack_sdk.socket_mode as socket_mode

class _StubWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self, **kwargs):
        return {"ok": True}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}

class FakeSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=True):
        self.app_token = app_token
        self.socket_mode_request_listeners = []

    def connect(self):
        assert self.app_token == os.environ["FORGE_TEST_APP_TOKEN"]
        print("READY", flush=True)
        threading.Thread(target=self.read_events, daemon=True).start()

    def read_events(self):
        for line in sys.stdin:
            value = json.loads(line)
            request = SimpleNamespace(type="events_api",
                envelope_id=value["envelope_id"], payload=value["payload"])
            self.socket_mode_request_listeners[0](self, request)

    def send_socket_mode_response(self, response):
        pass

    def close(self):
        Path(os.environ["FORGE_TEST_CLOSED"]).touch()

socket_mode.SocketModeClient = FakeSocketModeClient
slack_sdk.WebClient = _StubWebClient
''',
            encoding="utf-8",
        )

        def environment(config_root, user_id):
            return {
                **base_env,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(config_root),
                "PYTHONPATH": os.pathsep.join((str(fake_modules), str(SOURCE),
                                                 os.environ.get("PYTHONPATH", ""))),
                "FORGE_TEST_APP_TOKEN": f"xapp-{user_id}",
                "FORGE_TEST_CLOSED": str(config_root / "closed"),
            }

        listener_processes = []
        channel_processes = []
        output_readers = []
        try:
            ready = []
            for config_root, directory, user_id in zip(
                roots, (home, linked_worktree), ("U1", "U2")
            ):
                process = subprocess.Popen(
                    [sys.executable, "-m", "forge.slack", "listen"], cwd=directory,
                    env=environment(config_root, user_id), stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                listener_processes.append(process)
                lines = queue.Queue()

                def read_ready(stream, destination):
                    for line in stream:
                        destination.put(line.rstrip("\n"))

                reader = threading.Thread(target=read_ready, args=(process.stdout, lines))
                reader.start()
                output_readers.append(reader)
                assert lines.get(timeout=5) == "READY"
                ready.append(process)

            def open_channel(config_root, worktree):
                process = subprocess.Popen(
                    [sys.executable, "-m", "forge.slack", "channel", "pilot"],
                    cwd=worktree, env={**base_env, "XDG_CONFIG_HOME": str(config_root)},
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                )
                channel_processes.append(process)
                messages = queue.Queue()

                def read_messages():
                    for line in process.stdout:
                        messages.put(json.loads(line))

                reader = threading.Thread(target=read_messages)
                reader.start()
                output_readers.append(reader)
                process.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                        "protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "pilot-test", "version": "1"},
                    },
                }) + "\n")
                process.stdin.flush()
                initialized = messages.get(timeout=5)
                assert "claude/channel" in initialized["result"]["capabilities"]["experimental"]
                process.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "method": "notifications/initialized", "params": {},
                }) + "\n")
                process.stdin.flush()
                process.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "id": 2, "method": "ping", "params": {},
                }) + "\n")
                process.stdin.flush()
                assert messages.get(timeout=5)["id"] == 2
                return messages

            alice_process, bob_process = ready
            alice_root, bob_root = roots
            alice_channel = open_channel(alice_root, main_checkout)
            bob_channel = open_channel(bob_root, linked_worktree)

            for config_root in roots:
                inboxes = list((config_root / "forge").rglob("*.sock"))
                assert len(inboxes) == 1
                inbox = inboxes[0]
                assert stat.S_IMODE(inbox.stat().st_mode) == 0o600
                assert stat.S_IMODE(inbox.parent.stat().st_mode) == 0o700
                assert inbox.stat().st_uid == inbox.parent.stat().st_uid == os.getuid()

            def event(process, event_id, *, team="T1", channel="C1", bot="B2", text):
                payload = {"team_id": team, "event_id": str(event_id), "event": {
                    "type": "message", "channel": channel, "bot_id": bot,
                    "text": text, "ts": f"1700000000.{event_id}",
                    "thread_ts": "1700000000.0",
                }}
                process.stdin.write(json.dumps({
                    "envelope_id": f"envelope-{event_id}", "payload": payload,
                }) + "\n")
                process.stdin.flush()

            # Done-when 3 (WAKE) requires bot posts to put the destination on line 1
            # and "From <owner> <session>" on line 2 (replacing PROVE's single-line bot text).
            event(alice_process, "wrong-team", team="T2", text="<@U1>\nFrom U2 pilot\nignored")
            event(alice_process, "wrong-channel", channel="C2", text="<@U1>\nFrom U2 pilot\nignored")
            event(alice_process, "unknown-bot", bot="B3", text="<@U1>\nFrom U2 pilot\nignored")
            for process in ready:
                event(process, "alice-message", text="<@U1>\nFrom U2 pilot\nfrom Bob")
                event(process, "alice-message", text="<@U1>\nFrom U2 pilot\nduplicate")
                event(process, "alice-followup", text="<@U1>\nFrom U2 pilot\nafter duplicate")
                event(process, "bob-message", bot="B1", text="<@U2>\nFrom U1 pilot\nfrom Alice")

            alice_message = alice_channel.get(timeout=5)
            assert alice_message["method"] == "notifications/claude/channel"
            assert alice_message["params"]["content"] == "<@U1>\nFrom U2 pilot\nfrom Bob"
            assert alice_channel.get(timeout=5)["params"]["content"] == (
                "<@U1>\nFrom U2 pilot\nafter duplicate")
            bob_message = bob_channel.get(timeout=5)
            assert bob_message["method"] == "notifications/claude/channel"
            assert bob_message["params"]["content"] == "<@U2>\nFrom U1 pilot\nfrom Alice"
            assert bob_message["params"]["meta"] == {
                "channel": "C1", "event_id": "bob-message", "sender": "U1",
                "sender_session": "pilot",
                "ts": "1700000000.bob-message", "thread_ts": "1700000000.0",
                "kind": "ask",
            }

            alice_process.send_signal(signal.SIGINT)
            assert alice_process.wait(timeout=5) == 0
            assert (alice_root / "closed").is_file()
            event(bob_process, "after-disconnect", bot="B1",
                  text="<@U2>\nFrom U1 pilot\nwhile Alice is offline")
            assert bob_channel.get(timeout=5)["params"]["content"] == (
                "<@U2>\nFrom U1 pilot\nwhile Alice is offline")
        finally:
            for process in listener_processes:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                if process.stdin:
                    process.stdin.close()
                if process.stderr:
                    process.stderr.close()
            for process in channel_processes:
                if process.stdin:
                    process.stdin.close()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            for reader in output_readers:
                reader.join(timeout=5)
                assert not reader.is_alive()
