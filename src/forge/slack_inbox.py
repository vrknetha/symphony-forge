"""The owner-only local inbox shared by all of a person's Slack sessions."""
from collections import deque
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import subprocess
from threading import Event, Lock, Thread

REARM_QUEUE_LIMIT = 64
CODEX_FAILURE_WORDS = ("warning", "failed", "not resumed", "could not resume", "did not resume")


def private(path: Path, info: os.stat_result, kind: int, mode: int) -> None:
    if (info.st_uid != os.getuid() or stat.S_IFMT(info.st_mode) != kind
            or stat.S_IMODE(info.st_mode) != mode):
        raise ValueError(f"{path} must belong to the current user and have mode {mode:04o}.")


def inbox(directory: Path, user: str) -> Path:
    key = hashlib.sha256(json.dumps([user]).encode()).hexdigest()[:16]
    slack_dir = directory / "slack"
    slack_dir.mkdir(mode=0o700, exist_ok=True)
    private(slack_dir, slack_dir.lstat(), stat.S_IFDIR, 0o700)
    return slack_dir / f"{key}.sock"


@contextmanager
def exclusive(path: Path):
    import fcntl

    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as lock:
        private(path, os.fstat(lock.fileno()), stat.S_IFREG, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("That Slack listener is already running.") from None
        yield


@contextmanager
def open_inbox(path: Path):
    with exclusive(path.with_suffix(".lock")), socket.socket(socket.AF_UNIX) as server:
        if path.exists():
            private(path, path.lstat(), stat.S_IFSOCK, 0o600)
            path.unlink()
        server.bind(str(path))
        try:
            path.chmod(0o600)
            server.listen()
            yield server
        finally:
            path.unlink(missing_ok=True)


def deliver_codex(thread: str, message: dict, checkout: str) -> bool:
    codex = shutil.which("codex")
    if not codex:
        return False
    try:
        result = subprocess.run(
            [codex, "queue", "--thread", thread, "--message", json.dumps(message),
             "--resume", "-C", checkout],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0 or result.stderr.strip():
        return False
    lowered = result.stdout.lower()
    return not any(word in lowered for word in CODEX_FAILURE_WORDS)


class LocalInbox:
    """Route incoming Slack receipts to open Claude sessions and Codex threads."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._waiters: dict[tuple[str, str], dict] = {}
        self._rearming: set[tuple[str, str]] = set()
        self._queues: dict[tuple[str, str], deque] = {}
        self._codex: dict[tuple[str, str], tuple[str, str]] = {}

    def serve(self, server: socket.socket, stop: Event) -> None:
        server.settimeout(0.25)
        try:
            while not stop.is_set():
                try:
                    connection, _ = server.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                Thread(target=self._handle, args=(connection,), daemon=True).start()
        finally:
            with self._lock:
                active = list(self._waiters.values())
                self._waiters.clear()
            for waiter in active:
                try:
                    waiter["conn"].close()
                except OSError:
                    pass

    def _send(self, connection: socket.socket, payload: dict) -> None:
        connection.sendall(json.dumps(payload).encode() + b"\n")

    def _handle(self, connection: socket.socket) -> None:
        key = None
        waiter = None
        action = None
        try:
            connection.settimeout(2)
            with connection.makefile("rb") as stream:
                line = stream.readline()
            if not line:
                return
            request = json.loads(line)
            action = request.get("action")
            channel = request.get("channel")
            session = request.get("session")
            if not (isinstance(channel, str) and channel and isinstance(session, str) and session):
                self._send(connection, {"ok": False, "error": "Invalid Slack session request."})
                return
            key = (channel, session)
            if action == "bind":
                thread = request.get("thread")
                checkout = request.get("checkout")
                if not (isinstance(thread, str) and thread and isinstance(checkout, str) and checkout):
                    self._send(connection, {"ok": False, "error": "Set a Codex thread ID to bind."})
                    return
                with self._lock:
                    if key in self._waiters:
                        self._send(connection, {"ok": False, "error": "That Slack session is already waiting."})
                        return
                    self._codex[key] = (thread, checkout)
                    self._rearming.discard(key)
                    self._queues.pop(key, None)
                self._send(connection, {"ok": True})
                return
            if action not in ("wait", "channel"):
                self._send(connection, {"ok": False, "error": "Unknown Slack inbox action."})
                return
            connection.settimeout(None)
            with self._lock:
                if key in self._waiters:
                    self._send(connection, {"ok": False, "error": "That Slack session is already waiting."})
                    return
                self._codex.pop(key, None)
                self._send(connection, {"ok": True})
                queued = self._queues.get(key)
                if action == "wait" and queued:
                    message = queued.popleft()
                    self._rearming.add(key)
                    self._send(connection, {"message": message})
                    try:
                        connection.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    return
                if action == "channel" and queued:
                    while queued:
                        self._send(connection, {"message": queued.popleft()})
                    self._queues.pop(key, None)
                self._rearming.discard(key)
                waiter = {"conn": connection, "mode": action, "delivered": False}
                self._waiters[key] = waiter
            while True:
                if not connection.recv(1):
                    break
        except (OSError, ValueError):
            pass
        finally:
            if key is not None and waiter is not None:
                with self._lock:
                    if self._waiters.get(key) is waiter:
                        del self._waiters[key]
                    if action == "wait" and not waiter["delivered"]:
                        self._rearming.discard(key)
                        self._queues.pop(key, None)
            try:
                connection.close()
            except OSError:
                pass

    def deliver(self, channel: str, session: str, message: dict) -> bool:
        key = (channel, session)
        codex_target = None
        with self._lock:
            waiter = self._waiters.get(key)
            if waiter is not None:
                try:
                    self._send(waiter["conn"], {"message": message})
                    if waiter["mode"] == "wait":
                        self._waiters.pop(key, None)
                        waiter["delivered"] = True
                        self._rearming.add(key)
                        try:
                            waiter["conn"].shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                    return True
                except OSError:
                    self._waiters.pop(key, None)
                    return False
            if key in self._rearming:
                self._queues.setdefault(key, deque(maxlen=REARM_QUEUE_LIMIT)).append(message)
                return True
            if key in self._codex:
                codex_target = self._codex[key]
            else:
                return True
        thread, checkout = codex_target
        return deliver_codex(thread, message, checkout)


def _connect(path: Path, request: dict) -> tuple[socket.socket, object]:
    if not path.exists():
        raise ValueError("Start forge-slack listen before connecting a session.")
    private(path, path.lstat(), stat.S_IFSOCK, 0o600)
    connection = socket.socket(socket.AF_UNIX)
    try:
        connection.settimeout(2)
        connection.connect(str(path))
        connection.sendall(json.dumps(request).encode() + b"\n")
        stream = connection.makefile("rb")
        reply_line = stream.readline()
        if not reply_line:
            raise ValueError("The Slack listener closed the connection.")
        reply = json.loads(reply_line)
        if not reply.get("ok"):
            raise ValueError(reply.get("error") or "Could not connect to the Slack listener.")
        connection.settimeout(None)
        return connection, stream
    except (FileNotFoundError, ConnectionRefusedError):
        connection.close()
        raise ValueError("Start forge-slack listen before connecting a session.") from None
    except Exception:
        connection.close()
        raise


def wait_one(path: Path, channel: str, session: str, *, on_armed=None) -> dict:
    connection, stream = _connect(path, {"action": "wait", "channel": channel, "session": session})
    try:
        if on_armed is not None:
            on_armed()
        with stream:
            line = stream.readline()
            if not line:
                raise ValueError("The Slack listener stopped before a message arrived.")
            return json.loads(line)["message"]
    finally:
        connection.close()


def bind_codex(path: Path, channel: str, session: str, thread: str, checkout: str) -> None:
    connection, stream = _connect(
        path,
        {"action": "bind", "channel": channel, "session": session,
         "thread": thread, "checkout": checkout},
    )
    try:
        stream.close()
    finally:
        connection.close()


@contextmanager
def open_channel(path: Path, channel: str, session: str):
    connection, stream = _connect(path, {"action": "channel", "channel": channel, "session": session})
    try:
        with stream:
            yield stream
    finally:
        connection.close()
