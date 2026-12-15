"""The owner-only local inbox shared by all of a person's Slack sessions."""
from collections import deque
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import queue
import select
import shutil
import socket
import stat
import subprocess
from threading import Event, Lock, Thread
import uuid

REARM_QUEUE_LIMIT = 64
CHANNEL_OUTBOX_LIMIT = 64
WRITE_TIMEOUT = 2.0
CODEX_FAILURE_WORDS = ("warning", "failed", "not resumed", "could not resume", "did not resume")


def private(path: Path, info: os.stat_result, kind: int, mode: int) -> None:
    if (info.st_uid != os.getuid() or stat.S_IFMT(info.st_mode) != kind
            or stat.S_IMODE(info.st_mode) != mode):
        raise ValueError(f"{path} must belong to the current user and have mode {mode:04o}.")


def validate_thread_uuid(thread: str) -> str:
    try:
        parsed = uuid.UUID(thread)
    except (ValueError, AttributeError, TypeError):
        raise ValueError(
            "Pass a Codex thread UUID via --thread or CODEX_THREAD_ID "
            "(session names can match another project)."
        ) from None
    canonical = str(parsed)
    if canonical != thread.lower():
        raise ValueError(
            "Pass a Codex thread UUID via --thread or CODEX_THREAD_ID "
            "(session names can match another project)."
        )
    return canonical


def _slack_dir(directory: Path) -> Path:
    slack_dir = directory / "slack"
    slack_dir.mkdir(mode=0o700, exist_ok=True)
    private(slack_dir, slack_dir.lstat(), stat.S_IFDIR, 0o700)
    return slack_dir


def inbox(directory: Path, user: str) -> Path:
    key = hashlib.sha256(json.dumps([user]).encode()).hexdigest()[:16]
    return _slack_dir(directory) / f"{key}.sock"


def bindings_file(directory: Path, user: str) -> Path:
    key = hashlib.sha256(json.dumps([user]).encode()).hexdigest()[:16]
    return _slack_dir(directory) / f"bindings-{key}.json"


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


