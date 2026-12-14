"""Prove Slack listener wake, re-arm buffering, Codex resume, addressing and wheel install."""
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
import time

import pytest

from conftest import REAL_UV, ROOT

STORY = "FORGE-SLACK-1"
SOURCE = ROOT / "src"

FAKE_SOCKET_MODE = '''import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
import slack_sdk.socket_mode as socket_mode


class FakeSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=False):
        assert auto_reconnect_enabled is True, "auto_reconnect_enabled must stay on"
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self.ack_path = Path(os.environ["FORGE_TEST_ACKS"])

    def connect(self):
        assert self.app_token == os.environ["FORGE_TEST_APP_TOKEN"]
        print("READY", flush=True)
        threading.Thread(target=self.read_events, daemon=True).start()

    def read_events(self):
        for line in sys.stdin:
            value = json.loads(line)
            if value.get("type") == "disconnect":
                print("RECONNECTED", flush=True)
                continue
            request = SimpleNamespace(
                type="events_api",
                envelope_id=value["envelope_id"],
                payload=value["payload"],
            )
            self.socket_mode_request_listeners[0](self, request)

    def send_socket_mode_response(self, response):
        with self.ack_path.open("a", encoding="utf-8") as handle:
            handle.write(response.envelope_id + "\\n")

    def close(self):
        Path(os.environ["FORGE_TEST_CLOSED"]).touch()


socket_mode.SocketModeClient = FakeSocketModeClient
'''


def _setup_workspace(root: Path):
    home = root / "home"
    home.mkdir()
    checkout = root / "project"
    subprocess.run(["git", "init", "-q", str(checkout)], check=True)
    subprocess.run(
        ["git", "-C", str(checkout), "-c", "user.name=Test", "-c",
         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
        check=True,
    )
    config_root = root / "config"
    forge_dir = config_root / "forge"
    forge_dir.mkdir(mode=0o700, parents=True)
    config_file = forge_dir / "slack.toml"
    config_file.write_text(
        f'''app_token = "xapp-test-secret"
bot_token = "xoxb-test-secret"
team_id = "T1"
user_id = "U1"

[bots]
B1 = "U1"
B2 = "U2"

[projects.{json.dumps(str(checkout.resolve()))}]
channel = "C1"
sessions = ["main", "ui", "api"]
''',
        encoding="utf-8",
    )
    config_file.chmod(0o600)

    fake_modules = root / "fake"
    fake_modules.mkdir()
    (fake_modules / "sitecustomize.py").write_text(FAKE_SOCKET_MODE, encoding="utf-8")
    return home, checkout, config_root, fake_modules


def _start_listener(root: Path, home: Path, checkout: Path, config_root: Path,
                    fake_modules: Path, extra_path: Path | None = None):
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(config_root),
        "PYTHONPATH": os.pathsep.join((str(fake_modules), str(SOURCE),
                                       os.environ.get("PYTHONPATH", ""))),
        "FORGE_TEST_APP_TOKEN": "xapp-test-secret",
        "FORGE_TEST_ACKS": str(root / "acks.log"),
        "FORGE_TEST_CLOSED": str(root / "closed"),
    }
    if extra_path is not None:
        env["PATH"] = os.pathsep.join((str(extra_path), env.get("PATH", "")))
    process = subprocess.Popen(
        [sys.executable, "-m", "forge.slack", "listen"], cwd=checkout,
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True,
    )
    stdout_lines: queue.Queue[str] = queue.Queue()
    stderr_lines: list[str] = []

    def read_stdout():
        for line in process.stdout:
            stdout_lines.put(line.rstrip("\n"))

    def read_stderr():
        for line in process.stderr:
            stderr_lines.append(line)

    out_thread = threading.Thread(target=read_stdout)
    err_thread = threading.Thread(target=read_stderr)
    out_thread.start()
    err_thread.start()
    assert stdout_lines.get(timeout=5) == "READY"
    return process, stdout_lines, stderr_lines, [out_thread, err_thread]


def _stop_listener(process, threads):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    for stream in (process.stdin, process.stdout, process.stderr):
        if stream:
            try:
                stream.close()
            except OSError:
                pass
    for thread in threads:
        thread.join(timeout=5)
        assert not thread.is_alive()


