"""Prove Slack listener wake, re-arm buffering, Codex resume, addressing and wheel install."""
import json
import os
from pathlib import Path
import queue
import select
import signal
import socket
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

UUID_API = "0195a3c0-1234-7000-8000-000000000042"
UUID_UI = "0195a3c0-1234-7000-8000-000000000099"
UUID_OTHER = "0195a3c0-1234-7000-8000-000000000077"

FAKE_SOCKET_MODE = '''import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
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
slack_sdk.WebClient = _StubWebClient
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
    stderr_lock = threading.Lock()

    def read_stdout():
        for line in process.stdout:
            stdout_lines.put(line.rstrip("\n"))

    def read_stderr():
        for line in process.stderr:
            with stderr_lock:
                stderr_lines.append(line)

    out_thread = threading.Thread(target=read_stdout)
    err_thread = threading.Thread(target=read_stderr)
    out_thread.start()
    err_thread.start()
    threads = [out_thread, err_thread]
    try:
        assert stdout_lines.get(timeout=5) == "READY"
    except BaseException:
        _stop_listener(process, threads)
        raise
    return process, stdout_lines, stderr_lines, stderr_lock, threads


def _read_line(stream, timeout: float = 5.0) -> str:
    ready, _, _ = select.select([stream], [], [], timeout)
    assert ready, "timed out waiting for process output line"
    return stream.readline().strip()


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


def _open_channel(checkout: Path, env: dict, session: str, procs: list, readers: list,
                  *, replace: bool = False):
    cmd = [sys.executable, "-m", "forge.slack", "channel", session]
    if replace:
        cmd.append("--replace")
    proc = subprocess.Popen(
        cmd, cwd=checkout, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    procs.append(proc)
    inbox_q: queue.Queue[dict] = queue.Queue()
    err_q: queue.Queue[str] = queue.Queue()

    def read_out():
        for line in proc.stdout:
            inbox_q.put(json.loads(line))

    def read_err():
        for line in proc.stderr:
            err_q.put(line.rstrip("\n"))

    for target in (read_out, read_err):
        reader = threading.Thread(target=target)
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
    return proc, inbox_q, err_q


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
import json, re, stat, sys
from pathlib import Path

log_path = Path({json.dumps(str(codex_log))})
mode = Path({json.dumps(str(codex_mode))}).read_text(encoding="utf-8").strip()
args = sys.argv[1:]
thread = args[args.index("--thread") + 1]
prompt = args[args.index("--message") + 1]
match = re.search(r"in (\\S+\\.json)", prompt)
receipt_path = Path(match.group(1)) if match else None
receipt_mode = stat.S_IMODE(receipt_path.stat().st_mode) if receipt_path and receipt_path.is_file() else None
receipt_data = json.loads(receipt_path.read_text(encoding="utf-8")) if receipt_path and receipt_path.is_file() else None
entry = {{
    "args": args,
    "mode": mode,
    "receipt_path": str(receipt_path) if receipt_path else None,
    "receipt_mode": receipt_mode,
    "receipt": receipt_data,
}}
with log_path.open("a", encoding="utf-8") as handle:
    handle.write(json.dumps(entry) + "\\n")
if mode == "resume":
    print(f"Queued message for session {{thread}}")
    raise SystemExit(0)
if mode == "queued-only":
    print(f"Queued message for session {{thread}}")
    print(f"Warning: failed to resume session {{thread}}: local daemon unavailable", file=sys.stderr)
    raise SystemExit(0)
print("Error: failed to queue session message", file=sys.stderr)
raise SystemExit(1)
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

        listener, stdout_lines, stderr_lines, stderr_lock, threads = _start_listener(
            root, home, checkout, config_root, fake_modules, extra_path=fake_bin,
        )
        wait_procs = []
        channel_procs = []
        channel_readers = []
        raw_sockets = []

        def stderr_text() -> str:
            with stderr_lock:
                return "".join(stderr_lines)

        def codex_entries() -> list[dict]:
            if not codex_log.is_file():
                return []
            return [json.loads(line) for line in codex_log.read_text(encoding="utf-8").splitlines() if line]

        try:
            inboxes = list((config_root / "forge").rglob("*.sock"))
            assert len(inboxes) == 1
            assert stat.S_IMODE(inboxes[0].stat().st_mode) == 0o600
            assert stat.S_IMODE(inboxes[0].parent.stat().st_mode) == 0o700

            # 1. Start two open Claude sessions (ui and api); verify single inbox and sibling isolation.
            ui_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            api_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "api"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.extend((ui_wait, api_wait))

            assert _read_line(ui_wait.stderr) == "Waiting for Slack messages on session ui."
            assert _read_line(api_wait.stderr) == "Waiting for Slack messages on session api."

            duplicate = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert duplicate.returncode == 1
            assert "already waiting" in duplicate.stderr
            assert len(list((config_root / "forge").rglob("*.sock"))) == 1

            _send_event(listener, "wake-ui", text="<@U1> ui: check the button")
            ui_out, ui_err = ui_wait.communicate(timeout=5)
            assert ui_wait.returncode == 0, ui_err
            assert json.loads(ui_out)["event_id"] == "wake-ui"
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
            assert json.loads(ui_rearm.stdout)["event_id"] == "during-rearm"
            assert api_wait.poll() is None, "sibling session api must still stay idle"

            # 3. Fresh message arrives after a Slack Socket Mode reconnect.
            ui_after = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.append(ui_after)
            assert _read_line(ui_after.stderr) == "Waiting for Slack messages on session ui."
            listener.stdin.write(json.dumps({"type": "disconnect"}) + "\n")
            listener.stdin.flush()
            assert stdout_lines.get(timeout=5) == "RECONNECTED"
            _send_event(listener, "after-reconnect", text="<@U1> ui: after reconnect")
            after_out, after_err = ui_after.communicate(timeout=5)
            assert ui_after.returncode == 0, after_err
            assert json.loads(after_out)["event_id"] == "after-reconnect"
            assert api_wait.poll() is None

            # 4. Re-arm queue overflow reports the affected session on listener and re-arm stderr.
            main_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.append(main_wait)
            assert _read_line(main_wait.stderr) == "Waiting for Slack messages on session main."
            _send_event(listener, "main-prime", text="<@U1> prime main")
            prime_out, prime_err = main_wait.communicate(timeout=5)
            assert main_wait.returncode == 0, prime_err
            assert json.loads(prime_out)["event_id"] == "main-prime"

            for idx in range(65):
                _send_event(listener, f"ovf-{idx}", text=f"<@U1> overflow-secret-{idx}")
            _wait_until(
                lambda: "overflowed for session main" in stderr_text(),
                message="re-arm queue overflow was not reported on listener stderr",
            )
            assert "overflow-secret-" not in stderr_text()
            main_rearm = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert main_rearm.returncode == 0, main_rearm.stderr
            assert json.loads(main_rearm.stdout)["event_id"] == "ovf-1"
            assert "1 earlier Slack message(s) were dropped while session main was re-arming" in main_rearm.stderr

            # 5. Preserve pending receipts across a deliberate Claude -> Codex handoff and refuse conflicts.
            # ui is currently in _rearming after after-reconnect.
            _send_event(listener, "handoff-pending", text="<@U1> ui: keep-this-receipt")
            _wait_until(
                lambda: "env-handoff-pending" in acks.read_text(encoding="utf-8"),
                message="handoff-pending was not acknowledged",
            )
            conflict_bind = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "ui", "--thread", UUID_UI],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert conflict_bind.returncode == 1
            assert "--replace" in conflict_bind.stderr

            # If saving the bindings file fails, pending receipts and re-arm state must survive retry.
            bindings_path = inboxes[0].with_name(f"bindings-{inboxes[0].stem}.json")
            bindings_path.mkdir()
            try:
                failed_save = subprocess.run(
                    [sys.executable, "-m", "forge.slack", "bind", "ui", "--thread", UUID_UI, "--replace"],
                    cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
                )
                assert failed_save.returncode == 1
                assert "Pending messages were kept" in failed_save.stderr
            finally:
                bindings_path.rmdir()

            replaced_bind = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "ui", "--thread", UUID_UI, "--replace"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert replaced_bind.returncode == 0, replaced_bind.stderr
            entries = codex_entries()
            assert len(entries) == 1
            assert entries[0]["receipt"]["event_id"] == "handoff-pending"
            assert "keep-this-receipt" not in " ".join(entries[0]["args"])

            # Conflicting second Codex thread and conflicting Claude wait are refused without --replace.
            conflict_codex = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "ui", "--thread", UUID_OTHER],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert conflict_codex.returncode == 1
            assert "--replace" in conflict_codex.stderr

            conflict_wait = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert conflict_wait.returncode == 1
            assert "--replace" in conflict_wait.stderr

            # Stop api's Claude wait cleanly (no delivery, so api becomes free) and take ui back via --replace.
            api_wait.terminate()
            api_wait.wait(timeout=5)
            conflict_chan = subprocess.run(
                [sys.executable, "-m", "forge.slack", "channel", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert conflict_chan.returncode == 1
            assert "--replace" in conflict_chan.stderr
            # Reverse handoff also keeps the existing Codex binding if updating the bindings file fails.
            saved_bindings = bindings_path.read_bytes()
            bindings_path.unlink()
            bindings_path.mkdir()
            try:
                failed_reverse = subprocess.run(
                    [sys.executable, "-m", "forge.slack", "channel", "ui", "--replace"],
                    cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
                )
                assert failed_reverse.returncode == 1
                assert "existing binding and pending messages were kept" in failed_reverse.stderr
            finally:
                bindings_path.rmdir()
                bindings_path.write_bytes(saved_bindings)
                bindings_path.chmod(0o600)
            still_bound = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert still_bound.returncode == 1
            assert "bound to a Codex thread" in still_bound.stderr
            _, ui_q, ui_err_q = _open_channel(
                checkout, client_env, "ui", channel_procs, channel_readers, replace=True,
            )

            # 6. Codex bind requires a real UUID (refuses missing ID and session names),
            # keeps message contents out of argv via 0600 handoff file, and distinguishes
            # resumed vs queued-but-not-resumed vs failed with happens-before barriers.
            no_thread_env = {k: v for k, v in client_env.items() if k != "CODEX_THREAD_ID"}
            missing_thread = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "api"],
                cwd=checkout, env=no_thread_env, capture_output=True, text=True, timeout=5,
            )
            assert missing_thread.returncode == 1
            assert "CODEX_THREAD_ID" in missing_thread.stderr

            for bad_thread in ("api", "thread-api-42"):
                bad_bind = subprocess.run(
                    [sys.executable, "-m", "forge.slack", "bind", "api", "--thread", bad_thread],
                    cwd=checkout, env=no_thread_env, capture_output=True, text=True, timeout=5,
                )
                assert bad_bind.returncode == 1
                assert "UUID" in bad_bind.stderr

            bound = subprocess.run(
                [sys.executable, "-m", "forge.slack", "bind", "api"],
                cwd=checkout, env={**no_thread_env, "CODEX_THREAD_ID": UUID_API},
                capture_output=True, text=True, timeout=5,
            )
            assert bound.returncode == 0, bound.stderr

            warnings_before_codex = stderr_text()
            _send_event(listener, "codex-ok", text="<@U1> api: private-resume-body")
            _send_event(listener, "barrier-1", text="<@U1> ui: barrier-1")
            assert ui_q.get(timeout=5)["params"]["meta"]["event_id"] == "barrier-1"

            entries = codex_entries()
            assert len(entries) == 2  # handoff-pending + codex-ok
            ok_entry = entries[1]
            assert ok_entry["args"][:4] == ["queue", "--thread", UUID_API, "--message"]
            assert "--resume" in ok_entry["args"]
            assert "private-resume-body" not in " ".join(ok_entry["args"])
            assert "U2" not in " ".join(ok_entry["args"])
            assert ok_entry["receipt_mode"] == 0o600
            assert ok_entry["receipt"]["event_id"] == "codex-ok"
            assert ok_entry["receipt"]["text"] == "<@U1> api: private-resume-body"
            assert stderr_text() == warnings_before_codex, "resumed Codex delivery must not warn"

            # Queued-but-not-resumed (exit 0 + warning on stderr) counts as not delivered
            # and explains how to recover without resending or leaking message text.
            codex_mode.write_text("queued-only", encoding="utf-8")
            _send_event(listener, "codex-unresumed", text="<@U1> api: secret-unresumed-body")
            _send_event(listener, "barrier-2", text="<@U1> ui: barrier-2")
            assert ui_q.get(timeout=5)["params"]["meta"]["event_id"] == "barrier-2"

            entries = codex_entries()
            assert len(entries) == 3
            unresumed_entry = entries[2]
            assert unresumed_entry["receipt"]["event_id"] == "codex-unresumed"
            assert "secret-unresumed-body" not in " ".join(unresumed_entry["args"])
            assert Path(unresumed_entry["receipt_path"]).is_file(), "queued receipt file stays for resume"
            _wait_until(
                lambda: "did not resume" in stderr_text()[len(warnings_before_codex):],
                message="unresumed Codex warning was not reported on listener stderr",
            )
            delta_err = stderr_text()[len(warnings_before_codex):]
            assert "did not resume" in delta_err
            assert f"codex resume {UUID_API}" in delta_err
            assert "instead of resending" in delta_err
            assert "secret-unresumed-body" not in delta_err
            assert "xapp-test-secret" not in delta_err
            assert "xoxb-test-secret" not in delta_err

            # Hard queue failure (exit 1) removes the temp receipt file and logs a distinct failure.
            warnings_before_fail = stderr_text()
            codex_mode.write_text("fail", encoding="utf-8")
            _send_event(listener, "codex-fail", text="<@U1> api: secret-fail-body")
            _send_event(listener, "barrier-3", text="<@U1> ui: barrier-3")
            assert ui_q.get(timeout=5)["params"]["meta"]["event_id"] == "barrier-3"

            entries = codex_entries()
            assert len(entries) == 4
            fail_entry = entries[3]
            assert fail_entry["receipt"]["event_id"] == "codex-fail"
            assert not Path(fail_entry["receipt_path"]).exists(), "failed queue must remove temp receipt"
            _wait_until(
                lambda: "could not be delivered to session api" in stderr_text()[len(warnings_before_fail):],
                message="failed Codex delivery warning was not reported on listener stderr",
            )
            fail_delta = stderr_text()[len(warnings_before_fail):]
            assert "could not be delivered to session api" in fail_delta
            assert "secret-fail-body" not in fail_delta

            # 7. Listener restart: Claude channel reconnects automatically, persisted Codex
            # binding stays reachable, unregistered sessions log a warning, and blocked wait exits clearly.
            codex_mode.write_text("resume", encoding="utf-8")
            _stop_listener(listener, threads)
            listener = None
            threads = []
            # ui_takeover (channel) notices disconnect immediately.
            disconnected_line = ui_err_q.get(timeout=5)
            assert "disconnected" in disconnected_line.lower()

            # Start replacement listener #2 on the same config_root.
            listener, stdout_lines, stderr_lines, stderr_lock, threads = _start_listener(
                root, home, checkout, config_root, fake_modules, extra_path=fake_bin,
            )
            reconnected_line = ui_err_q.get(timeout=5)
            assert "Reconnected Slack session ui." in reconnected_line

            # Persisted Codex binding for api still works without re-running bind!
            _send_event(listener, "after-restart-codex", text="<@U1> api: survived-restart")
            _send_event(listener, "after-restart-ui", text="<@U1> ui: survived-restart-ui")
            assert ui_q.get(timeout=5)["params"]["meta"]["event_id"] == "after-restart-ui"
            entries = codex_entries()
            assert len(entries) == 5
            assert entries[4]["receipt"]["event_id"] == "after-restart-codex"

            # Unarmed session main logs a clear warning instead of disappearing silently.
            _send_event(listener, "unarmed-main", text="<@U1> nobody-listening")
            _send_event(listener, "barrier-unarmed", text="<@U1> ui: barrier-unarmed")
            assert ui_q.get(timeout=5)["params"]["meta"]["event_id"] == "barrier-unarmed"
            _wait_until(
                lambda: "no coordinator is armed or bound" in stderr_text(),
                message="unarmed session warning was not reported on listener stderr",
            )
            assert "nobody-listening" not in stderr_text()

            # 8. Stalled Claude channel on main cannot block delivery to healthy session ui.
            [inbox_sock] = list((config_root / "forge").rglob("*.sock"))

            def main_status() -> dict:
                probe = socket.socket(socket.AF_UNIX)
                try:
                    probe.settimeout(5.0)
                    probe.connect(str(inbox_sock))
                    probe.sendall(json.dumps({"action": "status"}).encode() + b"\n")
                    with probe.makefile("rb") as stream:
                        reply = json.loads(stream.readline())
                finally:
                    probe.close()
                return next(s for s in reply["sessions"] if s["session"] == "main")

            stalled = socket.socket(socket.AF_UNIX)
            raw_sockets.append(stalled)
            stalled.connect(str(inbox_sock))
            stalled.sendall(json.dumps({
                "action": "channel", "channel": "C1", "session": "main",
                "checkout": str(checkout.resolve()),
            }).encode() + b"\n")
            _wait_until(
                lambda: main_status()["mode"] == "channel",
                message="stalled channel did not arm session main",
            )
            # Intentionally NEVER read from `stalled` while flooding main with >64 messages.
            for idx in range(90):
                _send_event(listener, f"flood-{idx}", text=f"<@U1> flood-payload-{idx}")
            _send_event(listener, "healthy-after-flood", text="<@U1> ui: still responsive")
            assert ui_q.get(timeout=5)["params"]["meta"]["event_id"] == "healthy-after-flood"

            # Verify a blocked Claude wait exits with explicit restart/re-arm guidance when listener stops.
            stalled.close()
            raw_sockets.remove(stalled)
            # Wait until listener drops stalled main channel, and drain any flood messages
            # buffered if the stalled channel overflowed its outbox and disconnected mid-flood.
            _wait_until(
                lambda: main_status()["mode"] != "channel",
                message="listener did not drop stalled channel for session main",
            )
            if main_status()["queued"]:
                drain = socket.socket(socket.AF_UNIX)
                try:
                    drain.settimeout(5.0)
                    drain.connect(str(inbox_sock))
                    drain.sendall(json.dumps({
                        "action": "channel", "channel": "C1", "session": "main",
                        "checkout": str(checkout.resolve()),
                    }).encode() + b"\n")
                    with drain.makefile("rb") as stream:
                        assert json.loads(stream.readline())["ok"] is True
                finally:
                    drain.close()
                _wait_until(
                    lambda: main_status()["mode"] == "unarmed" and main_status()["queued"] == 0,
                    message="buffered flood messages on session main were not drained",
                )

            blocked_wait = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            wait_procs.append(blocked_wait)
            assert _read_line(blocked_wait.stderr) == "Waiting for Slack messages on session main."
            _wait_until(
                lambda: main_status()["mode"] == "wait",
                message="main wait did not arm before listener stop",
            )

            # Contract changed from exiting immediately on listener stop: a wait client now stays
            # alive waiting to reconnect after an unexpected stop or upgrade restart, and exits
            # loudly only when a manual stop (listener.stopped) is recorded.
            _stop_listener(listener, threads)
            listener = None
            threads = []
            assert _read_line(blocked_wait.stderr) == (
                "Slack listener disconnected; waiting to reconnect session main."
            )
            assert blocked_wait.poll() is None
            stop_marker = config_root / "forge" / "slack" / "listener.stopped"
            stop_marker.write_text("stopped\n", encoding="utf-8")
            _, stop_err = blocked_wait.communicate(timeout=5)
            assert blocked_wait.returncode == 1
            assert "manually stopped" in stop_err
        finally:
            for sock in raw_sockets:
                try:
                    sock.close()
                except OSError:
                    pass
            for proc in wait_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)
            for proc in channel_procs:
                if proc.stdin:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            for reader in channel_readers:
                reader.join(timeout=5)
                assert not reader.is_alive()
            if listener is not None:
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

        listener, _, _, _, threads = _start_listener(root, home, checkout, config_root, fake_modules)
        channel_procs = []
        readers = []
        try:
            queues = {}
            for name in ("main", "ui", "api"):
                _, inbox_q, _ = _open_channel(checkout, client_env, name, channel_procs, readers)
                queues[name] = inbox_q

            # Send all ignored/rejected cases first, followed by accepted cases.
            _send_event(listener, "plain", text="just chatting in the channel")
            _send_event(listener, "claim-notice", bot="B2", text="Claimed FORGE-SLACK-1/WAKE by kirti")
            _send_event(listener, "wrong-channel", channel="C_OTHER", text="<@U1> wrong channel")
            _send_event(listener, "news-channel", channel="C_NEWS", text="forge-all release v2")
            _send_event(listener, "wrong-team", team="T_OTHER", text="<@U1> wrong workspace")
            _send_event(listener, "unknown-session", text="<@U1> nope: unknown session")
            _send_event(listener, "unconfigured-bot", bot="B_ROGUE", text="<@U1>\nFrom U2 ops\nbad bot")
            _send_event(listener, "mismatched-from", bot="B2", text="<@U1>\nFrom U1 ui\nspoofed")
            _send_event(listener, "self-missing-from", bot="B1", text="<@U1> self inline without from")

            # Accepted cases:
            # Old contract: authorized bot posts mentioning <@U1> without a From envelope were dropped.
            # New contract: authorized [bots] posts mentioning <@U1> inline without --to wake main
            # (while self-posts without addressing another local session remain ignored).
            _send_event(listener, "missing-from", bot="B2", text="<@U1> missing from line")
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

            main_msgs = take("main", 6)
            ui_msgs = take("ui", 4)
            api_msgs = take("api", 3)

            assert [m["meta"]["event_id"] for m in main_msgs] == [
                "missing-from", "bare-tag", "bare-multiline", "all-human", "all-own-bot", "all-other-bot",
            ]
            assert main_msgs[0]["meta"]["sender"] == "U2"
            assert "sender_session" not in main_msgs[0]["meta"]
            assert main_msgs[0]["content"] == "<@U1> missing from line"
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
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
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
        "forge-slack", "manifest", "listen", "wait", "bind", "--replace",
        "message.channels", "channels:history", "message.groups", "groups:history",
        "0600", "xapp-", "xoxb-", "codex resume",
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