def _write_codex_receipt(directory: Path, message: dict) -> Path:
    codex_dir = _slack_dir(directory) / "codex"
    codex_dir.mkdir(mode=0o700, exist_ok=True)
    private(codex_dir, codex_dir.lstat(), stat.S_IFDIR, 0o700)
    receipt_path = codex_dir / f"{uuid.uuid4()}.json"
    fd = os.open(receipt_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        private(receipt_path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
        json.dump(message, handle, indent=2)
        handle.write("\n")
    return receipt_path


def deliver_codex(directory: Path, session: str, thread: str, message: dict, checkout: str) -> str:
    try:
        thread = validate_thread_uuid(thread)
    except ValueError:
        return "failed"
    codex = shutil.which("codex")
    if not codex:
        return "failed"
    try:
        receipt_path = _write_codex_receipt(directory, message)
    except (OSError, ValueError):
        return "failed"
    prompt = (
        f"New Slack message for session {session}. "
        f"Read the JSON receipt in {receipt_path} and remove that file when done."
    )
    try:
        result = subprocess.run(
            [codex, "queue", "--thread", thread, "--message", prompt, "--resume", "-C", checkout],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        receipt_path.unlink(missing_ok=True)
        return "failed"
    if result.returncode != 0:
        receipt_path.unlink(missing_ok=True)
        return "failed"
    if result.stderr.strip():
        return "queued_unresumed"
    lowered = result.stdout.lower()
    if any(word in lowered for word in CODEX_FAILURE_WORDS):
        return "queued_unresumed"
    return "delivered"


def _encode(payload: dict) -> bytes:
    return json.dumps(payload).encode() + b"\n"


def _send_bounded(connection: socket.socket, payload: dict) -> None:
    connection.settimeout(WRITE_TIMEOUT)
    connection.sendall(_encode(payload))


class LocalInbox:
    """Route incoming Slack receipts to open Claude sessions and Codex threads."""

    def __init__(self, directory: Path, user: str, allowed_sessions: dict[str, list[str]],
                 *, on_delivered=None, on_failed=None) -> None:
        self._directory = directory
        self._bindings_path = bindings_file(directory, user)
        self._lock = Lock()
        self._logger = logging.getLogger("forge.slack")
        self._on_delivered = on_delivered
        self._on_failed = on_failed
        self._waiters: dict[tuple[str, str], dict] = {}
        self._rearming: set[tuple[str, str]] = set()
        self._queues: dict[tuple[str, str], deque] = {}
        self._dropped: dict[tuple[str, str], int] = {}
        self._codex: dict[tuple[str, str], tuple[str, str]] = {}
        self._stop = Event()
        self._load_bindings(allowed_sessions)

    def _notify(self, callback, message: dict) -> None:
        if callback is None:
            return
        channel = message.get("channel")
        ts = message.get("ts")
        if isinstance(channel, str) and channel and isinstance(ts, str) and ts:
            try:
                callback(channel, ts)
            except Exception:
                self._logger.warning("Slack delivery callback failed.")

    def _notify_delivered(self, message: dict) -> None:
        self._notify(self._on_delivered, message)

    def _notify_failed(self, message: dict) -> None:
        self._notify(self._on_failed, message)

    def _load_bindings(self, allowed_sessions: dict[str, list[str]]) -> None:
        if not self._bindings_path.exists():
            return
        fd = os.open(self._bindings_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            private(self._bindings_path, os.fstat(stream.fileno()), stat.S_IFREG, 0o600)
            try:
                raw = json.load(stream)
            except ValueError:
                return
        if not isinstance(raw, dict):
            return
        for channel, entries in raw.items():
            if channel not in allowed_sessions or not isinstance(entries, dict):
                continue
            for session, target in entries.items():
                if session not in allowed_sessions[channel] or not isinstance(target, dict):
                    continue
                thread, checkout = target.get("thread"), target.get("checkout")
                if not (isinstance(thread, str) and isinstance(checkout, str) and checkout):
                    continue
                try:
                    canonical = validate_thread_uuid(thread)
                except ValueError:
                    continue
                self._codex[(channel, session)] = (canonical, checkout)

    def _save_bindings_locked(self, bindings: dict[tuple[str, str], tuple[str, str]]) -> None:
        data: dict[str, dict[str, dict[str, str]]] = {}
        for (channel, session), (thread, checkout) in bindings.items():
            data.setdefault(channel, {})[session] = {"thread": thread, "checkout": checkout}
        parent = self._bindings_path.parent
        temp_path = parent / f".bindings-{uuid.uuid4().hex}.tmp"
        fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                private(temp_path, os.fstat(handle.fileno()), stat.S_IFREG, 0o600)
                json.dump(data, handle, indent=2)
                handle.write("\n")
            os.replace(temp_path, self._bindings_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

    def serve(self, server: socket.socket, stop: Event) -> None:
        self._stop = stop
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
                waiter["closed"].set()
                outbox = waiter.get("outbox")
                if outbox is not None:
                    try:
                        outbox.put_nowait(None)
                    except queue.Full:
                        pass
                try:
                    waiter["conn"].close()
                except OSError:
                    pass

    def _drain_failed_outbox(self, outbox: queue.Queue) -> None:
        while True:
            try:
                entry = outbox.get_nowait()
            except queue.Empty:
                return
            if entry is None:
                continue
            _, notify_item = entry
            if notify_item is not None:
                self._notify_failed(notify_item)

    def _write_channel(self, key: tuple[str, str], waiter: dict) -> None:
        connection = waiter["conn"]
        outbox = waiter["outbox"]
        current_item = None
        try:
            while not waiter["closed"].is_set():
                try:
                    entry = outbox.get(timeout=0.25)
                except queue.Empty:
                    continue
                if entry is None:
                    break
                chunk, current_item = entry
                connection.settimeout(WRITE_TIMEOUT)
                connection.sendall(chunk)
                if current_item is not None:
                    self._notify_delivered(current_item)
                    current_item = None
        except (OSError, TimeoutError):
            waiter["closed"].set()
            with self._lock:
                if self._waiters.get(key) is waiter:
                    del self._waiters[key]
            self._logger.warning(
                "Slack local channel for session %s stalled and was disconnected.", key[1],
            )
            try:
                connection.close()
            except OSError:
                pass
            if current_item is not None:
                self._notify_failed(current_item)
                current_item = None
        finally:
            self._drain_failed_outbox(outbox)

    def _wait_disconnect(self, connection: socket.socket, waiter: dict) -> None:
        while not self._stop.is_set() and not waiter["closed"].is_set():
            try:
                readable, _, _ = select.select([connection], [], [], 0.25)
            except (OSError, ValueError):
                return
            if not readable:
                continue
            try:
                if not connection.recv(1):
                    return
            except (OSError, TimeoutError):
                return

    def _handle_bind(self, connection: socket.socket, key: tuple[str, str], request: dict) -> None:
        thread = request.get("thread")
        checkout = request.get("checkout")
        replace = bool(request.get("replace"))
        if not (isinstance(thread, str) and isinstance(checkout, str) and checkout):
            _send_bounded(connection, {"ok": False, "error": "Set a Codex thread UUID to bind."})
            return
        try:
            canonical = validate_thread_uuid(thread)
        except ValueError as error:
            _send_bounded(connection, {"ok": False, "error": str(error)})
            return
        error = None
        with self._lock:
            if key in self._waiters:
                error = "That Slack session is already waiting in Claude. Close it before binding Codex."
            elif key in self._rearming and not replace:
                error = "That Slack session is waiting for Claude to re-arm. Pass --replace to hand it over to Codex."
            else:
                existing = self._codex.get(key)
                if existing is not None and existing[0] != canonical and not replace:
                    error = "That Slack session is already bound to another Codex thread. Pass --replace to switch threads."
                else:
                    proposed = dict(self._codex)
                    proposed[key] = (canonical, checkout)
                    try:
                        self._save_bindings_locked(proposed)
                    except (OSError, ValueError):
                        error = (
                            "Could not save the Codex binding file. "
                            "Pending messages were kept; check permissions and retry."
                        )
                    else:
                        pending = list(self._queues.pop(key, ()))
                        dropped = self._dropped.pop(key, 0)
                        self._rearming.discard(key)
                        self._codex = proposed
        if error is not None:
            _send_bounded(connection, {"ok": False, "error": error})
            return
        delivered_pending = 0
        queued_unresumed = 0
        for index, item in enumerate(pending):
            status = deliver_codex(self._directory, key[1], canonical, item, checkout)
            if status == "delivered":
                delivered_pending += 1
                self._notify_delivered(item)
            elif status == "queued_unresumed":
                queued_unresumed += 1
                self._notify_failed(item)
            else:
                with self._lock:
                    restored = deque(pending[index:])
                    if key in self._queues:
                        restored.extend(self._queues[key])
                    self._queues[key] = restored
                self._notify_failed(item)
                _send_bounded(connection, {
                    "ok": False,
                    "error": (
                        f"Bound Codex thread {canonical}, but delivering a pending message failed. "
                        "Pending messages were kept; check Codex and retry."
                    ),
                })
                return
        _send_bounded(connection, {
            "ok": True,
            "delivered_pending": delivered_pending,
            "queued_unresumed": queued_unresumed,
            "dropped_before": dropped,
            "thread": canonical,
        })

    def _handle(self, connection: socket.socket) -> None:
        key = None
        waiter = None
        action = None
        try:
            connection.settimeout(WRITE_TIMEOUT)
            with connection.makefile("rb") as stream:
                line = stream.readline()
            if not line:
                return
            request = json.loads(line)
            action = request.get("action")
            channel = request.get("channel")
            session = request.get("session")
            replace = bool(request.get("replace"))
            if not (isinstance(channel, str) and channel and isinstance(session, str) and session):
                _send_bounded(connection, {"ok": False, "error": "Invalid Slack session request."})
                return
            key = (channel, session)
            if action == "bind":
                self._handle_bind(connection, key, request)
                return
            if action not in ("wait", "channel"):
                _send_bounded(connection, {"ok": False, "error": "Unknown Slack inbox action."})
                return
            immediate_message = None
            dropped = 0
            error = None
            with self._lock:
                if key in self._waiters:
                    error = "That Slack session is already waiting."
                elif key in self._codex and not replace:
                    error = "That Slack session is bound to a Codex thread. Pass --replace to take it over."
                else:
                    if key in self._codex:
                        proposed = {k: v for k, v in self._codex.items() if k != key}
                        try:
                            self._save_bindings_locked(proposed)
                        except (OSError, ValueError):
                            error = (
                                "Could not update the Codex binding file. "
                                "The existing binding and pending messages were kept."
                            )
                        else:
                            self._codex = proposed
                    if error is None:
                        dropped = self._dropped.pop(key, 0)
                        queued = self._queues.get(key)
                        if action == "wait" and queued:
                            immediate_message = queued.popleft()
                            if not queued:
                                self._queues.pop(key, None)
                            self._rearming.add(key)
                        elif action == "wait":
                            self._rearming.discard(key)
                            waiter = {
                                "conn": connection, "mode": "wait", "delivered": False,
                                "ready": Event(), "closed": Event(),
                            }
                            self._waiters[key] = waiter
                        else:
                            self._rearming.discard(key)
                            channel_pending = list(self._queues.pop(key, ()))
                            outbox: queue.Queue[tuple[bytes, dict | None] | None] = queue.Queue(
                                maxsize=max(CHANNEL_OUTBOX_LIMIT, len(channel_pending) + 2),
                            )
                            outbox.put_nowait((_encode({"ok": True, "dropped_before": dropped}), None))
                            for item in channel_pending:
                                outbox.put_nowait((_encode({"message": item}), item))
                            waiter = {
                                "conn": connection, "mode": "channel", "delivered": False,
                                "outbox": outbox, "closed": Event(),
                            }
                            self._waiters[key] = waiter
            if error is not None:
                _send_bounded(connection, {"ok": False, "error": error})
                return
            if immediate_message is not None:
                try:
                    _send_bounded(connection, {"ok": True, "dropped_before": dropped})
                    _send_bounded(connection, {"message": immediate_message})
                except (OSError, TimeoutError):
                    with self._lock:
                        self._queues.setdefault(key, deque()).appendleft(immediate_message)
                        if dropped:
                            self._dropped[key] = self._dropped.get(key, 0) + dropped
                    return
                self._notify_delivered(immediate_message)
                try:
                    connection.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                return
            if action == "wait":
                try:
                    _send_bounded(connection, {"ok": True, "dropped_before": dropped})
                except (OSError, TimeoutError):
                    waiter["closed"].set()
                    return
                finally:
                    waiter["ready"].set()
                self._wait_disconnect(connection, waiter)
            else:
                writer = Thread(target=self._write_channel, args=(key, waiter), daemon=True)
                writer.start()
                self._wait_disconnect(connection, waiter)
                waiter["closed"].set()
                try:
                    waiter["outbox"].put_nowait(None)
                except queue.Full:
                    pass
                writer.join(timeout=WRITE_TIMEOUT + 0.5)
        except (OSError, ValueError, TimeoutError):
            pass
        finally:
            if key is not None and waiter is not None:
                with self._lock:
                    if self._waiters.get(key) is waiter:
                        del self._waiters[key]
                    if action == "wait" and not waiter["delivered"]:
                        self._rearming.discard(key)
                        self._queues.pop(key, None)
                        self._dropped.pop(key, None)
            try:
                connection.close()
            except OSError:
                pass

    def deliver(self, channel: str, session: str, message: dict) -> tuple[str, str | None]:
        key = (channel, session)
        wait_target = None
        codex_target = None
        stale_conn = None
        dropped_overflow = None
        with self._lock:
            waiter = self._waiters.get(key)
            if waiter is not None:
                if waiter["mode"] == "wait":
                    self._waiters.pop(key, None)
                    waiter["delivered"] = True
                    self._rearming.add(key)
                    wait_target = waiter
                else:
                    try:
                        waiter["outbox"].put_nowait((_encode({"message": message}), None))
                        return "delivered", None
                    except queue.Full:
                        self._waiters.pop(key, None)
                        waiter["closed"].set()
                        stale_conn = waiter["conn"]
            elif key in self._rearming:
                buffered = self._queues.setdefault(key, deque())
                if len(buffered) >= REARM_QUEUE_LIMIT:
                    dropped_overflow = buffered.popleft()
                    self._dropped[key] = self._dropped.get(key, 0) + 1
                    buffered.append(message)
                else:
                    buffered.append(message)
                    return "buffered", None
            elif key in self._codex:
                codex_target = self._codex[key]
            else:
                return "unregistered", None
        if dropped_overflow is not None:
            self._notify_failed(dropped_overflow)
            return "overflow", None
        if stale_conn is not None:
            try:
                stale_conn.close()
            except OSError:
                pass
            return "failed", None
        if wait_target is not None:
            wait_target["ready"].wait(timeout=WRITE_TIMEOUT)
            conn = wait_target["conn"]
            try:
                _send_bounded(conn, {"message": message})
            except (OSError, TimeoutError):
                with self._lock:
                    self._queues.setdefault(key, deque()).appendleft(message)
                try:
                    conn.close()
                except OSError:
                    pass
                return "failed", None
            try:
                conn.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            return "delivered", None
        thread, checkout = codex_target
        return deliver_codex(self._directory, session, thread, message, checkout), thread


def _connect(path: Path, request: dict) -> tuple[socket.socket, object, dict]:
    if not path.exists():
        raise ValueError("Start forge-slack listen before connecting a session.")
    private(path, path.lstat(), stat.S_IFSOCK, 0o600)
    connection = socket.socket(socket.AF_UNIX)
    try:
        connection.settimeout(WRITE_TIMEOUT)
        connection.connect(str(path))
        connection.sendall(_encode(request))
        stream = connection.makefile("rb")
        reply_line = stream.readline()
        if not reply_line:
            raise ValueError("The Slack listener closed the connection.")
        reply = json.loads(reply_line)
        if not reply.get("ok"):
            raise ValueError(reply.get("error") or "Could not connect to the Slack listener.")
        connection.settimeout(None)
        return connection, stream, reply
    except (FileNotFoundError, ConnectionRefusedError):
        connection.close()
        raise ValueError("Start forge-slack listen before connecting a session.") from None
    except Exception:
        connection.close()
        raise


def wait_one(path: Path, channel: str, session: str, *, replace: bool = False,
             on_armed=None) -> tuple[dict, int]:
    connection, stream, reply = _connect(
        path, {"action": "wait", "channel": channel, "session": session, "replace": replace},
    )
    dropped = int(reply.get("dropped_before") or 0)
    try:
        if on_armed is not None:
            on_armed(dropped)
        with stream:
            line = stream.readline()
            if not line:
                raise ValueError(
                    f"The Slack listener stopped before a message arrived. "
                    f"Restart forge-slack listen and re-arm forge-slack wait {session}."
                )
            return json.loads(line)["message"], dropped
    finally:
        connection.close()


def bind_codex(path: Path, channel: str, session: str, thread: str, checkout: str,
               *, replace: bool = False) -> dict:
    canonical = validate_thread_uuid(thread)
    connection, stream, reply = _connect(
        path,
        {"action": "bind", "channel": channel, "session": session,
         "thread": canonical, "checkout": checkout, "replace": replace},
    )
    try:
        stream.close()
    finally:
        connection.close()
    return reply


@contextmanager
def open_channel(path: Path, channel: str, session: str, *, replace: bool = False):
    connection, stream, reply = _connect(
        path, {"action": "channel", "channel": channel, "session": session, "replace": replace},
    )
    try:
        with stream:
            yield stream, int(reply.get("dropped_before") or 0)
    finally:
        connection.close()