def _send_event(process, event_id: str, *, text: str, team: str = "T1",
                channel: str = "C1", user: str | None = "U2", bot: str | None = None):
    event = {
        "type": "message",
        "channel": channel,
        "text": text,
        "ts": f"1700000000.{event_id}",
        "thread_ts": "1700000000.0",
    }
    if bot is not None:
        event["bot_id"] = bot
        event["subtype"] = "bot_message"
    elif user is not None:
        event["user"] = user
    payload = {"team_id": team, "event_id": event_id, "event": event}
    process.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
    process.stdin.flush()


def _wait_until(predicate, timeout: float = 5.0, message: str = "condition timed out"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(message)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_2_listener_wakes_named_claude_session_holds_rearm_reconnects_and_checks_codex_resume():
    with tempfile.TemporaryDirectory(prefix="sw-", dir="/tmp") as temporary:
        root = Path(temporary)
        home, checkout, config_root, fake_modules = _setup_workspace(root)

        fake_bin = root / "bin"
        fake_bin.mkdir()
        codex_log = root / "codex.log"
        codex_mode = root / "codex.mode"
        codex_mode.write_text("resume", encoding="utf-8")
        codex_script = fake_bin / "codex"
        codex_script.write_text(
            f'''#!{sys.executable}
import json, sys
from pathlib import Path

log_path = Path({json.dumps(str(codex_log))})
mode = Path({json.dumps(str(codex_mode))}).read_text(encoding="utf-8").strip()
with log_path.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(sys.argv[1:]) + "\\n")
if mode == "resume":
    print("Resumed thread")
    raise SystemExit(0)
print("Warning: failed to resume thread", file=sys.stderr)
raise SystemExit(0)
''',
            encoding="utf-8",
        )
        codex_script.chmod(0o755)

        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(config_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }

        listener, stdout_lines, stderr_lines, threads = _start_listener(
            root, home, checkout, config_root, fake_modules, extra_path=fake_bin,
        )
        wait_procs = []
        try:
            inboxes = list((config_root / "forge").rglob("*.sock"))
            assert len(inboxes) == 1
            assert stat.S_IMODE(inboxes[0].stat().st_mode) == 0o600
            assert stat.S_IMODE(inboxes[0].parent.stat().st_mode) == 0o700

            # Start two open Claude sessions: ui and api.
            ui_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            api_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "api"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.extend((ui_wait, api_wait))

            assert ui_wait.stderr.readline().strip() == "Waiting for Slack messages on session ui."
            assert api_wait.stderr.readline().strip() == "Waiting for Slack messages on session api."

            # Duplicate wait on the same session is refused once the first wait is registered.
            duplicate = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert duplicate.returncode == 1
            assert "already waiting" in duplicate.stderr

            # Still only one local inbox socket for all of this person's sessions.
            assert len(list((config_root / "forge").rglob("*.sock"))) == 1

            # 1. Idle named session ui wakes while sibling api stays idle.
            _send_event(listener, "wake-ui", text="<@U1> ui: check the button")
            ui_out, ui_err = ui_wait.communicate(timeout=5)
            assert ui_wait.returncode == 0, ui_err
            first = json.loads(ui_out)
            assert first["text"] == "<@U1> ui: check the button"
            assert first["event_id"] == "wake-ui"
            assert api_wait.poll() is None, "sibling session api must stay idle"

            # 2. Arrival during re-arm is held in memory for ui and delivered on re-arm.
            _send_event(listener, "during-rearm", text="<@U1> ui: while re-arming")
            acks = root / "acks.log"
            _wait_until(
                lambda: acks.is_file() and "env-during-rearm" in acks.read_text(encoding="utf-8"),
                message="re-arm event was not acknowledged",
            )
            ui_rearm = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert ui_rearm.returncode == 0, ui_rearm.stderr
            second = json.loads(ui_rearm.stdout)
            assert second["text"] == "<@U1> ui: while re-arming"
            assert second["event_id"] == "during-rearm"
            assert api_wait.poll() is None, "sibling session api must still stay idle"

            # 3. Fresh message arrives after a Slack Socket Mode reconnect.
            ui_after = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.append(ui_after)
            assert ui_after.stderr.readline().strip() == "Waiting for Slack messages on session ui."
            listener.stdin.write(json.dumps({"type": "disconnect"}) + "\n")
            listener.stdin.flush()
            assert stdout_lines.get(timeout=5) == "RECONNECTED"
            _send_event(listener, "after-reconnect", text="<@U1> ui: after reconnect")
            after_out, after_err = ui_after.communicate(timeout=5)
            assert ui_after.returncode == 0, after_err
            assert json.loads(after_out)["event_id"] == "after-reconnect"
            assert api_wait.poll() is None

            # Stop api's Claude wait so we can test Codex binding on api.
            api_wait.terminate()
            api_wait.wait(timeout=5)

            # 4. Codex bind requires a thread ID, queues to exact thread, and treats
            # queued-but-not-resumed as not delivered.
            no_thread_env = {key: value for key, value in client_env.items() if key != "CODEX_THREAD_ID"}
            missing_thread = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "api"],
                cwd=checkout, env=no_thread_env, capture_output=True, text=True, timeout=5,
            )
            assert missing_thread.returncode == 1
            assert "CODEX_THREAD_ID" in missing_thread.stderr

            bound = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "api"],
                cwd=checkout, env={**no_thread_env, "CODEX_THREAD_ID": "thread-api-42"},
                capture_output=True, text=True, timeout=5,
            )
            assert bound.returncode == 0, bound.stderr

            _send_event(listener, "codex-ok", text="<@U1> api: resume please")
            _wait_until(
                lambda: codex_log.is_file() and len(codex_log.read_text(encoding="utf-8").splitlines()) >= 1,
                message="codex queue was not called",
            )
            first_call = json.loads(codex_log.read_text(encoding="utf-8").splitlines()[0])
            assert first_call[:4] == ["queue", "--thread", "thread-api-42", "--message"]
            assert "--resume" in first_call
            assert json.loads(first_call[4])["event_id"] == "codex-ok"
            assert not stderr_lines, f"resumed Codex delivery must not log failure: {stderr_lines}"

            # Now simulate queued-but-not-resumed (exit 0 with warning on stderr).
            codex_mode.write_text("queued-only", encoding="utf-8")
            _send_event(listener, "codex-unresumed", text="<@U1> api: secret-body-text")
            _wait_until(
                lambda: len(stderr_lines) >= 1,
                message="queued-but-not-resumed Codex message must be treated as not delivered",
            )
            logged = "".join(stderr_lines)
            assert "could not reach" in logged
            assert "secret-body-text" not in logged
            assert "xapp-test-secret" not in logged
            assert "xoxb-test-secret" not in logged
        finally:
            for proc in wait_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            _stop_listener(listener, threads)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_3_project_addressing_bot_identity_and_from_line_routing():
    with tempfile.TemporaryDirectory(prefix="sa-", dir="/tmp") as temporary:
        root = Path(temporary)
        home, checkout, config_root, fake_modules = _setup_workspace(root)
        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(config_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }

        listener, _, _, threads = _start_listener(root, home, checkout, config_root, fake_modules)
        channel_procs = []
        readers = []
        try:
            def open_session(name: str):
                proc = subprocess.Popen(
                    [sys.executable, "-m", "forge.slack", "channel", name],
                    cwd=checkout, env=client_env, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                channel_procs.append(proc)
                inbox_q: queue.Queue[dict] = queue.Queue()

                def read_out():
                    for line in proc.stdout:
                        inbox_q.put(json.loads(line))

                reader = threading.Thread(target=read_out)
                reader.start()
                readers.append(reader)
                proc.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                        "protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "wake-test", "version": "1"},
                    },
                }) + "\n")
                proc.stdin.flush()
                assert inbox_q.get(timeout=5)["id"] == 1
                proc.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "method": "notifications/initialized", "params": {},
                }) + "\n")
                proc.stdin.flush()
                proc.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "id": 2, "method": "ping", "params": {},
                }) + "\n")
                proc.stdin.flush()
                assert inbox_q.get(timeout=5)["id"] == 2
                return inbox_q

            queues = {name: open_session(name) for name in ("main", "ui", "api")}

            # Send all ignored/rejected cases first, followed by accepted cases.
            _send_event(listener, "plain", text="just chatting in the channel")
            _send_event(listener, "claim-notice", bot="B2", text="Claimed FORGE-SLACK-1/WAKE by kirti")
            _send_event(listener, "wrong-channel", channel="C_OTHER", text="<@U1> wrong channel")
            _send_event(listener, "news-channel", channel="C_NEWS", text="forge-all release v2")
            _send_event(listener, "wrong-team", team="T_OTHER", text="<@U1> wrong workspace")
            _send_event(listener, "unknown-session", text="<@U1> nope: unknown session")
            _send_event(listener, "unconfigured-bot", bot="B_ROGUE", text="<@U1>\nFrom U2 ops\nbad bot")
            _send_event(listener, "mismatched-from", bot="B2", text="<@U1>\nFrom U1 ui\nspoofed")
            _send_event(listener, "missing-from", bot="B2", text="<@U1> missing from line")

            # Accepted cases:
            _send_event(listener, "bare-tag", text="<@U1> check main")
            _send_event(listener, "bare-tag", text="<@U1> repeated event")
            _send_event(listener, "bare-multiline", text="<@U1>\nNote: check multiline")
            _send_event(listener, "named-ui", text="<@U1> ui: check ui")
            _send_event(listener, "bot-to-ui", bot="B2", text="<@U1> ui:\nFrom U2 ops\nfrom bot")
            _send_event(listener, "all-human", text="forge-all everyone")
            _send_event(listener, "all-own-bot", bot="B1", text="forge-all\nFrom U1 ui\nskip ui only")
            _send_event(listener, "all-other-bot", bot="B2", text="forge-all\nFrom U2 ops\nwake all three")

            def take(name: str, count: int) -> list[dict]:
                return [queues[name].get(timeout=5)["params"] for _ in range(count)]

            main_msgs = take("main", 5)
            ui_msgs = take("ui", 4)
            api_msgs = take("api", 3)

            assert [m["meta"]["event_id"] for m in main_msgs] == [
                "bare-tag", "bare-multiline", "all-human", "all-own-bot", "all-other-bot",
            ]
            assert [m["meta"]["event_id"] for m in ui_msgs] == [
                "named-ui", "bot-to-ui", "all-human", "all-other-bot",
            ]
            assert ui_msgs[1]["meta"]["sender"] == "U2"
            assert ui_msgs[1]["meta"]["sender_session"] == "ops"
            assert [m["meta"]["event_id"] for m in api_msgs] == [
                "all-human", "all-own-bot", "all-other-bot",
            ]
            assert api_msgs[1]["meta"]["sender"] == "U1"
            assert api_msgs[1]["meta"]["sender_session"] == "ui"
        finally:
            for proc in channel_procs:
                if proc.stdin:
                    proc.stdin.close()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            for reader in readers:
                reader.join(timeout=5)
                assert not reader.is_alive()
            _stop_listener(listener, threads)


