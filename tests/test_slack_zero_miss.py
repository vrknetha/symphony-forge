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

    def conversations_history(self, *, channel, oldest=None, inclusive=None, limit=100, **kwargs):
        calls_env = _os.environ.get("FORGE_TEST_HISTORY_CALLS")
        if calls_env:
            with _Path(calls_env).open("a", encoding="utf-8") as handle:
                handle.write(_json.dumps({
                    "channel": channel, "oldest": oldest, "inclusive": inclusive, "limit": limit,
                }) + "\\n")
        hist_env = _os.environ.get("FORGE_TEST_HISTORY_FILE")
        if hist_env and _Path(hist_env).exists():
            data = _json.loads(_Path(hist_env).read_text(encoding="utf-8"))
            msgs = list(data.get(channel, []))
            return {"ok": True, "messages": msgs}
        return {"ok": True, "messages": []}


class _ZeroMissSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=False):
        assert auto_reconnect_enabled is True
        self.app_token = app_token
        self.socket_mode_request_listeners = []
        self.message_listeners = []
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
                self._session_seq += 1
                self._connected = True
                hello = {"type": "hello", "num_connections": 1}
                for listener in list(self.message_listeners):
                    listener(self, hello, _json.dumps(hello))
                print(f"RECONNECTED {self.session_id()}", flush=True)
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

        prim, ack_prim, _, _, _, prim_threads = _start_zm_listener(
            root, "prim", home, checkout, primary_cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT1",
        )
        sec, ack_sec, _, _, _, sec_threads = _start_zm_listener(
            root, "sec", home, checkout, secondary_cfg, fake_modules,
            reactions_log=reactions_log, bot_user_id="UBOT2",
        )
        try:
            main_w = arm_wait(primary_cfg, "main")
            ui_w = arm_wait(primary_cfg, "ui")
            sec_w = arm_wait(secondary_cfg, "vm-main")

            # 1. Mid-message <@U1> from listed human U2 wakes main only; secondary (main=false) ignores it.
            ts_mid_user = "1700001001.000100"
            for proc in (prim, sec):
                _send_human(proc, "mid-user", text="Hey team, <@U1> please check the build", ts=ts_mid_user, user="U2")
            out, err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, err
            assert json.loads(out)["event_id"] == "mid-user"
            assert ui_w.poll() is None
            _wait_until(lambda: ack_sec.exists() and "env-mid-user" in ack_sec.read_text(encoding="utf-8"))
            assert sec_w.poll() is None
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
            assert ui_w.poll() is None

            # 3. Precedence: leading <@U1> ui: routes to ui (not main) and tracks thread to ui;
            #    an unaddressed follow-up in that thread containing mid-message <@U1> stays on ui.
            main_w = arm_wait(primary_cfg, "main")
            t_ui = "1700001004.000100"
            _send_human(prim, "lead-ui", text="<@U1> ui: check spacing with <@U1>", ts=t_ui, user="U2")
            out_ui, err_ui = ui_w.communicate(timeout=5)
            assert ui_w.returncode == 0, err_ui
            assert json.loads(out_ui)["event_id"] == "lead-ui"
            assert main_w.poll() is None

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
            assert main_w.poll() is None

            # 4. Precedence: leading handoff to <@U2> mentioning <@U1> mid-sentence clears thread tracking
            #    and does NOT wake main (neither on the handoff nor on a subsequent untagged reply).
            t_ho = "1700001005.000100"
            _send_human(prim, "ho-init", text="<@U1> start thread", ts=t_ho, user="U3")
            assert json.loads(main_w.communicate(timeout=5)[0])["event_id"] == "ho-init"

            main_w = arm_wait(primary_cfg, "main")
            _send_human(
                prim, "ho-to-u2",
                text="<@U2> can you take over from <@U1>?",
                ts="1700001005.000200", user="U3", thread_ts=t_ho,
            )
            _send_human(
                prim, "ho-after-untagged",
                text="here are the logs for you",
                ts="1700001005.000300", user="U3", thread_ts=t_ho,
            )
            _wait_until(lambda: "env-ho-after-untagged" in ack_prim.read_text(encoding="utf-8"))
            assert main_w.poll() is None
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

        listener, ack_path, _, stderr_lines, stderr_lock, threads = _start_zm_listener(
            root, "buf", home, checkout, cfg_root, fake_modules, reactions_log=reactions_log,
        )
        channel_procs: list[subprocess.Popen] = []
        channel_readers: list[threading.Thread] = []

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
        finally:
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
        slack_dir = cfg_root / "forge" / "slack"
        slack_dir.mkdir(mode=0o700, parents=True)
        cursor_path = slack_dir / "cursor-U1.json"
        cursor_path.write_text(
            json.dumps({"C1": "1700003000.000100", "C2": "1700003000.000100"}) + "\n",
            encoding="utf-8",
        )
        cursor_path.chmod(0o600)

        history_file = root / "history.json"
        history_calls = root / "history-calls.jsonl"
        history_file.write_text(json.dumps({
            "C1": [
                {"type": "message", "user": "U2", "text": "<@U1> missed while down", "ts": "1700003002.000100"},
                {"type": "message", "user": "U2", "text": "regular chat", "ts": "1700003001.000100"},
                {"type": "message", "user": "U2", "text": "<@U1> at cursor old", "ts": "1700003000.000100"},
            ],
            "C2": [
                {"type": "message", "user": "U2", "text": "hey <@U1> ops down", "ts": "1700003003.000100"},
            ],
        }), encoding="utf-8")

        client_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(cfg_root),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }

        listener, ack_path, stdout_q, _, _, threads = _start_zm_listener(
            root, "hist", home, repo_a, cfg_root, fake_modules,
            history_file=history_file, history_calls=history_calls,
        )
        waiters: list[subprocess.Popen] = []
        try:
            # 1. Initial connect runs one conversations.history pass per channel and persists 0600 cursor.
            _wait_until(lambda: len(_read_jsonl(history_calls)) == 2)
            initial_calls = _read_jsonl(history_calls)
            assert {c["channel"] for c in initial_calls} == {"C1", "C2"}
            assert all(c["oldest"] == "1700003000.000100" and c["inclusive"] is False for c in initial_calls)

            _wait_until(
                lambda: json.loads(cursor_path.read_text(encoding="utf-8")) == {
                    "C1": "1700003002.000100",
                    "C2": "1700003003.000100",
                }
            )
            assert stat.S_IMODE(cursor_path.stat().st_mode) == 0o600

            # Missed messages buffered on connect drain immediately on wait (and old cursor msg was skipped).
            res_c1 = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_c1.returncode == 0, res_c1.stderr
            assert json.loads(res_c1.stdout)["ts"] == "1700003002.000100"

            res_c2 = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "ops"],
                cwd=repo_b, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_c2.returncode == 0, res_c2.stderr
            assert json.loads(res_c2.stdout)["ts"] == "1700003003.000100"

            # Same-session hello does not trigger a redundant catch-up, and no periodic polling occurs.
            assert listener.stdin is not None
            listener.stdin.write(json.dumps({"type": "same_hello"}) + "\n")
            listener.stdin.flush()
            assert stdout_q.get(timeout=5) == "SAME_HELLO"
            time.sleep(0.25)
            assert len(_read_jsonl(history_calls)) == 2

            # 2. Live message before reconnect advances cursor and is deduplicated on reconnect catch-up.
            main_w = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w)
            assert _read_line(main_w.stderr) == "Waiting for Slack messages on session main."

            _send_human(listener, "ev-live-4", text="<@U1> live before drop", ts="1700003004.000100", user="U2")
            live_out, live_err = main_w.communicate(timeout=5)
            assert main_w.returncode == 0, live_err
            assert json.loads(live_out)["event_id"] == "ev-live-4"
            _wait_until(
                lambda: json.loads(cursor_path.read_text(encoding="utf-8"))["C1"] == "1700003004.000100"
            )

            # History on reconnect includes both the already-delivered live ts AND a newly missed ts.
            history_file.write_text(json.dumps({
                "C1": [
                    {"type": "message", "user": "U2", "text": "<@U1> missed during drop", "ts": "1700003005.000100"},
                    {"type": "message", "user": "U2", "text": "<@U1> live before drop", "ts": "1700003004.000100"},
                ],
                "C2": [],
            }), encoding="utf-8")

            listener.stdin.write(json.dumps({"type": "reconnect"}) + "\n")
            listener.stdin.flush()
            assert stdout_q.get(timeout=5) == "RECONNECTED sess-2"
            _wait_until(lambda: len(_read_jsonl(history_calls)) == 4)

            # Re-arming main receives ONLY 1700003005.000100 (1700003004.000100 was deduplicated).
            res_reconn = subprocess.run(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, capture_output=True, text=True, timeout=5,
            )
            assert res_reconn.returncode == 0, res_reconn.stderr
            assert json.loads(res_reconn.stdout)["ts"] == "1700003005.000100"

            # 3. Delayed live events_api with the same ts as a history-recovered message is deduplicated.
            main_w2 = subprocess.Popen(
                [sys.executable, "-m", "forge.slack", "wait", "main"],
                cwd=repo_a, env=client_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            waiters.append(main_w2)
            assert _read_line(main_w2.stderr) == "Waiting for Slack messages on session main."

            _send_human(listener, "ev-late-dup", text="<@U1> missed during drop", ts="1700003005.000100", user="U2")
            _send_human(listener, "ev-fresh-after", text="<@U1> fresh after dup", ts="1700003006.000100", user="U2")
            after_out, after_err = main_w2.communicate(timeout=5)
            assert main_w2.returncode == 0, after_err
            assert json.loads(after_out)["event_id"] == "ev-fresh-after"
        finally:
            for proc in waiters:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=5)
            _stop_listener(listener, threads)
