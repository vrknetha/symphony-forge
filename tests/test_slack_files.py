"""Prove safe Slack UTF-8 attachment downloads, degradation, redirect isolation, and channel encoding."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
import uuid

import pytest

STORY = "FORGE-SLACK-FILES-1"
SOURCE = Path(__file__).resolve().parents[1] / "src"
EXPECTED_TIP = (
    "Tip: Slack app is missing scope (files:read); add files:read in Slack app "
    "settings and reinstall to download Slack file attachments."
)


def _init_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=Test", "-c",
         "user.email=test@example.invalid", "commit", "--allow-empty", "-qm", "init"],
        check=True,
    )


def _write_slack_toml(
    config_root: Path,
    projects: dict[Path, list[str]],
    *,
    user_id: str = "U1",
    bots: dict[str, str] | None = None,
) -> Path:
    directory = config_root / "forge"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    bot_map = bots if bots is not None else {"B1": "U1"}
    lines = [
        f'app_token = "xapp-{user_id}"',
        f'bot_token = "xoxb-{user_id}"',
        'team_id = "T1"',
        f'user_id = "{user_id}"',
        "",
        "[bots]",
        *[f'{bot_id} = {json.dumps(owner)}' for bot_id, owner in bot_map.items()],
        "",
    ]
    for checkout, sessions in projects.items():
        lines.extend([
            f"[projects.{json.dumps(str(checkout.resolve()))}]",
            'channel = "C1"',
            f"sessions = {json.dumps(sessions)}",
            "",
        ])
    path = directory / "slack.toml"
    path.write_text("\n".join(lines), encoding="utf-8")
    path.chmod(0o600)
    return path


def _wait_for_path(path: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {path}")


@contextmanager
def _slack_harness(
    monkeypatch,
    routes: dict[tuple[str, str], object],
    *,
    files_info_map: dict[str, dict] | None = None,
    sessions: list[str] | None = None,
    bots: dict[str, str] | None = None,
    codex_script: str | None = None,
):
    """Run an offline forge-slack listener with a local HTTP server routed via sitecustomize."""
    recorded_requests: list[dict] = []
    req_lock = threading.Lock()

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 -- BaseHTTPRequestHandler method name
            host = (self.headers.get("Host") or "").split(":", 1)[0].lower()
            auth = self.headers.get("Authorization")
            with req_lock:
                recorded_requests.append({"host": host, "path": self.path, "auth": auth})
            entry = routes.get((host, self.path)) or routes.get(("*", self.path))
            if callable(entry):
                entry = entry(self, host, auth)
            if entry is None:
                self.send_response(404)
                self.end_headers()
                return
            status, headers, body = entry
            omit_length = "Content-Length" in headers and headers["Content-Length"] is None
            explicit_length = (
                headers.get("Content-Length")
                if isinstance(headers.get("Content-Length"), str)
                else None
            )
            self.send_response(status)
            for key, value in headers.items():
                if value is not None:
                    self.send_header(key, value)
            if not omit_length and explicit_length is None and body is not None:
                self.send_header("Content-Length", str(len(body)))
            if omit_length or (explicit_length is not None and body is not None and int(explicit_length) != len(body)):
                self.close_connection = True
            self.end_headers()
            if body:
                try:
                    self.wfile.write(body)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

        def log_message(self, format, *args):  # noqa: A002 -- BaseHTTPRequestHandler signature
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    with tempfile.TemporaryDirectory(prefix="sf-", dir="/tmp") as temporary:
        root = Path(temporary)
        home = root / "home"
        home.mkdir()
        config_root = root / "config"
        checkout = root / "repo"
        _init_repo(checkout)
        _write_slack_toml(config_root, {checkout: sessions or ["main"]}, bots=bots)

        fake_bin = root / "bin"
        fake_bin.mkdir()
        codex_log = root / "codex_calls.jsonl"
        fake_codex = fake_bin / "codex"
        fake_codex.write_text(
            codex_script
            if codex_script is not None
            else f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {json.dumps(str(codex_log))}\nexit 0\n",
            encoding="utf-8",
        )
        fake_codex.chmod(0o755)

        reactions_log = root / "reactions.jsonl"
        files_info_path = root / "files_info.json"
        files_info_path.write_text(json.dumps(files_info_map or {}), encoding="utf-8")

        fake_modules = root / "fake"
        fake_modules.mkdir()
        (fake_modules / "sitecustomize.py").write_text(
            '''import http.client
import json
import os
from pathlib import Path
import socket
import sys
import threading
from types import SimpleNamespace
import slack_sdk
import slack_sdk.socket_mode as socket_mode

_LOCAL_PORT = int(os.environ["FORGE_TEST_HTTP_PORT"])

class _LocalHTTPSConnection(http.client.HTTPConnection):
    def __init__(self, host, port=None, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, **kwargs):
        self._orig_host = host
        self._orig_port = port
        super().__init__("127.0.0.1", _LOCAL_PORT, timeout=timeout)

    def putrequest(self, method, url, skip_host=False, skip_accept_encoding=False):
        super().putrequest(method, url, skip_host=True, skip_accept_encoding=skip_accept_encoding)
        host_hdr = (
            f"{self._orig_host}:{self._orig_port}"
            if self._orig_port and self._orig_port != 443
            else self._orig_host
        )
        self.putheader("Host", host_hdr)

http.client.HTTPSConnection = _LocalHTTPSConnection

_FILES_INFO = json.loads(Path(os.environ["FORGE_TEST_FILES_INFO"]).read_text(encoding="utf-8"))
_REACTIONS_LOG = Path(os.environ["FORGE_TEST_REACTIONS"])

class _StubWebClient:
    def __init__(self, *, token, logger=None, **kwargs):
        self.token = token

    def auth_test(self, **kwargs):
        return {"ok": True, "user_id": "U_BOT"}

    def reactions_add(self, *, channel, timestamp, name, **kwargs):
        with _REACTIONS_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"channel": channel, "ts": timestamp, "name": name}) + "\\n")
        return {"ok": True}

    def reactions_remove(self, *, channel, timestamp, name, **kwargs):
        return {"ok": True}

    def files_info(self, *, file, **kwargs):
        return _FILES_INFO.get(file, {"ok": False, "error": "file_not_found"})

class _FakeSocketModeClient:
    def __init__(self, *, app_token, web_client, logger, auto_reconnect_enabled=True):
        self.socket_mode_request_listeners = []

    def connect(self):
        print("READY", flush=True)
        threading.Thread(target=self._read_events, daemon=True).start()

    def _read_events(self):
        for line in sys.stdin:
            value = json.loads(line)
            req = SimpleNamespace(
                type="events_api",
                envelope_id=value["envelope_id"],
                payload=value["payload"],
            )
            self.socket_mode_request_listeners[0](self, req)

    def send_socket_mode_response(self, response):
        pass

    def close(self):
        pass

socket_mode.SocketModeClient = _FakeSocketModeClient
slack_sdk.WebClient = _StubWebClient
''',
            encoding="utf-8",
        )

        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(config_root))
        base_env = {
            **os.environ,
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(config_root),
            "PATH": os.pathsep.join((str(fake_bin), os.environ.get("PATH", ""))),
            "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
        }
        listener_env = {
            **base_env,
            "PYTHONPATH": os.pathsep.join((str(fake_modules), str(SOURCE), os.environ.get("PYTHONPATH", ""))),
            "FORGE_TEST_HTTP_PORT": str(port),
            "FORGE_TEST_FILES_INFO": str(files_info_path),
            "FORGE_TEST_REACTIONS": str(reactions_log),
        }

        listener = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "listen"],
            cwd=checkout,
            env=listener_env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        ready_q: queue.Queue[str] = queue.Queue()
        stderr_lines: list[str] = []

        def _read_out():
            assert listener.stdout is not None
            for line in listener.stdout:
                ready_q.put(line.rstrip("\n"))

        def _read_err():
            assert listener.stderr is not None
            for line in listener.stderr:
                stderr_lines.append(line)

        t_out = threading.Thread(target=_read_out, daemon=True)
        t_err = threading.Thread(target=_read_err, daemon=True)
        t_out.start()
        t_err.start()
        extra_procs: list[subprocess.Popen] = []

        try:
            assert ready_q.get(timeout=5) == "READY"

            def send_event(event_id: str, event_obj: dict) -> None:
                payload = {"team_id": "T1", "event_id": event_id, "event": event_obj}
                assert listener.stdin is not None
                listener.stdin.write(json.dumps({"envelope_id": f"env-{event_id}", "payload": payload}) + "\n")
                listener.stdin.flush()

            def start_wait(session: str = "main", cwd: Path | None = None) -> subprocess.Popen:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "forge.slack", "wait", session],
                    cwd=cwd or checkout,
                    env=base_env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                extra_procs.append(proc)
                assert proc.stderr is not None
                armed_line = proc.stderr.readline()
                assert f"Waiting for Slack messages on session {session}." in armed_line
                return proc

            def start_channel(session: str = "main", cwd: Path | None = None) -> tuple[subprocess.Popen, queue.Queue]:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "forge.slack", "channel", session],
                    cwd=cwd or checkout,
                    env=base_env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                extra_procs.append(proc)
                msg_q: queue.Queue[dict] = queue.Queue()

                def _reader():
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        msg_q.put(json.loads(line))

                threading.Thread(target=_reader, daemon=True).start()
                assert proc.stdin is not None
                proc.stdin.write(json.dumps({
                    "jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
                }) + "\n")
                proc.stdin.flush()
                assert "claude/channel" in msg_q.get(timeout=5)["result"]["capabilities"]["experimental"]
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}) + "\n")
                proc.stdin.flush()
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}}) + "\n")
                proc.stdin.flush()
                assert msg_q.get(timeout=5)["id"] == 2
                return proc, msg_q

            yield {
                "root": root,
                "config_root": config_root,
                "attachments_dir": config_root / "forge" / "slack" / "attachments",
                "codex_dir": config_root / "forge" / "slack" / "codex",
                "codex_log": codex_log,
                "checkout": checkout,
                "base_env": base_env,
                "send_event": send_event,
                "start_wait": start_wait,
                "start_channel": start_channel,
                "requests": recorded_requests,
                "req_lock": req_lock,
                "reactions_log": reactions_log,
                "stderr_lines": stderr_lines,
                "listener": listener,
            }
        finally:
            for proc in extra_procs:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=3)
            if listener.poll() is None:
                listener.send_signal(signal.SIGTERM)
                try:
                    listener.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    listener.kill()
                    listener.wait(timeout=3)
            t_out.join(timeout=2)
            t_err.join(timeout=2)
            server.shutdown()
            server.server_close()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_1_missing_scope_degrades_cleanly_without_saving_login_pages(monkeypatch):
    routes = {
        ("files.slack.com", "/403.md"): (403, {"Content-Type": "text/plain"}, b"forbidden"),
        ("files.slack.com", "/json_err.txt"): (200, {"Content-Type": "application/json"}, b'{"ok":false,"error":"missing_scope"}'),
        ("files.slack.com", "/hdr_err.txt"): (200, {"Content-Type": "text/plain", "X-OAuth-Scopes": "channels:history,chat:write"}, b"ignored"),
        ("files.slack.com", "/login.md"): (200, {"Content-Type": "text/html; charset=utf-8"}, b"<html>Sign in to Slack</html>"),
        ("files.slack.com", "/direct_login.html"): (200, {"Content-Type": "text/html; charset=utf-8"}, b"<html><title>Sign in | Slack</title>Sign in to Slack</html>"),
        ("files.slack.com", "/html_redir.html"): (302, {"Location": "https://myteam.slack.com/signin?redir=/files"}, b""),
        ("myteam.slack.com", "/signin?redir=/files"): (200, {"Content-Type": "text/html"}, b"<html>Sign in</html>"),
    }
    files_info_map = {
        "F_INFO_SCOPE": {"ok": False, "error": "missing_scope"},
    }
    with _slack_harness(monkeypatch, routes, files_info_map=files_info_map) as h:
        proc, ch_q = h["start_channel"]("main")
        h["send_event"]("ev1", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> check these", "ts": "1700000001.000100",
            "files": [
                {"id": "F403", "name": "a.md", "mimetype": "text/markdown", "url_private_download": "https://files.slack.com/403.md"},
                {"id": "FJSON", "name": "b.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/json_err.txt"},
                {"id": "FHDR", "name": "c.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/hdr_err.txt"},
                {"id": "FLOGIN", "name": "d.md", "mimetype": "text/markdown", "url_private_download": "https://files.slack.com/login.md"},
                {"id": "FHTML_DIRECT", "name": "index.html", "mimetype": "text/html", "url_private_download": "https://files.slack.com/direct_login.html"},
                {"id": "FHTML", "name": "e.html", "mimetype": "text/html", "url_private_download": "https://files.slack.com/html_redir.html"},
                {"id": "F_INFO_SCOPE", "file_access": "check_file_info"},
            ],
        })
        note1 = ch_q.get(timeout=5)
        atts = json.loads(note1["params"]["meta"]["attachments"])
        assert len(atts) == 7
        for item in atts:
            assert item["status"] == "missing_scope"
            assert item["reason"] == "missing_scope"
            assert item["tip"] == EXPECTED_TIP
            assert "path" not in item

        # file_share with empty files -> receipt-level attachment_tip only, no attachments key
        h["send_event"]("ev2", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> empty share", "ts": "1700000002.000100", "files": [],
        })
        note2 = ch_q.get(timeout=5)
        assert "attachments" not in note2["params"]["meta"]
        assert note2["params"]["meta"]["attachment_tip"] == EXPECTED_TIP

        # Ordinary non-file_share message without files -> unchanged receipt
        h["send_event"]("ev3", {
            "type": "message", "channel": "C1", "user": "U1",
            "text": "<@U1> plain hello", "ts": "1700000003.000100",
        })
        note3 = ch_q.get(timeout=5)
        assert "attachments" not in note3["params"]["meta"]
        assert "attachment_tip" not in note3["params"]["meta"]

        # No HTML login pages or files saved
        saved = list(h["attachments_dir"].glob("*")) if h["attachments_dir"].exists() else []
        assert saved == []

        # Eyes reaction still added for delivered receipt
        _wait_for_path(h["reactions_log"])
        reactions = [json.loads(line) for line in h["reactions_log"].read_text(encoding="utf-8").splitlines()]
        assert any(r["ts"] == "1700000001.000100" and r["name"] == "eyes" for r in reactions)

        # Terminate listener so stderr flushes, then verify tip logged once without tokens
        h["listener"].send_signal(signal.SIGTERM)
        h["listener"].wait(timeout=5)
        stderr_text = "".join(h["stderr_lines"])
        assert stderr_text.count(EXPECTED_TIP) == 1
        assert "xoxb-" not in stderr_text
        assert "xapp-" not in stderr_text
        proc.terminate()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_2_supported_utf8_attachments_and_channel_codex_receipts(monkeypatch):
    crlf_csv = b"col1,col2\r\nval1,val2\r\n"
    utf8_md = "# Résumé — 日本語 & café\nAll good ✓\n".encode("utf-8")
    legit_html = b"<!doctype html><html><body><h1>Build Report</h1></body></html>"
    routes = {
        ("files.slack.com", "/notes.md"): (200, {"Content-Type": "text/markdown; charset=utf-8"}, utf8_md),
        ("files.slack.com", "/readme.txt"): (200, {"Content-Type": "text/plain"}, b"plain text"),
        ("files.slack.com", "/data.json"): (200, {"Content-Type": "application/json"}, b'{"k":"v"}'),
        ("files.slack.com", "/cfg.yaml"): (200, {"Content-Type": "application/yaml"}, b"a: 1\n"),
        ("files.slack.com", "/table.csv"): (200, {"Content-Type": "text/csv"}, crlf_csv),
        ("files.slack.com", "/app.log"): (200, {"Content-Type": "text/plain"}, b"INFO ok\n"),
        ("files.slack.com", "/mod.py"): (200, {"Content-Type": "text/x-python"}, b"print(1)\n"),
        ("files.slack.com", "/report.html"): (200, {"Content-Type": "text/html; charset=utf-8"}, legit_html),
        ("files.slack.com", "/connect.md"): (200, {"Content-Type": "text/markdown"}, b"hydrated connect"),
    }
    files_info_map = {
        "F_CONNECT": {
            "ok": True,
            "file": {
                "id": "F_CONNECT",
                "name": "connect.md",
                "title": "Shared spec",
                "mimetype": "text/markdown",
                "filetype": "markdown",
                "size": 16,
                "url_private_download": "https://files.slack.com/connect.md",
            },
        },
    }
    with _slack_harness(
        monkeypatch, routes, files_info_map=files_info_map, sessions=["main", "chan", "codex"],
    ) as h:
        # 1. forge-slack wait receives structured attachments array + non-ASCII UTF-8 + CRLF + legitimate HTML + hydrated Slack Connect
        wait_proc = h["start_wait"]("main")
        h["send_event"]("ev_wait", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> main: review files", "ts": "1700000010.000100",
            "files": [
                {"id": "F1", "name": "notes.md", "mimetype": "text/markdown", "filetype": "markdown", "size": len(utf8_md), "url_private_download": "https://files.slack.com/notes.md"},
                {"id": "F2", "name": "readme.txt", "mimetype": "text/plain", "filetype": "text", "size": 10, "url_private_download": "https://files.slack.com/readme.txt"},
                {"id": "F3", "name": "data.json", "mimetype": "application/json", "filetype": "json", "size": 9, "url_private_download": "https://files.slack.com/data.json"},
                {"id": "F4", "name": "cfg.yaml", "mimetype": "application/yaml", "filetype": "yaml", "size": 5, "url_private_download": "https://files.slack.com/cfg.yaml"},
                {"id": "F5", "name": "table.csv", "mimetype": "text/csv", "filetype": "csv", "size": len(crlf_csv), "url_private_download": "https://files.slack.com/table.csv"},
                {"id": "F6", "name": "app.log", "mimetype": "text/plain", "filetype": "text", "size": 8, "url_private_download": "https://files.slack.com/app.log"},
                {"id": "F7", "name": "mod.py", "mimetype": "text/x-python", "filetype": "python", "size": 9, "url_private_download": "https://files.slack.com/mod.py"},
                {"id": "F8", "name": "report.html", "mimetype": "text/html", "filetype": "html", "size": len(legit_html), "url_private_download": "https://files.slack.com/report.html"},
                {"id": "F_CONNECT", "file_access": "check_file_info"},
            ],
        })
        out, _ = wait_proc.communicate(timeout=5)
        assert wait_proc.returncode == 0
        receipt = json.loads(out)
        atts = receipt["attachments"]
        assert isinstance(atts, list) and len(atts) == 9
        assert stat.S_IMODE(h["attachments_dir"].stat().st_mode) == 0o700
        by_id = {item["id"]: item for item in atts}
        for fid in ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F_CONNECT"):
            entry = by_id[fid]
            assert entry["status"] == "downloaded"
            saved_path = Path(entry["path"])
            assert saved_path.parent == h["attachments_dir"]
            assert stat.S_IMODE(saved_path.stat().st_mode) == 0o600
        assert Path(by_id["F1"]["path"]).read_bytes() == utf8_md
        assert Path(by_id["F5"]["path"]).read_bytes() == crlf_csv
        assert Path(by_id["F8"]["path"]).read_bytes() == legit_html
        assert Path(by_id["F_CONNECT"]["path"]).read_bytes() == b"hydrated connect"
        assert by_id["F_CONNECT"]["title"] == "Shared spec"

        # 2. forge-slack channel encodes every params.meta value as str
        chan_proc, ch_q = h["start_channel"]("chan")
        h["send_event"]("ev_chan", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> chan: see attached", "ts": "1700000011.000100",
            "files": [
                {"id": "FC1", "name": "notes.md", "mimetype": "text/markdown", "filetype": "markdown", "size": len(utf8_md), "url_private_download": "https://files.slack.com/notes.md"},
            ],
        })
        chan_note = ch_q.get(timeout=5)
        meta = chan_note["params"]["meta"]
        assert all(isinstance(v, str) for v in meta.values())
        decoded_atts = json.loads(meta["attachments"])
        assert isinstance(decoded_atts, list) and len(decoded_atts) == 1
        assert decoded_atts[0]["status"] == "downloaded"
        assert Path(decoded_atts[0]["path"]).read_bytes() == utf8_md
        chan_proc.terminate()

        # 3. Codex bound session writes structured JSON array in receipt file
        thread_uuid = str(uuid.uuid4())
        bind_res = subprocess.run(
            [sys.executable, "-m", "forge.slack", "bind", "codex", "--thread", thread_uuid],
            cwd=h["checkout"], env=h["base_env"], capture_output=True, text=True, timeout=5,
        )
        assert bind_res.returncode == 0
        h["send_event"]("ev_codex", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> codex: inspect", "ts": "1700000012.000100",
            "files": [
                {"id": "FX1", "name": "data.json", "mimetype": "application/json", "filetype": "json", "size": 9, "url_private_download": "https://files.slack.com/data.json"},
            ],
        })
        _wait_for_path(h["codex_log"])
        codex_receipts = list(h["codex_dir"].glob("*.json"))
        assert len(codex_receipts) == 1
        codex_payload = json.loads(codex_receipts[0].read_text(encoding="utf-8"))
        assert isinstance(codex_payload["attachments"], list)
        assert codex_payload["attachments"][0]["id"] == "FX1"
        assert codex_payload["attachments"][0]["status"] == "downloaded"


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_3_unsupported_invalid_oversized_traversal_and_unauth_dedup_guards(monkeypatch):
    big_chunk = b"x" * 950_000
    utf16_chunk = (b"a\x00" * 475_000)  # 950,000 bytes containing NUL bytes
    oversized_stream = b"a" * (1_048_576 + 128)
    routes = {
        ("files.slack.com", "/bad_utf8.txt"): (200, {"Content-Type": "text/plain"}, b"\xff\xfe\xfd"),
        ("files.slack.com", "/nul.txt"): (200, {"Content-Type": "text/plain"}, b"abc\x00def"),
        ("files.slack.com", "/stream_big.txt"): (200, {"Content-Type": "text/plain", "Content-Length": None}, oversized_stream),
        ("files.slack.com", "/truncated.csv"): (200, {"Content-Type": "text/csv", "Content-Length": "100"}, b"col1,col2\r\n1,2\r\n"),
        ("files.slack.com", "/evil.md"): (200, {"Content-Type": "text/markdown"}, b"safe content"),
        ("files.slack.com", "/ok.txt"): (200, {"Content-Type": "text/plain"}, b"small"),
        ("files.slack.com", "/chunk.txt"): (200, {"Content-Type": "text/plain", "Content-Length": None}, big_chunk),
        ("files.slack.com", "/utf16_chunk.csv"): (200, {"Content-Type": "text/csv", "Content-Length": None}, utf16_chunk),
    }
    with _slack_harness(monkeypatch, routes) as h:
        proc, ch_q = h["start_channel"]("main")

        # Unauthorized user -> zero downloads
        h["send_event"]("ev_unauth", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U_STRANGER",
            "text": "<@U1> stolen", "ts": "1700000020.000100",
            "files": [{"id": "FU", "name": "ok.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/ok.txt"}],
        })

        # Mixed rejections + truncated download + streaming cap without Content-Length + traversal sanitization
        h["send_event"]("ev_mix", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> mixed", "ts": "1700000021.000100",
            "files": [
                {"id": "FPNG", "name": "pic.png", "mimetype": "image/png", "url_private_download": "https://files.slack.com/ok.txt"},
                {"id": "FPDF", "name": "doc.pdf", "mimetype": "application/pdf", "url_private_download": "https://files.slack.com/ok.txt"},
                {"id": "FTOMB", "name": "gone.txt", "mode": "tombstone"},
                {"id": "FBAD", "name": "bad.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/bad_utf8.txt"},
                {"id": "FNUL", "name": "nul.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/nul.txt"},
                {"id": "FDECL", "name": "huge.txt", "mimetype": "text/plain", "size": 2_000_000, "url_private_download": "https://files.slack.com/ok.txt"},
                {"id": "FSTRM", "name": "stream.txt", "mimetype": "text/plain", "size": 10, "url_private_download": "https://files.slack.com/stream_big.txt"},
                {"id": "FTRUNC", "name": "partial.csv", "mimetype": "text/csv", "url_private_download": "https://files.slack.com/truncated.csv"},
                {"id": "FTRAV", "name": "../../evil.md", "mimetype": "text/markdown", "url_private_download": "https://files.slack.com/evil.md"},
            ],
        })
        mix_atts = {a["id"]: a for a in json.loads(ch_q.get(timeout=5)["params"]["meta"]["attachments"])}
        assert mix_atts["FPNG"]["reason"] == "unsupported_type"
        assert mix_atts["FPDF"]["reason"] == "unsupported_type"
        assert mix_atts["FTOMB"]["reason"] == "unsupported_type"
        assert mix_atts["FBAD"]["reason"] == "not_utf8" and "path" not in mix_atts["FBAD"]
        assert mix_atts["FNUL"]["reason"] == "not_utf8" and "path" not in mix_atts["FNUL"]
        assert mix_atts["FDECL"]["reason"] == "too_large"
        assert mix_atts["FSTRM"]["reason"] == "too_large" and "path" not in mix_atts["FSTRM"]
        assert mix_atts["FTRUNC"]["status"] == "error"
        assert mix_atts["FTRUNC"]["reason"] == "download_failed" and "path" not in mix_atts["FTRUNC"]
        assert mix_atts["FTRAV"]["status"] == "downloaded"
        trav_path = Path(mix_atts["FTRAV"]["path"])
        assert trav_path.parent == h["attachments_dir"]
        assert ".." not in trav_path.name and "/" not in trav_path.name
        assert trav_path.read_bytes() == b"safe content"
        assert len(list(h["attachments_dir"].glob("*"))) == 1

        # Duplicate event_id -> zero additional downloads
        with h["req_lock"]:
            before_dup = len(h["requests"])
        h["send_event"]("ev_mix", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> dup", "ts": "1700000021.000100",
            "files": [{"id": "FDUP", "name": "ok.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/ok.txt"}],
        })

        # Per-message count cap (>10)
        h["send_event"]("ev_count", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> many", "ts": "1700000022.000100",
            "files": [
                {"id": f"FM{i}", "name": f"f{i}.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/ok.txt"}
                for i in range(11)
            ],
        })
        count_atts = json.loads(ch_q.get(timeout=5)["params"]["meta"]["attachments"])
        assert len(count_atts) == 11
        assert all(a["status"] == "downloaded" for a in count_atts[:10])
        assert count_atts[10]["status"] == "skipped" and count_atts[10]["reason"] == "too_many_files"

        # Per-message total byte cap without Content-Length (>4 MiB across 5 x 950 KB files)
        h["send_event"]("ev_bytes", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> bytes", "ts": "1700000023.000100",
            "files": [
                {"id": f"FB{i}", "name": f"b{i}.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/chunk.txt"}
                for i in range(5)
            ],
        })
        byte_atts = json.loads(ch_q.get(timeout=5)["params"]["meta"]["attachments"])
        assert [a["status"] for a in byte_atts[:4]] == ["downloaded"] * 4
        assert byte_atts[4]["status"] == "skipped" and byte_atts[4]["reason"] == "message_size_limit"

        # Rejected UTF-16 files still consume the 4 MiB message budget and stop further downloads
        h["send_event"]("ev_utf16_budget", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> utf16", "ts": "1700000024.000100",
            "files": [
                {"id": f"FU16_{i}", "name": f"u{i}.csv", "mimetype": "text/csv", "url_private_download": "https://files.slack.com/utf16_chunk.csv"}
                for i in range(6)
            ],
        })
        utf16_atts = json.loads(ch_q.get(timeout=5)["params"]["meta"]["attachments"])
        assert [a["reason"] for a in utf16_atts[:4]] == ["not_utf8"] * 4
        assert utf16_atts[4]["reason"] == "message_size_limit"
        assert utf16_atts[5]["reason"] == "message_size_limit"

        # Verify unauthorized + declared-oversize + duplicate never hit /ok.txt,
        # and the 6th UTF-16 file never hit the network once the message budget reached 0
        with h["req_lock"]:
            ok_hits = [r for r in h["requests"] if r["path"] == "/ok.txt"]
            utf16_hits = [r for r in h["requests"] if r["path"] == "/utf16_chunk.csv"]
            dup_hits = len(h["requests"]) - before_dup
        assert len(ok_hits) == 10
        assert len(utf16_hits) == 5
        assert dup_hits == 20  # 10 from ev_count + 5 from ev_bytes + 5 from ev_utf16_budget, 0 from duplicate
        proc.terminate()


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_4_checkout_reassignment_during_download_refuses_delivery(monkeypatch):
    download_started = threading.Event()
    release_download = threading.Event()

    def _slow_handler(_handler, _host, _auth):
        download_started.set()
        release_download.wait(timeout=5)
        return (200, {"Content-Type": "text/plain"}, b"secret project A doc")

    routes = {("files.slack.com", "/slow.txt"): _slow_handler}
    with _slack_harness(monkeypatch, routes, sessions=["main"]) as h:
        repo_b = h["root"] / "repo_b"
        _init_repo(repo_b)
        h["send_event"]("ev_inflight", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> confidential", "ts": "1700000030.000100",
            "files": [
                {"id": "FSLOW", "name": "slow.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/slow.txt"},
            ],
        })
        assert download_started.wait(timeout=5)

        # Reassign session "main" from checkout A to repo_b while download is in flight
        _write_slack_toml(h["config_root"], {repo_b: ["main"]})
        wait_b = h["start_wait"]("main", cwd=repo_b)
        release_download.set()

        # Send a follow-up message after reassignment; repo_b must receive ONLY the follow-up
        h["send_event"]("ev_after", {
            "type": "message", "channel": "C1", "user": "U1",
            "text": "<@U1> for repo B", "ts": "1700000031.000100",
        })
        out, _ = wait_b.communicate(timeout=5)
        assert wait_b.returncode == 0
        got = json.loads(out)
        assert got["event_id"] == "ev_after"
        assert "attachments" not in got


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_5_redirect_token_isolation_bounceback_and_unsafe_urls(monkeypatch):
    routes = {
        ("files.slack.com", "/direct.txt"): (200, {"Content-Type": "text/plain"}, b"direct ok"),
        ("files.slack.com", "/to-cdn.txt"): (302, {"Location": "https://cdn.example.test/file.txt"}, b""),
        ("cdn.example.test", "/file.txt"): (200, {"Content-Type": "text/plain"}, b"cdn ok"),
        ("files.slack.com", "/bounce1.txt"): (302, {"Location": "https://cdn.example.test/bounce2.txt"}, b""),
        ("cdn.example.test", "/bounce2.txt"): (302, {"Location": "https://files.slack.com/bounce3.txt"}, b""),
        ("files.slack.com", "/bounce3.txt"): (200, {"Content-Type": "text/plain"}, b"bounce ok"),
        ("files.slack.com", "/downgrade.txt"): (302, {"Location": "http://cdn.example.test/plain.txt"}, b""),
        ("files.slack.com", "/loop"): (302, {"Location": "https://files.slack.com/loop"}, b""),
    }
    with _slack_harness(monkeypatch, routes) as h:
        proc, ch_q = h["start_channel"]("main")
        h["send_event"]("ev_redir", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> redirects", "ts": "1700000040.000100",
            "files": [
                {"id": "FDIR", "name": "direct.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/direct.txt"},
                {"id": "FCDN", "name": "cdn.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/to-cdn.txt"},
                {"id": "FBOUNCE", "name": "bounce.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/bounce1.txt"},
                {"id": "FEVIL", "name": "evil.txt", "mimetype": "text/plain", "url_private_download": "https://evil.example.test/secret.txt"},
                {"id": "FDOWN", "name": "down.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/downgrade.txt"},
                {"id": "FLOOP", "name": "loop.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/loop"},
            ],
        })
        atts = {a["id"]: a for a in json.loads(ch_q.get(timeout=5)["params"]["meta"]["attachments"])}
        assert atts["FDIR"]["status"] == "downloaded"
        assert atts["FCDN"]["status"] == "downloaded" and Path(atts["FCDN"]["path"]).read_bytes() == b"cdn ok"
        assert atts["FBOUNCE"]["status"] == "downloaded" and Path(atts["FBOUNCE"]["path"]).read_bytes() == b"bounce ok"
        assert atts["FEVIL"]["status"] == "skipped" and atts["FEVIL"]["reason"] == "unsafe_url"
        assert atts["FDOWN"]["status"] == "skipped" and atts["FDOWN"]["reason"] == "unsafe_url"
        assert atts["FLOOP"]["status"] == "error" and atts["FLOOP"]["reason"] == "redirect_limit"

        with h["req_lock"]:
            by_req = {(r["host"], r["path"]): r["auth"] for r in h["requests"]}
            hosts_hit = {r["host"] for r in h["requests"]}
            loop_hits = [r for r in h["requests"] if r["path"] == "/loop"]

        assert by_req[("files.slack.com", "/direct.txt")] == "Bearer xoxb-U1"
        assert by_req[("files.slack.com", "/to-cdn.txt")] == "Bearer xoxb-U1"
        assert by_req[("cdn.example.test", "/file.txt")] is None
        assert by_req[("files.slack.com", "/bounce1.txt")] == "Bearer xoxb-U1"
        assert by_req[("cdn.example.test", "/bounce2.txt")] is None
        assert by_req[("files.slack.com", "/bounce3.txt")] is None
        assert "evil.example.test" not in hosts_hit
        assert ("cdn.example.test", "/plain.txt") not in by_req
        assert len(loop_hits) == 6  # initial + MAX_REDIRECTS (5)
        proc.terminate()


@pytest.mark.platform
def test_6_private_binary_write_preserves_crlf_and_prunes_retention(tmp_path):
    script = """