@pytest.mark.platform
def test_6_clean_uv_tool_install_exposes_forge_slack_help_and_manifest(tmp_path):
    if REAL_UV is None:
        pytest.skip("real uv is required to smoke-check the wheel through uv tool")
    wheel_dir = tmp_path / "dist"
    wheel_dir.mkdir()
    built = subprocess.run(
        [REAL_UV, "build", "--wheel", "--out-dir", str(wheel_dir)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    [wheel] = wheel_dir.glob("symphony_forge-*.whl")

    uv_cache = subprocess.check_output([REAL_UV, "cache", "dir"], text=True, timeout=30).strip()
    tool_dir = tmp_path / "uv-tools"
    bin_dir = tmp_path / "uv-bin"
    home = tmp_path / "home"
    home.mkdir()
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(tmp_path / "no-slack-config"),
        "UV_CACHE_DIR": uv_cache,
        "UV_TOOL_DIR": str(tool_dir),
        "UV_TOOL_BIN_DIR": str(bin_dir),
    }
    installed = subprocess.run(
        [REAL_UV, "tool", "install", "--python", sys.executable, str(wheel)],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    assert installed.returncode == 0, installed.stdout + installed.stderr

    forge_slack = bin_dir / ("forge-slack.exe" if os.name == "nt" else "forge-slack")
    assert forge_slack.is_file(), list(bin_dir.iterdir())
    help_run = subprocess.run(
        [str(forge_slack), "--help"],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert help_run.returncode == 0, help_run.stdout + help_run.stderr
    for expected in (
        "forge-slack", "manifest", "listen", "wait", "bind",
        "message.channels", "channels:history", "message.groups", "groups:history",
        "0600", "xapp-", "xoxb-",
    ):
        assert expected in help_run.stdout, expected

    manifest_run = subprocess.run(
        [str(forge_slack), "manifest"],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert manifest_run.returncode == 0, manifest_run.stdout + manifest_run.stderr
    manifest = json.loads(manifest_run.stdout)
    assert manifest["settings"]["socket_mode_enabled"] is True
    assert "message.channels" in manifest["settings"]["event_subscriptions"]["bot_events"]
    assert "channels:history" in manifest["oauth_config"]["scopes"]["bot"]
    assert "chat:write" in manifest["oauth_config"]["scopes"]["bot"]
