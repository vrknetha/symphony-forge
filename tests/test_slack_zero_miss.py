"""Prove zero-miss Slack delivery: mid-message mentions, unarmed buffering, and history catch-up."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import stat
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from test_slack_wake import SOURCE, _read_line, _stop_listener, _wait_until

STORY = "FIX-SLACK-ZERO-MISS-DELIVERY"

FAKE_ZERO_MISS_SDK = '''
import json as _json
import os as _os
from pathlib import Path as _Path
import sys as _sys
import threading as _threading
import time as _time
from types import SimpleNamespace as _SimpleNamespace
import slack_sdk as _slack_sdk
import slack_sdk.socket_mode as _socket_mode


class _ZeroMissWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self, **kwargs):
        bot_uid = _os.environ.get("FORGE_TEST_BOT_USER_ID", "UBOT1")
        return {"ok": True, "user_id": bot_uid, "bot_id": "B1", "team_id": "T1"}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        log_env = _os.environ.get("FORGE_TEST_REACTIONS")
        if log_env:
            with _Path(log_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({
                    "op": "add", "token": self.token, "channel": channel,
                    "timestamp": timestamp, "name": name,
                }) + "\\n")
        return {"ok": True}

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        log_env = _os.environ.get("FORGE_TEST_REACTIONS")
        if log_env:
            with _Path(log_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({
                    "op": "remove", "token": self.token, "channel": channel,
                    "timestamp": timestamp, "name": name,
                }) + "\\n")
        return {"ok": True}

    def conversations_history(self, *, channel, oldest=None, latest=None, inclusive=None, limit=100, cursor=None, **kwargs):
        calls_env = _os.environ.get("FORGE_TEST_HISTORY_CALLS")
        if calls_env:
            with _Path(calls_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({
                    "channel": channel, "oldest": oldest, "latest": latest,
                    "inclusive": inclusive, "limit": limit, "cursor": cursor,
                }) + "\\n")
        result = {"ok": True, "messages": []}
        hist_env = _os.environ.get("FORGE_TEST_HISTORY_FILE")
        if hist_env and _Path(hist_env).exists():
            data = _json.loads(_Path(hist_env).read_text(encoding="utf-8"))
            spec = data.get(channel, [])
            if isinstance(spec, dict):
                if "error" in spec:
                    result = {"ok": False, "error": spec["error"]}
                else:
                    pages = spec.get("pages")
                    if isinstance(pages, dict):
                        key = cursor if cursor else (f"latest:{latest}" if latest else "")
                        page = pages.get(key, {"messages": []})
                        result = {"ok": True, **page}
            elif isinstance(spec, list):
                result = {"ok": True, "messages": list(spec)}
        hold_ch = _os.environ.get("FORGE_TEST_HISTORY_HOLD_CHANNEL")
        hold_active = _os.environ.get("FORGE_TEST_HISTORY_HOLD_ACTIVE")
        hold_ready = _os.environ.get("FORGE_TEST_HISTORY_HOLD_READY")
        hold_release = _os.environ.get("FORGE_TEST_HISTORY_HOLD_RELEASE")
        if (hold_ch == channel and hold_active and hold_ready and hold_release
                and _Path(hold_active).exists()):
            _Path(hold_ready).write_text("holding", encoding="utf-8")
            deadline = _time.monotonic() + 10.0
            while not _Path(hold_release).exists() and _time.monotonic() < deadline:
                _time.sleep(0.02)
        return result


class _ZeroMissSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=False):
        assert auto_reconnect_enabled is True
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self.message_listeners = []
        self.on_close_listeners = []
        self._session_seq = 0
        self._connected = False
        self._ack_path = _Path(_os.environ["FORGE_TEST_ACKS"])

    def is_connected(self):
        return self._connected

    def session_id(self):
        return f"sess-{self._session_seq}" if self._session_seq else None

    def connect(self):
        self._session_seq += 1
        self._connected = True
        print("READY", flush=True)
        _threading.Thread(target=self._read_commands, daemon=True).start()

    def _read_commands(self):
        for line in _sys.stdin:
            if not line.strip():
                continue
            item = _json.loads(line)
            kind = item.get("type")
            if kind == "reconnect":
                for listener in list(self.on_close_listeners):
                    listener(1006, "reconnect")
                self._session_seq += 1
                self._connected = True
                hello = {"type": "hello", "num_connections": 1}
                def _run_hello(h=hello, sid=self.session_id()):
                    for listener in list(self.message_listeners):
                        listener(self, h, _json.dumps(h))
                    print(f"RECONNECTED {sid}", flush=True)
                _threading.Thread(target=_run_hello, daemon=True).start()
                continue
            if kind == "same_hello":
                hello = {"type": "hello", "num_connections": 1}
                for listener in list(self.message_listeners):
                    listener(self, hello, _json.dumps(hello))
                print("SAME_HELLO", flush=True)
                continue
            req = _SimpleNamespace(
                type="events_api",
                envelope_id=item["envelope_id"],
                payload=item["payload"],
            )
            self.socket_mode_request_listeners[0](self, req)

    def send_socket_mode_response(self, response):
        with self._ack_path.open("a", encoding="utf-8") as handle:
            handle.write(response.envelope_id + "\\n")

    def close(self):
        self._connected = False


_socket_mode.SocketModeClient = _ZeroMissSocketModeClient
_slack_sdk.WebClient = _ZeroMissWebClient
'''


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=Test", "-c",
         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
        check=True,
    )
    return path.resolve()


def _write_cfg(
    cfg_root: Path,
    projects: list[tuple[Path, str, list[str], bool]],
    *,
    user_id: str = "U1",
    bot_user_id: str = "UBOT1",
    app_token: str = "xapp-zm",
    bot_token: str = "xoxb-zm",
) -> Path:
    forge_dir = cfg_root / "forge"
    forge_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    lines = [
        f"app_token = {json.dumps(app_token)}",
        f"bot_token = {json.dumps(bot_token)}",
        'team_id = "T1"',
        f"user_id = {json.dumps(user_id)}",
        f"bot_user_id = {json.dumps(bot_user_id)}",
        "",
        "[bots]",
        'B1 = "U1"',
        'B2 = "U2"',
        "",
        "[people]",
        'ravi = "U1"',
        'sakshi = "U2"',
        'alex = "U3"',
        "",
    ]
    for repo_path, channel, sessions, is_main in projects:
        lines.extend([
            f"[projects.{json.dumps(str(repo_path))}]",
            f"channel = {json.dumps(channel)}",
            f"sessions = {json.dumps(sessions)}",
            f"main = {'true' if is_main else 'false'}",
            "",
        ])
    cfg_path = forge_dir / "slack.toml"
    cfg_path.write_text("\n".join(lines), encoding="utf-8")
    cfg_path.chmod(0o600)
    return cfg_path


def _start_zm_listener(
    root: Path,
    label: str,
    home: Path,
    checkout: Path,
    cfg_root: Path,
    fake_modules: Path,
    *,
    reactions_log: Path | None = None,
    history_file: Path | None = None,
    history_calls: Path | None = None,
    bot_user_id: str = "UBOT1",
    extra_env: dict[str, str] | None = None,
):
    ack_path = root / f"acks-{label}.log"
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(cfg_root),
        "PYTHONPATH": os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        "FORGE_TEST_ACKS": str(ack_path),
        "FORGE_TEST_BOT_USER_ID": bot_user_id,
    }
    if reactions_log is not None:
        env["FORGE_TEST_REACTIONS"] = str(reactions_log)
    if history_file is not None:
        env["FORGE_TEST_HISTORY_FILE"] = str(history_file)
    if history_calls is not None:
        env["FORGE_TEST_HISTORY_CALLS"] = str(history_calls)
    if extra_env:
        env.update(extra_env)
    proc = subprocess.Popen(
        [sys.executable, "-m", "forge.slack", "listen"],
        cwd=checkout, env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    stdout_q: queue.Queue[str] = queue.Queue()
    stderr_lines: list[str] = []
    stderr_lock = threading.Lock()

    def _read_out():
        assert proc.stdout is not None
        for line in proc.stdout:
            stdout_q.put(line.rstrip("\n"))

    def _read_err():
        assert proc.stderr is not None
        for line in proc.stderr:
            with stderr_lock:
                stderr_lines.append(line)

    out_t = threading.Thread(target=_read_out)
    err_t = threading.Thread(target=_read_err)
    out_t.start()
    err_t.start()
    threads = [out_t, err_t]
    try:
        assert stdout_q.get(timeout=5) == "READY"
    except BaseException:
        _stop_listener(proc, threads)
        raise
    return proc, ack_path, stdout_q, stderr_lines, stderr_lock, threads


def _send_human(proc, event_id: str, *, text: str, ts: str, user: str = "U2",
                channel: str = "C1", thread_ts: str | None = None) -> None:
    ev: dict[str, object] = {
        "type": "message", "channel": channel, "user": user, "text": text, "ts": ts,
    }
    if thread_ts is not None:
        ev["thread_ts"] = thread_ts
    payload = {"team_id": "T1", "event_id": event_id, "event": ev}
    assert proc.stdin is not None
    proc.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
    proc.stdin.flush()


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_1_mid_message_mentions_wake_main_while_preserving_precedence():
    with tempfile.TemporaryDirectory(prefix="szm1-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = _init_repo(root / "project")
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_ZERO_MISS_SDK, encoding="utf-8")
        reactions_log = root / "reactions.jsonl"

        primary_cfg = root / "cfg-primary"
        secondary_cfg = root / "cfg-secondary"
        _write_cfg(
            primary_cfg, [(checkout, "C1", ["main", "ui"], True)],
            user_id="U1", bot_user_id="UBOT1", bot_token="xoxb-prim",
        )
        _write_cfg(
            secondary_cfg, [(checkout, "C1", ["vm-main"], False)],
            user_id="U1", bot_user_id="UBOT2", bot_token="xoxb-sec",
        )

        def client_env(cfg_root: Path) -> dict[str, str]:
            return {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(cfg_root),
                "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
            }

        waiters: list[subprocess.Popen] = []

        def arm_wait(cfg_root: Path, session: str) -> subprocess.Popen:
            proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", session],
                cwd=checkout, env=client_env(cfg_root),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(proc)
            assert _read_line(proc.stderr) == f"Waiting for Slack messages on session {session}."
            return proc

        prim, _ack_prim, _, _, _, prim_threads = _start_zm_listener(
            root, "prim", home, checkout, primary_cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT1",
        )
        sec, _ack_sec, _, _, _, sec_threads = _start_zm_listener(
            root, "sec", home, checkout, secondary_cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT2",
        )
        try:
            main_w = arm_wait(primary_cfg, "main")
            ui_w = arm_wait(primary_cfg, "ui")
            sec_w = arm_wait(secondary_cfg, "vm-main")

            # 1. Mid-message <@U1> from listed human U2 wakes main only; secondary (main=false) ignores it,
            #    proven by sending a subsequent explicit vm-main barrier and checking it is sec_w's first receipt.
            ts_mid_user = "1700001001.000100"
            for proc in (prim, sec):
                _send_human(proc, "mid-user", text="Hey team, <@U1> please check the build", ts=ts_mid_user, user="U2")
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "mid-user"
            _send_human(sec, "sec-barrier", text="<@U1> vm-main: barrier", ts="1700001001.000200", user="U2")
            sec_out, sec_err = sec_w.communicate(timeout=5)
            assert sec_w.returncode == 0, sec_err
            assert json.loads(sec_out)["event_id"] == "sec-barrier"
            _wait_until(lambda: any(
                r["timestamp"] == ts_mid_user and r["name"] == "eyes" and r["token"] == "xoxb-prim"
                for r in _read_jsonl(reactions_log)
            ))

            # 2. Mid-message <@UBOT1> from [people] human U3 wakes main; unlisted stranger is ignored.
            main_w = arm_wait(primary_cfg, "main")
            _send_human(prim, "mid-stranger", text="Hey <@U1> stranger ping", ts="1700001002.000100", user="U_STRANGER")
            ts_mid_bot = "1700001003.000100"
            _send_human(prim, "mid-bot", text="Looping in <@UBOT1> on this deploy", ts=ts_mid_bot, user="U3")
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "mid-bot"

            # 3. Precedence: leading <@U1> ui: routes to ui (first receipt on ui_w, proving mid-user/mid-bot
            #    did not wake ui) and tracks thread to ui; unaddressed follow-up with mid-message <@U1> stays on ui.
            main_w = arm_wait(primary_cfg, "main")
            t_ui = "1700001004.000100"
            _send_human(prim, "lead-ui", text="<@U1> ui: check spacing with <@U1>", ts=t_ui, user="U2")
            out_ui, err_ui = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err_ui
            assert json.loads(out_ui)["event_id"] == "lead-ui"

            ui_w = arm_wait(primary_cfg, "ui")
            _send_human(
                prim, "follow-ui-mid",
                text="thanks, also cc <@U1> on the screenshot",
                ts="1700001004.000200", user="U2", thread_ts=t_ui,
            )
            out_follow, err_follow = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err_follow
            follow_receipt = json.loads(out_follow)
            assert follow_receipt["event_id"] == "follow-ui-mid"
            assert follow_receipt["via"] == "thread_follow"

            # 4. Precedence: leading handoff to <@U2> without mentioning our user or bot ID clears
            #    thread tracking and does NOT wake main (neither on the handoff nor on a subsequent
            #    untagged reply), proven by a subsequent explicit wake arriving as main_w's first receipt.
            #    (Updated contract: when <@U1> or <@UBOT1> IS mentioned later after <@U2>, it now wakes main.)
            t_ho = "1700001005.000100"
            _send_human(prim, "ho-init", text="<@U1> start thread", ts=t_ho, user="U3")
            assert json.loads(main_w.communicate(timeout=5)[0])["event_id"] == "ho-init"

            main_w = arm_wait(primary_cfg, "main")
            _send_human(
                prim, "ho-to-u2",
                text="<@U2> can you take over from here?",
                ts="1700001005.000200", user="U3", thread_ts=t_ho,
            )
            _send_human(
                prim, "ho-after-untagged",
                text="here are the logs for you",
                ts="1700001005.000300", user="U3", thread_ts=t_ho,
            )
            _send_human(
                prim, "ho-barrier",
                text="<@U1> barrier after handoff",
                ts="1700001005.000400", user="U3",
            )
            ho_out, ho_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, ho_err
            assert json.loads(ho_out)["event_id"] == "ho-barrier"
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            _stop_listener(prim, prim_threads)
            _stop_listener(sec, sec_threads)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_2_unarmed_session_wakes_buffer_and_drain_on_wait_and_channel():
    with tempfile.TemporaryDirectory(prefix="szm2-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        checkout = _init_repo(root / "project")
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_ZERO_MISS_SDK, encoding="utf-8")
        reactions_log = root / "reactions.jsonl"
        cfg_root = root / "cfg"
        _write_cfg(cfg_root, [(checkout, "C1", ["main", "ui", "api"], True)])

        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }

        listener, _ack_path, _, stderr_lines, stderr_lock, threads = _start_zm_listener(
            root, "buf", home, checkout, cfg_root, fake_modules, reactions_log=reactions_log,
        )
        channel_procs: list[subprocess.Popen] = []
        channel_readers: list[threading.Thread] = []
        waiters: list[subprocess.Popen] = []

        def stderr_text() -> str:
            with stderr_lock:
                return "".join(stderr_lines)

        def reactions_for(ts: str) -> list[str]:
            return [r["name"] for r in _read_jsonl(reactions_log) if r["timestamp"] == ts]

        try:
            # 1. Unarmed message to main logs warning, adds :warning: immediately, buffers,
            #    and drains immediately on forge-slack wait main adding :eyes:.
            ts_main = "1700002001.000100"
            _send_human(listener, "unarmed-main-1", text="Hey <@U1> before wait", ts=ts_main, user="U2")
            _wait_until(lambda: "no coordinator is armed or bound" in stderr_text())
            _wait_until(lambda: reactions_for(ts_main) == ["warning"])

            status = subprocess.run(
                [sys.executable, "-m", "forge.slack", "status", "--json"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert status.returncode == 0, status.stderr
            main_st = next(s for s in json.loads(status.stdout)["sessions"] if s["session"] == "main")
            assert main_st["mode"] == "unarmed"
            assert main_st["queued"] == 1

            drained_wait = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert drained_wait.returncode == 0, drained_wait.stderr
            assert json.loads(drained_wait.stdout)["event_id"] == "unarmed-main-1"
            _wait_until(lambda: reactions_for(ts_main) == ["warning", "eyes"])

            # 2. Unarmed messages to ui drain in order when forge-slack channel ui connects, adding :eyes:.
            ts_ui_1, ts_ui_2 = "1700002002.000100", "1700002002.000200"
            _send_human(listener, "unarmed-ui-1", text="<@U1> ui: first queued", ts=ts_ui_1, user="U2")
            _send_human(listener, "unarmed-ui-2", text="<@U1> ui: second queued", ts=ts_ui_2, user="U2")
            _wait_until(lambda: reactions_for(ts_ui_1) == ["warning"] and reactions_for(ts_ui_2) == ["warning"])

            chan_proc = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "channel", "ui"],
                cwd=checkout, env=client_env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            channel_procs.append(chan_proc)
            ui_q: queue.Queue[dict] = queue.Queue()

            def _read_chan_out():
                assert chan_proc.stdout is not None
                for line in chan_proc.stdout:
                    if line.strip():
                        ui_q.put(json.loads(line))

            reader = threading.Thread(target=_read_chan_out)
            reader.start()
            channel_readers.append(reader)
            assert chan_proc.stdin is not None
            chan_proc.stdin.write(json.dumps({
                "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "zm-test", "version": "1"},
                },
            }) + "\n")
            chan_proc.stdin.write(json.dumps({
                "jsonrpc": "2.0", "method": "notifications/initialized", "params": {},
            }) + "\n")
            chan_proc.stdin.flush()
            received: list[dict] = []
            while len(received) < 2:
                msg = ui_q.get(timeout=5)
                if msg.get("id") == 1:
                    continue
                received.append(msg)
            assert received[0]["params"]["meta"]["event_id"] == "unarmed-ui-1"
            assert received[1]["params"]["meta"]["event_id"] == "unarmed-ui-2"
            _wait_until(lambda: reactions_for(ts_ui_1) == ["warning", "eyes"])
            _wait_until(lambda: reactions_for(ts_ui_2) == ["warning", "eyes"])

            # 3. Bounded queue limit (64) while unarmed on api drops the oldest and reports dropped_before.
            for idx in range(65):
                _send_human(
                    listener, f"unarmed-ovf-{idx}",
                    text=f"<@U1> api: item {idx}",
                    ts=f"1700002003.{idx + 1:06d}", user="U2",
                )
            _wait_until(lambda: "overflowed for session api" in stderr_text())
            drained_api = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "api"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert drained_api.returncode == 0, drained_api.stderr
            assert json.loads(drained_api.stdout)["event_id"] == "unarmed-ovf-1"
            assert "1 earlier Slack message(s) were dropped" in drained_api.stderr

            # 4. Undelivered buffered wakes survive listener restart without duplicating already-delivered wakes.
            chan_proc.stdin.close()
            chan_proc.wait(timeout=5)
            channel_procs.remove(chan_proc)
            reader.join(timeout=5)
            channel_readers.remove(reader)
            _stop_listener(listener, threads)
            listener = None

            listener, _, _, _, _, threads = _start_zm_listener(
                root, "buf-restart-1", home, checkout, cfg_root, fake_modules, reactions_log=reactions_log,
            )
            ui_w = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(ui_w)
            assert _read_line(ui_w.stderr) == "Waiting for Slack messages on session ui."

            ts_pending = "1700002010.000100"
            ts_delivered = "1700002011.000100"
            _send_human(listener, "buf-survives-restart", text="<@U1> buffered before restart", ts=ts_pending, user="U2")
            _send_human(listener, "ui-delivered-before-restart", text="<@U1> ui: already delivered", ts=ts_delivered, user="U2")
            ui_out, ui_err = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, ui_err
            assert json.loads(ui_out)["event_id"] == "ui-delivered-before-restart"
            _wait_until(lambda: reactions_for(ts_pending) == ["warning"])
            cursor_path = cfg_root / "forge" / "slack" / "cursor-U1.json"
            _wait_until(
                lambda: cursor_path.exists()
                and json.loads(cursor_path.read_text(encoding="utf-8")).get("C1") == ts_delivered
            )

            # Restart listener before main connects: main drains ts_pending (adding :eyes:),
            # while ui does NOT receive a duplicate of ts_delivered.
            _stop_listener(listener, threads)
            listener = None
            listener, _, _, _, _, threads = _start_zm_listener(
                root, "buf-restart-2", home, checkout, cfg_root, fake_modules, reactions_log=reactions_log,
            )
            after_restart_main = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=checkout, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert after_restart_main.returncode == 0, after_restart_main.stderr
            assert json.loads(after_restart_main.stdout)["event_id"] == "buf-survives-restart"
            _wait_until(lambda: reactions_for(ts_pending) == ["warning", "eyes"])

            ui_w2 = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ui"],
                cwd=checkout, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(ui_w2)
            assert _read_line(ui_w2.stderr) == "Waiting for Slack messages on session ui."
            _send_human(listener, "ui-after-restart-barrier", text="<@U1> ui: fresh", ts="1700002012.000100", user="U2")
            ui2_out, ui2_err = ui_w2.communicate(timeout=5)
            assert ui_w2.returncode == 0, ui2_err
            assert json.loads(ui2_out)["event_id"] == "ui-after-restart-barrier"
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            for proc in channel_procs:
                if proc.stdin:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
                proc.wait(timeout=5)
            for reader in channel_readers:
                reader.join(timeout=5)
                assert not reader.is_alive()
            if listener is not None:
                _stop_listener(listener, threads)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_3_history_catchup_on_connect_and_reconnect_with_private_cursor_and_dedup():
    with tempfile.TemporaryDirectory(prefix="szm3-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        repo_a = _init_repo(root / "repo-a")
        repo_b = _init_repo(root / "repo-b")
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_ZERO_MISS_SDK, encoding="utf-8")

        cfg_root = root / "cfg"
        _write_cfg(cfg_root, [
            (repo_a, "C1", ["main"], True),
            (repo_b, "C2", ["ops"], True),
        ])
        cursor_path = cfg_root / "forge" / "slack" / "cursor-U1.json"
        assert not cursor_path.exists()

        history_file = root / "history.json"
        history_calls = root / "history-calls.jsonl"
        hold_active = root / "hold-active"
        hold_ready = root / "hold-ready"
        hold_release = root / "hold-release"
        history_file.write_text(json.dumps({"C1": [], "C2": []}), encoding="utf-8")

        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }

        listener, _ack_path, stdout_q, _, _, threads = _start_zm_listener(
            root, "hist", home, repo_a, cfg_root, fake_modules,
            history_file=history_file, history_calls=history_calls,
            extra_env={
                "FORGE_TEST_HISTORY_HOLD_CHANNEL": "C1",
                "FORGE_TEST_HISTORY_HOLD_ACTIVE": str(hold_active),
                "FORGE_TEST_HISTORY_HOLD_READY": str(hold_ready),
                "FORGE_TEST_HISTORY_HOLD_RELEASE": str(hold_release),
            },
        )
        waiters: list[subprocess.Popen] = []

        def _trigger_reconnect(expected_sid: str) -> None:
            assert listener.stdin is not None
            listener.stdin.write(json.dumps({"type": "reconnect"}) + "\n")
            listener.stdin.flush()
            assert stdout_q.get(timeout=5) == f"RECONNECTED {expected_sid}"

        try:
            # 1. Empty channels with NO pre-existing cursor file: listener creates 0600 cursor file
            #    with baseline "0", performs zero periodic polling, and recovers first missed wake on reconnect.
            _wait_until(lambda: len(_read_jsonl(history_calls)) == 2)
            _wait_until(lambda: cursor_path.exists())
            assert stat.S_IMODE(cursor_path.stat().st_mode) == 0o600
            assert json.loads(cursor_path.read_text(encoding="utf-8")) == {"C1": "0", "C2": "0"}

            # Same-session hello does not trigger a redundant catch-up, and no periodic polling occurs.
            assert listener.stdin is not None
            listener.stdin.write(json.dumps({"type": "same_hello"}) + "\n")
            listener.stdin.flush()
            assert stdout_q.get(timeout=5) == "SAME_HELLO"
            time.sleep(0.25)
            assert len(_read_jsonl(history_calls)) == 2

            history_file.write_text(json.dumps({
                "C1": [
                    {"type": "message", "user": "U2", "text": "<@U1> first ever wake during outage", "ts": "1700003001.000100"},
                ],
                "C2": [],
            }), encoding="utf-8")
            _trigger_reconnect("sess-2")
            _wait_until(lambda: len(_read_jsonl(history_calls)) == 4)
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == "1700003001.000100")
            assert stat.S_IMODE(cursor_path.stat().st_mode) == 0o600

            res_first = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_first.returncode == 0, res_first.stderr
            assert json.loads(res_first.stdout)["ts"] == "1700003001.000100"

            # 2. Multi-page pagination: older addressed wake on page 2 is fetched and delivered before cursor advances.
            history_file.write_text(json.dumps({
                "C1": {
                    "pages": {
                        "": {
                            "messages": [
                                {"type": "message", "user": "U2", "text": "newer chatter on page 1", "ts": "1700003003.000100"},
                            ],
                            "has_more": True,
                            "response_metadata": {"next_cursor": "page-2"},
                        },
                        "page-2": {
                            "messages": [
                                {"type": "message", "user": "U2", "text": "<@U1> missed on older page 2", "ts": "1700003002.000100"},
                            ],
                            "has_more": False,
                            "response_metadata": {"next_cursor": ""},
                        },
                    },
                },
                "C2": [],
            }), encoding="utf-8")
            _trigger_reconnect("sess-3")
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == "1700003003.000100")
            calls_after_page = _read_jsonl(history_calls)
            assert any(c["channel"] == "C1" and c["cursor"] == "page-2" for c in calls_after_page)

            res_p2 = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_p2.returncode == 0, res_p2.stderr
            assert json.loads(res_p2.stdout)["ts"] == "1700003002.000100"

            # 3a. Live traffic on C2 while C1 catch-up is in flight must NOT advance C2's recovery cursor past outage.
            ops_w = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ops"],
                cwd=repo_b, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(ops_w)
            assert _read_line(ops_w.stderr) == "Waiting for Slack messages on session ops."

            hold_active.write_text("1", encoding="utf-8")
            history_file.write_text(json.dumps({
                "C1": [],
                "C2": [
                    {"type": "message", "user": "U2", "text": "<@U1> ops live during c1 hold", "ts": "1700003012.000100"},
                    {"type": "message", "user": "U2", "text": "<@U1> ops missed during outage", "ts": "1700003010.000100"},
                ],
            }), encoding="utf-8")
            listener.stdin.write(json.dumps({"type": "reconnect"}) + "\n")
            listener.stdin.flush()
            _wait_until(hold_ready.exists, message="C1 history call did not pause")

            _send_human(
                listener, "ops-live-inflight",
                text="<@U1> ops live during c1 hold",
                ts="1700003012.000100", user="U2", channel="C2",
            )
            ops_live_out, ops_live_err = ops_w.communicate(timeout=5)
            assert ops_w.returncode == 0, ops_live_err
            assert json.loads(ops_live_out)["event_id"] == "ops-live-inflight"
            assert json.loads(cursor_path.read_text(encoding="utf-8"))["C2"] == "0"

            hold_release.write_text("go", encoding="utf-8")
            assert stdout_q.get(timeout=5) == "RECONNECTED sess-4"
            hold_active.unlink(missing_ok=True)
            hold_ready.unlink(missing_ok=True)
            hold_release.unlink(missing_ok=True)
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C2"] == "1700003012.000100")

            # C2 recovered 3010 and deduplicated 3012 (which was already delivered live).
            res_ops_missed = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ops"],
                cwd=repo_b, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_ops_missed.returncode == 0, res_ops_missed.stderr
            assert json.loads(res_ops_missed.stdout)["ts"] == "1700003010.000100"

            # 3b. Transient C2 history failure: live traffic on C2 still does not advance C2's cursor,
            #     so the next reconnect recovers the missed message without duplicating the live one.
            ops_w2 = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "ops"],
                cwd=repo_b, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(ops_w2)
            assert _read_line(ops_w2.stderr) == "Waiting for Slack messages on session ops."

            history_file.write_text(json.dumps({
                "C1": [],
                "C2": {"error": "internal_error"},
            }), encoding="utf-8")
            _trigger_reconnect("sess-5")

            _send_human(
                listener, "ops-live-while-failing",
                text="<@U1> live while history down",
                ts="1700003022.000100", user="U2", channel="C2",
            )
            ops2_out, ops2_err = ops_w2.communicate(timeout=5)
            assert ops_w2.returncode == 0, ops2_err
            assert json.loads(ops2_out)["event_id"] == "ops-live-while-failing"
            assert json.loads(cursor_path.read_text(encoding="utf-8"))["C2"] == "1700003012.000100"

            history_file.write_text(json.dumps({
                "C1": [],
                "C2": [
                    {"type": "message", "user": "U2", "text": "<@U1> live while history down", "ts": "1700003022.000100"},
                    {"type": "message", "user": "U2", "text": "<@U1> missed before transient fail", "ts": "1700003020.000100"},
                ],
            }), encoding="utf-8")
            _trigger_reconnect("sess-6")
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C2"] == "1700003022.000100")

            res_ops_rec = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ops"],
                cwd=repo_b, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_ops_rec.returncode == 0, res_ops_rec.stderr
            assert json.loads(res_ops_rec.stdout)["ts"] == "1700003020.000100"

            # 4. Deduplication by BOTH timestamp (history + delayed live) AND event_id independently
            #    (repeated event_id with a distinct timestamp).
            history_file.write_text(json.dumps({
                "C1": [
                    {"type": "message", "user": "U2", "text": "<@U1> recovered from history", "ts": "1700003030.000100"},
                ],
                "C2": [],
            }), encoding="utf-8")
            _trigger_reconnect("sess-7")
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == "1700003030.000100")
            res_hist = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_hist.returncode == 0, res_hist.stderr
            assert json.loads(res_hist.stdout)["ts"] == "1700003030.000100"

            main_w = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w)
            assert _read_line(main_w.stderr) == "Waiting for Slack messages on session main."

            # Delayed live copy with same ts as history (distinct event_id) is skipped by ts dedup;
            # next delivered receipt is ev-dup-id.
            _send_human(listener, "ev-late-ts-dup", text="<@U1> recovered from history", ts="1700003030.000100", user="U2")
            _send_human(listener, "ev-dup-id", text="<@U1> first copy of event id", ts="1700003031.000100", user="U2")
            first_id_out, first_id_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, first_id_err
            assert json.loads(first_id_out)["event_id"] == "ev-dup-id"

            # Repeated event_id with a DIFFERENT timestamp is skipped specifically by event_id dedup;
            # next delivered receipt is ev-after-id-dup.
            main_w2 = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w2)
            assert _read_line(main_w2.stderr) == "Waiting for Slack messages on session main."

            _send_human(listener, "ev-dup-id", text="<@U1> duplicate event id new ts", ts="1700003032.000100", user="U2")
            _send_human(listener, "ev-after-id-dup", text="<@U1> fresh after event id dup", ts="1700003033.000100", user="U2")
            after_id_out, after_id_err = main_w2.communicate(timeout=5)
            assert main_w2.returncode == 0, after_id_err
            assert json.loads(after_id_out)["event_id"] == "ev-after-id-dup"
        finally:
            hold_release.write_text("cleanup", encoding="utf-8")
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            _stop_listener(listener, threads)


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_4_compound_outage_recovery_edge_cases():
    with tempfile.TemporaryDirectory(prefix="szm4-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        repo_a = _init_repo(root / "repo-a")
        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(FAKE_ZERO_MISS_SDK, encoding="utf-8")

        cfg_root = root / "cfg"
        _write_cfg(cfg_root, [(repo_a, "C1", ["main"], True)])
        cursor_path = cfg_root / "forge" / "slack" / "cursor-U1.json"
        delivered_path = cfg_root / "forge" / "slack" / "delivered-U1.json"

        history_file = root / "history.json"
        history_calls = root / "history-calls.jsonl"
        hold_active = root / "hold-active"
        hold_ready = root / "hold-ready"
        hold_release = root / "hold-release"

        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }
        hold_env = {
            "FORGE_TEST_HISTORY_HOLD_CHANNEL": "C1",
            "FORGE_TEST_HISTORY_HOLD_ACTIVE": str(hold_active),
            "FORGE_TEST_HISTORY_HOLD_READY": str(hold_ready),
            "FORGE_TEST_HISTORY_HOLD_RELEASE": str(hold_release),
        }

        waiters: list[subprocess.Popen] = []
        listener = None
        threads: list[threading.Thread] = []

        def _trigger_reconnect(proc, out_q: queue.Queue[str], expected_sid: str) -> None:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps({"type": "reconnect"}) + "\n")
            proc.stdin.flush()
            assert out_q.get(timeout=5) == f"RECONNECTED {expected_sid}"

        try:
            # 1. Failed initial history request on a newly configured channel with no saved cursor:
            #    preserves a connect-time baseline so the first missed wake on reconnect is delivered.
            history_file.write_text(json.dumps({"C1": {"error": "internal_error"}}), encoding="utf-8")
            listener, _, stdout_q, _, _, threads = _start_zm_listener(
                root, "c4-1", home, repo_a, cfg_root, fake_modules,
                history_file=history_file, history_calls=history_calls, extra_env=hold_env,
            )
            _wait_until(lambda: cursor_path.exists())
            assert stat.S_IMODE(cursor_path.stat().st_mode) == 0o600
            initial_baseline = json.loads(cursor_path.read_text(encoding="utf-8"))["C1"]

            first_ts = f"{float(initial_baseline) + 10.0:.6f}"
            history_file.write_text(json.dumps({
                "C1": [
                    {"type": "message", "user": "U2", "text": "<@U1> wake after failed initial history", "ts": first_ts},
                ],
            }), encoding="utf-8")
            _trigger_reconnect(listener, stdout_q, "sess-2")
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == first_ts)

            res_first = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_first.returncode == 0, res_first.stderr
            assert json.loads(res_first.stdout)["ts"] == first_ts

            # 2a. Pagination beyond 50 pages (52 pages): oldest missed wake on page 52 is recovered.
            base_sec = int(float(first_ts)) + 100
            pages_52: dict[str, dict] = {}
            for idx in range(52):
                key = "" if idx == 0 else f"p-{idx + 1}"
                msg_ts = f"{base_sec + (52 - idx)}.000100"
                is_last = idx == 51
                msg_text = "<@U1> wake on page 52" if is_last else f"chatter page {idx + 1}"
                pages_52[key] = {
                    "messages": [{"type": "message", "user": "U2", "text": msg_text, "ts": msg_ts}],
                    "has_more": not is_last,
                    "response_metadata": {"next_cursor": "" if is_last else f"p-{idx + 2}"},
                }
            history_file.write_text(json.dumps({"C1": {"pages": pages_52}}), encoding="utf-8")
            _trigger_reconnect(listener, stdout_q, "sess-3")
            expected_max_52 = f"{base_sec + 52}.000100"
            expected_min_52 = f"{base_sec + 1}.000100"
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == expected_max_52)

            res_52 = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_52.returncode == 0, res_52.stderr
            assert json.loads(res_52.stdout)["ts"] == expected_min_52

            # 2b. has_more=True without a next_cursor falls back to latest=<min_ts> (inclusive=False);
            #     unprogressable has_more=True with empty messages does NOT advance the cursor.
            ts_lat_hi = f"{base_sec + 102}.000100"
            ts_lat_lo = f"{base_sec + 101}.000100"
            history_file.write_text(json.dumps({
                "C1": {
                    "pages": {
                        "": {
                            "messages": [{"type": "message", "user": "U2", "text": "newer no cursor", "ts": ts_lat_hi}],
                            "has_more": True,
                            "response_metadata": {"next_cursor": ""},
                        },
                        f"latest:{ts_lat_hi}": {
                            "messages": [{"type": "message", "user": "U2", "text": "<@U1> wake via latest fallback", "ts": ts_lat_lo}],
                            "has_more": False,
                            "response_metadata": {"next_cursor": ""},
                        },
                    },
                },
            }), encoding="utf-8")
            _trigger_reconnect(listener, stdout_q, "sess-4")
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == ts_lat_hi)
            res_lat = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_lat.returncode == 0, res_lat.stderr
            assert json.loads(res_lat.stdout)["ts"] == ts_lat_lo

            # Incomplete pagination (has_more=True, empty cursor, empty messages) preserves cursor.
            history_file.write_text(json.dumps({
                "C1": {"pages": {"": {"messages": [], "has_more": True, "response_metadata": {"next_cursor": ""}}}},
            }), encoding="utf-8")
            _trigger_reconnect(listener, stdout_q, "sess-5")
            assert json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == ts_lat_hi

            # 3. Mid-catchup reconnect generation isolation: while sess-6's C1 catch-up is paused,
            #    sess-7 reconnects and delivers a live wake (ts_gen7_live). Releasing sess-6 must NOT
            #    merge ts_gen7_live or skip ts_gen7_missed from the second outage.
            ts_gen6_end = f"{base_sec + 201}.000100"
            ts_gen7_missed = f"{base_sec + 202}.000100"
            ts_gen7_live = f"{base_sec + 203}.000100"

            main_w = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w)
            assert _read_line(main_w.stderr) == "Waiting for Slack messages on session main."

            hold_active.write_text("1", encoding="utf-8")
            history_file.write_text(json.dumps({
                "C1": [{"type": "message", "user": "U2", "text": "chatter before second drop", "ts": ts_gen6_end}],
            }), encoding="utf-8")
            assert listener.stdin is not None
            listener.stdin.write(json.dumps({"type": "reconnect"}) + "\n")
            listener.stdin.flush()
            _wait_until(hold_ready.exists, message="sess-6 C1 history call did not pause")

            # While sess-6 is held in C1 catch-up, sess-7 reconnects and receives live wake ts_gen7_live.
            listener.stdin.write(json.dumps({"type": "reconnect"}) + "\n")
            listener.stdin.flush()
            _send_human(listener, "ev-gen7-live", text="<@U1> live on sess-7", ts=ts_gen7_live, user="U2")
            gen7_live_out, gen7_live_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, gen7_live_err
            assert json.loads(gen7_live_out)["event_id"] == "ev-gen7-live"

            # Prepare history for sess-7's upcoming pass BEFORE releasing sess-6 (sess-6 already
            # snapshotted its own page before pausing on hold_release).
            history_file.write_text(json.dumps({
                "C1": [
                    {"type": "message", "user": "U2", "text": "<@U1> live on sess-7", "ts": ts_gen7_live},
                    {"type": "message", "user": "U2", "text": "<@U1> missed in second outage", "ts": ts_gen7_missed},
                ],
            }), encoding="utf-8")
            hold_active.unlink(missing_ok=True)
            hold_release.write_text("go", encoding="utf-8")
            seen_reconn = {stdout_q.get(timeout=5), stdout_q.get(timeout=5)}
            assert seen_reconn == {"RECONNECTED sess-6", "RECONNECTED sess-7"}
            hold_ready.unlink(missing_ok=True)
            hold_release.unlink(missing_ok=True)
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == ts_gen7_live)

            res_gen7 = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_gen7.returncode == 0, res_gen7.stderr
            assert json.loads(res_gen7.stdout)["ts"] == ts_gen7_missed

            # 4. Delivered live wake during failed history does NOT replay after listener restart,
            #    while the missed outage wake IS recovered.
            ts_outage_missed = f"{base_sec + 301}.000100"
            ts_outage_live = f"{base_sec + 302}.000100"
            ts_after_restart = f"{base_sec + 303}.000100"

            history_file.write_text(json.dumps({"C1": {"error": "internal_error"}}), encoding="utf-8")
            _trigger_reconnect(listener, stdout_q, "sess-8")

            main_w2 = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w2)
            assert _read_line(main_w2.stderr) == "Waiting for Slack messages on session main."

            _send_human(listener, "ev-live-during-fail", text="<@U1> delivered before restart", ts=ts_outage_live, user="U2")
            out_lf, err_lf = main_w2.communicate(timeout=5)
            assert main_w2.returncode == 0, err_lf
            assert json.loads(out_lf)["event_id"] == "ev-live-during-fail"
            _wait_until(lambda: delivered_path.exists())
            assert stat.S_IMODE(delivered_path.stat().st_mode) == 0o600
            assert json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == ts_gen7_live

            # Restart listener while history now succeeds and returns both ts_outage_live and ts_outage_missed.
            _stop_listener(listener, threads)
            listener = None
            history_file.write_text(json.dumps({
                "C1": [
                    {"type": "message", "user": "U2", "text": "<@U1> delivered before restart", "ts": ts_outage_live},
                    {"type": "message", "user": "U2", "text": "<@U1> missed before restart", "ts": ts_outage_missed},
                ],
            }), encoding="utf-8")
            listener, _, stdout_q, _, _, threads = _start_zm_listener(
                root, "c4-2", home, repo_a, cfg_root, fake_modules,
                history_file=history_file, history_calls=history_calls,
            )
            _wait_until(lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == ts_outage_live)

            # First receipt is ts_outage_missed; next receipt is fresh barrier (ts_outage_live was NOT replayed).
            res_rec = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_rec.returncode == 0, res_rec.stderr
            assert json.loads(res_rec.stdout)["ts"] == ts_outage_missed

            main_w3 = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w3)
            assert _read_line(main_w3.stderr) == "Waiting for Slack messages on session main."
            _send_human(listener, "ev-after-fail-restart", text="<@U1> fresh after restart", ts=ts_after_restart, user="U2")
            out_ar, err_ar = main_w3.communicate(timeout=5)
            assert main_w3.returncode == 0, err_ar
            assert json.loads(out_ar)["event_id"] == "ev-after-fail-restart"
        finally:
            hold_release.write_text("cleanup", encoding="utf-8")
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            if listener is not None:
                _stop_listener(listener, threads)