import os, stat, sys, time
from pathlib import Path
from forge import slack_files
from forge.adapters import slack_files as canonical_slack_files

assert slack_files is canonical_slack_files
assert slack_files.RETENTION_MAX_AGE_SECONDS == canonical_slack_files.RETENTION_MAX_AGE_SECONDS
root = Path(sys.argv[1])
folder = slack_files.attachments_dir(root)
assert folder == canonical_slack_files.attachments_dir(root)
payload = b"a,b\\r\\n1,2\\r\\n"
dest = folder / slack_files._safe_filename("F1", "../../CON.csv")
assert dest.parent == folder
assert ".." not in dest.name
slack_files._write_private_bytes(dest, payload)
assert dest.read_bytes() == payload
if os.name == "posix":
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600
old_file = folder / "F0-00000000-old.txt"
slack_files._write_private_bytes(old_file, b"stale")
old_mtime = time.time() - slack_files.RETENTION_MAX_AGE_SECONDS - 60
os.utime(old_file, (old_mtime, old_mtime))
slack_files._prune_attachments(folder)
assert not old_file.exists()
assert dest.exists()
"""
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join((str(SOURCE), os.environ.get("PYTHONPATH", ""))),
    }
    res = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        env=env, capture_output=True, text=True, timeout=10,
    )
    assert res.returncode == 0, res.stderr


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_7_failed_codex_delivery_does_not_restore_receipt_to_replacement_checkout(monkeypatch, tmp_path):
    started = tmp_path / "codex_started"
    release = tmp_path / "codex_release"
    blocking_fail_codex = (
        f"#!/bin/sh\n"
        f"touch {json.dumps(str(started))}\n"
        f"i=0\n"
        f"while [ ! -f {json.dumps(str(release))} ] && [ $i -lt 500 ]; do\n"
        f"  sleep 0.02\n"
        f"  i=$((i + 1))\n"
        f"done\n"
        f"exit 1\n"
    )
    routes = {
        ("files.slack.com", "/secret.md"): (200, {"Content-Type": "text/markdown"}, b"# Confidential A\n"),
    }
    with _slack_harness(monkeypatch, routes, sessions=["main"], codex_script=blocking_fail_codex) as h:
        repo_b = h["root"] / "repo_b"
        _init_repo(repo_b)

        # 1. Queue an attachment receipt for checkout A while unarmed
        h["send_event"]("ev_secret_a", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "<@U1> secret for A", "ts": "1700000050.000100",
            "files": [
                {"id": "FSEC", "name": "secret.md", "mimetype": "text/markdown", "url_private_download": "https://files.slack.com/secret.md"},
            ],
        })
        deadline = time.monotonic() + 5.0
        slack_dir = h["config_root"] / "forge" / "slack"
        while time.monotonic() < deadline:
            pending_files = list(slack_dir.glob("pending-*.json"))
            if pending_files and "ev_secret_a" in pending_files[0].read_text(encoding="utf-8"):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("Timed out waiting for queued attachment receipt in pending file")

        # 2. Bind Codex from checkout A; fake codex blocks before failing
        bind_proc = subprocess.Popen(
            [sys.executable, "-m", "forge.slack", "bind", "main", "--thread", str(uuid.uuid4())],
            cwd=h["checkout"], env=h["base_env"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            _wait_for_path(started)

            # 3. While Codex delivery is blocked, reassign session "main" to repo_b and force reload
            _write_slack_toml(h["config_root"], {repo_b: ["main"]})
            status_res = subprocess.run(
                [sys.executable, "-m", "forge.slack", "status", "--json"],
                cwd=repo_b, env=h["base_env"], capture_output=True, text=True, timeout=5,
            )
            assert status_res.returncode == 0

            # 4. Release fake codex so delivery fails and hits the restoration path
            release.touch()
            bind_proc.communicate(timeout=5)
            assert bind_proc.returncode != 0
        finally:
            if bind_proc.poll() is None:
                bind_proc.kill()
                bind_proc.wait(timeout=3)

        # 5. Replacement checkout B must NOT receive checkout A's restored attachment receipt
        wait_b = h["start_wait"]("main", cwd=repo_b)
        h["send_event"]("ev_after_codex", {
            "type": "message", "channel": "C1", "user": "U1",
            "text": "<@U1> clean message for B", "ts": "1700000051.000100",
        })
        out, _ = wait_b.communicate(timeout=5)
        assert wait_b.returncode == 0
        got = json.loads(out)
        assert got["event_id"] == "ev_after_codex"
        assert "attachments" not in got


@pytest.mark.platform
@pytest.mark.skipif(os.name != "posix", reason="The local inbox uses owner-only Unix sockets")
def test_8_captionless_file_share_routing_in_tracked_threads(monkeypatch):
    routes = {
        ("files.slack.com", "/human_empty.md"): (200, {"Content-Type": "text/markdown"}, b"# From human empty\n"),
        ("files.slack.com", "/human_none.txt"): (200, {"Content-Type": "text/plain"}, b"from human omitted\n"),
        ("files.slack.com", "/bot_share.md"): (200, {"Content-Type": "text/markdown"}, b"# From teammate bot\n"),
        ("files.slack.com", "/ignored.txt"): (200, {"Content-Type": "text/plain"}, b"must not download\n"),
    }
    ignored_file = [
        {"id": "FIGN", "name": "ignored.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/ignored.txt"},
    ]
    tracked_thread = "1700000100.000100"
    ambiguous_thread = "1700000150.000100"
    with _slack_harness(
        monkeypatch, routes, sessions=["main", "other"], bots={"B1": "U1", "B2": "U2"},
    ) as h:
        # 1. Establish a tracked thread on "main"
        wait_start = h["start_wait"]("main")
        h["send_event"]("ev_start", {
            "type": "message", "channel": "C1", "user": "U1",
            "text": "<@U1> main: start tracked thread", "ts": tracked_thread,
        })
        out, _ = wait_start.communicate(timeout=5)
        assert wait_start.returncode == 0
        assert json.loads(out)["event_id"] == "ev_start"

        # Mark a second thread ambiguous via broadcast
        wait_bcast = h["start_wait"]("main")
        h["send_event"]("ev_bcast", {
            "type": "message", "channel": "C1", "user": "U1",
            "text": "forge-all everyone check this", "ts": ambiguous_thread,
        })
        out, _ = wait_bcast.communicate(timeout=5)
        assert wait_bcast.returncode == 0
        assert json.loads(out)["event_id"] == "ev_bcast"

        # 2. Negative controls: top-level, untracked, ambiguous, unauthorized, unattributed own-bot,
        # same-session own-bot echo, and non-file empty text must wake nobody and trigger zero downloads.
        h["send_event"]("ev_top_level", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "", "ts": "1700000101.000100", "files": ignored_file,
        })
        h["send_event"]("ev_untracked", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "", "ts": "1700000102.000100", "thread_ts": "1700000099.000100", "files": ignored_file,
        })
        h["send_event"]("ev_ambiguous", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "", "ts": "1700000151.000100", "thread_ts": ambiguous_thread, "files": ignored_file,
        })
        h["send_event"]("ev_unauth", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U_STRANGER",
            "text": "", "ts": "1700000103.000100", "thread_ts": tracked_thread, "files": ignored_file,
        })
        h["send_event"]("ev_own_bot_unattr", {
            "type": "message", "subtype": "file_share", "channel": "C1", "bot_id": "B1",
            "text": "", "ts": "1700000104.000100", "thread_ts": tracked_thread, "files": ignored_file,
        })
        h["send_event"]("ev_own_bot_same_session", {
            "type": "message", "subtype": "file_share", "channel": "C1", "bot_id": "B1",
            "text": "", "ts": "1700000105.000100", "thread_ts": tracked_thread, "files": ignored_file,
            "blocks": [{"type": "context", "block_id": "forge:U1:main", "elements": []}],
        })
        h["send_event"]("ev_plain_empty", {
            "type": "message", "channel": "C1", "user": "U1",
            "text": "", "ts": "1700000106.000100", "thread_ts": tracked_thread,
        })

        # 3. Trusted human captionless file_share with text == ""
        wait_1 = h["start_wait"]("main")
        h["send_event"]("ev_human_empty", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "", "ts": "1700000110.000100", "thread_ts": tracked_thread,
            "files": [
                {"id": "FH1", "name": "human_empty.md", "mimetype": "text/markdown", "url_private_download": "https://files.slack.com/human_empty.md"},
            ],
        })
        out1, _ = wait_1.communicate(timeout=5)
        assert wait_1.returncode == 0
        rec1 = json.loads(out1)
        assert rec1["event_id"] == "ev_human_empty"
        assert rec1["via"] == "thread_follow"
        assert rec1["kind"] == "ask"
        assert rec1["text"] == ""
        assert rec1["sender"] == "U1"
        assert len(rec1["attachments"]) == 1
        assert rec1["attachments"][0]["status"] == "downloaded"
        assert Path(rec1["attachments"][0]["path"]).read_bytes() == b"# From human empty\n"

        # 4. Trusted human captionless file_share with omitted text
        wait_2 = h["start_wait"]("main")
        h["send_event"]("ev_human_none", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "ts": "1700000111.000100", "thread_ts": tracked_thread,
            "files": [
                {"id": "FH2", "name": "human_none.txt", "mimetype": "text/plain", "url_private_download": "https://files.slack.com/human_none.txt"},
            ],
        })
        out2, _ = wait_2.communicate(timeout=5)
        assert wait_2.returncode == 0
        rec2 = json.loads(out2)
        assert rec2["event_id"] == "ev_human_none"
        assert rec2["via"] == "thread_follow"
        assert rec2["kind"] == "ask"
        assert rec2["text"] == ""
        assert len(rec2["attachments"]) == 1
        assert rec2["attachments"][0]["status"] == "downloaded"
        assert Path(rec2["attachments"][0]["path"]).read_bytes() == b"from human omitted\n"

        # 5. Trusted human captionless file_share with empty files -> attachment_tip only
        wait_3 = h["start_wait"]("main")
        h["send_event"]("ev_human_empty_files", {
            "type": "message", "subtype": "file_share", "channel": "C1", "user": "U1",
            "text": "", "ts": "1700000112.000100", "thread_ts": tracked_thread, "files": [],
        })
        out3, _ = wait_3.communicate(timeout=5)
        assert wait_3.returncode == 0
        rec3 = json.loads(out3)
        assert rec3["event_id"] == "ev_human_empty_files"
        assert rec3["via"] == "thread_follow"
        assert rec3["kind"] == "ask"
        assert rec3["text"] == ""
        assert "attachments" not in rec3
        assert rec3["attachment_tip"] == EXPECTED_TIP

        # 6. Listed teammate bot captionless file_share in tracked thread
        wait_4 = h["start_wait"]("main")
        h["send_event"]("ev_bot_share", {
            "type": "message", "subtype": "file_share", "channel": "C1", "bot_id": "B2",
            "ts": "1700000113.000100", "thread_ts": tracked_thread,
            "files": [
                {"id": "FBOT1", "name": "bot_share.md", "mimetype": "text/markdown", "url_private_download": "https://files.slack.com/bot_share.md"},
            ],
        })
        out4, _ = wait_4.communicate(timeout=5)
        assert wait_4.returncode == 0
        rec4 = json.loads(out4)
        assert rec4["event_id"] == "ev_bot_share"
        assert rec4["via"] == "thread_follow"
        assert rec4["kind"] == "ask"
        assert rec4["text"] == ""
        assert rec4["sender"] == "U2"
        assert len(rec4["attachments"]) == 1
        assert rec4["attachments"][0]["status"] == "downloaded"
        assert Path(rec4["attachments"][0]["path"]).read_bytes() == b"# From teammate bot\n"

        # 7. Zero downloads triggered by any ignored captionless event
        with h["req_lock"]:
            ignored_hits = [r for r in h["requests"] if r["path"] == "/ignored.txt"]
        assert ignored_hits == []


def test_9_manifest_includes_files_read():
    # Test-audit:
    # 1. Protects the shipped Slack app manifest contract including files:read.
    # 2. Removing files:read from slack-app-manifest.json breaks new app setup.
    # 3. Closest existing test: none in test_slack_files.py; new cross-platform manifest test.
    # 4. No production seam needed; invokes the real forge-slack CLI entry point.
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SOURCE) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, "-m", "forge.slack", "manifest"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    manifest = json.loads(proc.stdout)
    assert "files:read" in manifest["oauth_config"]["scopes"]["bot"]
