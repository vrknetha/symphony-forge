"""The owner-only local inbox shared by all of a person's Slack sessions."""
from collections import OrderedDict, deque
from contextlib import contextmanager
import hashlib
import json
import logging
import os
from pathlib import Path
import queue
import select
import socket
import subprocess
from threading import BoundedSemaphore, Event, Lock, Thread
import time
import uuid

from forge.state import slack_platform

REARM_QUEUE_LIMIT = 64
CHANNEL_OUTBOX_LIMIT = 64
THREAD_MAP_LIMIT = 512
THREAD_TTL_SECONDS = 24 * 60 * 60
WRITE_TIMEOUT = 2.0
CODEX_FAILURE_WORDS = ("warning", "failed", "not resumed", "could not resume", "did not resume")


class CheckoutMismatchError(ValueError):
    """Raised when a session registration's checkout no longer owns (channel, session)."""


class ListenerDisconnectedError(ValueError):
    """Raised when the local Slack listener is unavailable or disconnects mid-wait."""


private = slack_platform.private
write_private_text = slack_platform.write_private_text
exclusive = slack_platform.exclusive_lock
open_inbox = slack_platform.open_inbox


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
    return slack_platform.ensure_private_dir(directory / "slack")


def _user_hash(user: str) -> str:
    return hashlib.sha256(json.dumps([user]).encode()).hexdigest()[:16]


def inbox(directory: Path, user: str) -> Path:
    return _slack_dir(directory) / f"{_user_hash(user)}{slack_platform.inbox_suffix()}"


def bindings_file(directory: Path, user: str) -> Path:
    return _slack_dir(directory) / f"bindings-{_user_hash(user)}.json"


def pending_file(directory: Path, user: str) -> Path:
    return _slack_dir(directory) / f"pending-{_user_hash(user)}.json"


def log_file(directory: Path) -> Path:
    return _slack_dir(directory) / "listener.log"


def pid_file(directory: Path, user: str) -> Path:
    if not user or "/" in user or "\\" in user or ".." in user or "\x00" in user:
        raise ValueError("Set a valid user_id in slack.toml.")
    return _slack_dir(directory) / f"listener-{user}.pid"


def write_pid_file(path: Path, pid: int) -> None:
    write_private_text(path, ".pid", f"{pid}\n")


def read_pid_file(path: Path) -> int | None:
    if slack_platform.lstat_if_exists(path) is None:
        return None
    with slack_platform.open_private_read(path, binary=False) as stream:
        raw = stream.read().strip()
    try:
        pid = int(raw)
    except ValueError:
        return None
    return pid if pid > 0 else None


def remove_pid_file(path: Path, expected_pid: int | None = None) -> None:
    if slack_platform.lstat_if_exists(path) is None:
        return
    if expected_pid is not None:
        try:
            current = read_pid_file(path)
        except (OSError, ValueError):
            return
        if current != expected_pid:
            return
    slack_platform.unlink_retry(path)


def is_lock_held(inbox_path: Path) -> bool:
    return slack_platform.is_lock_held(inbox_path.with_suffix(".lock"))


def _write_codex_receipt(directory: Path, message: dict) -> Path:
    codex_dir = slack_platform.ensure_private_dir(_slack_dir(directory) / "codex")
    receipt_path = codex_dir / f"{uuid.uuid4()}.json"
    write_private_text(receipt_path, ".receipt", json.dumps(message, indent=2) + "\n")
    return receipt_path


def deliver_codex(directory: Path, session: str, thread: str, message: dict, checkout: str,
                  *, extra_checkouts: tuple[str, ...] = ()) -> str:
    try:
        thread = validate_thread_uuid(thread)
    except ValueError:
        return "failed"
    codex = slack_platform.find_codex(checkout, extra_checkouts=extra_checkouts)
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
    run_kwargs = slack_platform.codex_subprocess_kwargs(
        receipt_path.parent, checkout, extra_checkouts=extra_checkouts,
    )
    try:
        result = subprocess.run(
            [codex, "queue", "--thread", thread, "--message", prompt, "--resume", "-C", checkout],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            **run_kwargs,
        )
    except (OSError, subprocess.SubprocessError):
        slack_platform.unlink_retry(receipt_path)
        return "failed"
    if result.returncode != 0:
        slack_platform.unlink_retry(receipt_path)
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
                 *, session_checkouts: dict[tuple[str, str], str] | None = None,
                 on_delivered=None, on_failed=None, pid: int | None = None,
                 is_connected=None, on_before_request=None, status_extra=None) -> None:
        self._directory = directory
        self._bindings_path = bindings_file(directory, user)
        self._pending_path = pending_file(directory, user)
        self._allowed_sessions = {ch: list(names) for ch, names in allowed_sessions.items()}
        self._session_checkouts = dict(session_checkouts or {})
        self._checkouts_enforced = session_checkouts is not None
        self._pid = os.getpid() if pid is None else pid
        self._connected = False
        self._is_connected = is_connected
        self._on_before_request = on_before_request
        self._lock = Lock()
        self._logger = logging.getLogger("forge.slack")
        self._on_delivered, self._on_failed, self._status_extra = on_delivered, on_failed, status_extra
        self._waiters: dict[tuple[str, str], dict] = {}
        self._rearming: set[tuple[str, str]] = set()
        self._queues: dict[tuple[str, str], deque] = {}
        self._dropped: dict[tuple[str, str], int] = {}
        self._codex: dict[tuple[str, str], tuple[str, str]] = {}
        self._threads: OrderedDict[tuple[str, str], tuple[str | None, float]] = OrderedDict()
        self._thread_items: dict[tuple[str, str], str] = {}
        self._warned_mismatches: OrderedDict[tuple[str, str, str, str | None, str | None], None] = OrderedDict()
        self._preauth = BoundedSemaphore(slack_platform.INBOX_PREAUTH_LIMIT)
        self._stop = Event()
        self._load_bindings(allowed_sessions)
        self._load_pending(allowed_sessions)

    def set_connected(self, value: bool) -> None:
        with self._lock:
            self._connected = bool(value)

    def set_is_connected(self, probe) -> None:
        with self._lock:
            self._is_connected = probe

    def _checkout_mismatch_error(self, checkout: str | None, key: tuple[str, str]) -> str:
        return (
            f"Checkout {checkout} no longer owns Slack session {key[1]} on "
            f"channel {key[0]}. Re-run from the configured project checkout."
        )

    def _owns_checkout_locked(self, key: tuple[str, str], checkout: str | None) -> bool:
        if checkout is None or not self._checkouts_enforced:
            return True
        current = self._session_checkouts.get(key)
        return current is not None and slack_platform.same_checkout(checkout, current)

    def _close_waiter(self, waiter: dict) -> None:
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

    def update_routing(
        self,
        allowed_sessions: dict[str, list[str]],
        session_checkouts: dict[tuple[str, str], str] | None = None,
    ) -> None:
        new_allowed = {ch: list(names) for ch, names in allowed_sessions.items()}
        new_checkouts = dict(session_checkouts or {})
        stale_waiters: list[dict] = []
        with self._lock:
            old_checkouts = self._session_checkouts
            self._allowed_sessions = new_allowed
            self._session_checkouts = new_checkouts
            if session_checkouts is not None:
                self._checkouts_enforced = True

            def _stale(key: tuple[str, str], owner: str | None) -> bool:
                if key[1] not in new_allowed.get(key[0], ()):
                    return True
                expected = new_checkouts.get(key)
                return (
                    expected is not None
                    and owner is not None
                    and not slack_platform.same_checkout(owner, expected)
                )

            for key in list(self._waiters):
                if _stale(key, self._waiters[key].get("checkout") or old_checkouts.get(key)):
                    waiter = self._waiters.pop(key)
                    waiter["invalidated"] = True
                    stale_waiters.append(waiter)
            bindings_changed = False
            for key in list(self._codex):
                if _stale(key, self._codex[key][1]):
                    del self._codex[key]
                    bindings_changed = True
            pending_changed = False
            for key in set(self._rearming) | set(self._queues) | set(self._dropped):
                if _stale(key, old_checkouts.get(key)):
                    self._rearming.discard(key)
                    if self._queues.pop(key, None) or self._dropped.pop(key, None):
                        pending_changed = True
            for tkey in list(self._threads):
                tsess = self._threads[tkey][0]
                if tsess is not None and _stale((tkey[0], tsess), old_checkouts.get((tkey[0], tsess))):
                    del self._threads[tkey]
                    self._thread_items.pop(tkey, None)
            if bindings_changed:
                try:
                    self._save_bindings_locked(self._codex)
                except (OSError, ValueError):
                    pass
            if pending_changed:
                self._save_pending_locked()
        for waiter in stale_waiters:
            self._close_waiter(waiter)

    def track_thread(self, channel: str, thread_ts: str, session: str, *, explicit: bool = False, item: str | None = None) -> bool:
        if not (isinstance(channel, str) and channel and isinstance(thread_ts, str) and thread_ts and isinstance(session, str) and session):
            return False
        now, key = time.monotonic(), (channel, thread_ts)
        with self._lock:
            if session not in self._allowed_sessions.get(channel, ()):
                return False
            existing = self._threads.get(key)
            if existing is not None and now - existing[1] >= THREAD_TTL_SECONDS:
                del self._threads[key]
                self._thread_items.pop(key, None)
                existing = None
            if not explicit and existing is not None:
                prev_session, _prev_time = existing
                if prev_session is None or prev_session != session:
                    return False
                if item:
                    self._thread_items[key] = item
                self._threads.move_to_end(key)
                return True
            if existing is not None and existing[0] != session:
                self._thread_items.pop(key, None)
            if item:
                self._thread_items[key] = item
            self._threads[key] = (session, now)
            self._threads.move_to_end(key)
            while len(self._threads) > THREAD_MAP_LIMIT:
                self._thread_items.pop(self._threads.popitem(last=False)[0], None)
        return True

    def mark_thread_ambiguous(self, channel: str, thread_ts: str) -> bool:
        if not (isinstance(channel, str) and channel and isinstance(thread_ts, str) and thread_ts):
            return False
        now, key = time.monotonic(), (channel, thread_ts)
        with self._lock:
            self._threads[key] = (None, now)
            self._thread_items.pop(key, None)
            self._threads.move_to_end(key)
            while len(self._threads) > THREAD_MAP_LIMIT:
                self._thread_items.pop(self._threads.popitem(last=False)[0], None)
        return True

    def untrack_thread(self, channel: str, thread_ts: str, session: str | None = None) -> bool:
        if not (isinstance(channel, str) and channel and isinstance(thread_ts, str) and thread_ts):
            return False
        key = (channel, thread_ts)
        with self._lock:
            entry = self._threads.get(key)
            if entry is None:
                return False
            if session is not None and entry[0] != session:
                return False
            del self._threads[key]
            self._thread_items.pop(key, None)
        return True

    def tracked_thread_session(self, channel: str, thread_ts: str) -> str | None:
        if not (isinstance(channel, str) and channel and isinstance(thread_ts, str) and thread_ts):
            return None
        key, now = (channel, thread_ts), time.monotonic()
        with self._lock:
            entry = self._threads.get(key)
            if entry is None:
                return None
            session, updated_at = entry
            if now - updated_at >= THREAD_TTL_SECONDS:
                del self._threads[key]
                self._thread_items.pop(key, None)
                return None
            return session

    def tracked_thread_item(self, channel: str, thread_ts: str) -> str | None:
        if self.tracked_thread_session(channel, thread_ts) is None:
            return None
        with self._lock:
            return self._thread_items.get((channel, thread_ts))

    def _session_status_locked(self, channel: str, session: str) -> dict:
        key = (channel, session)
        queued = len(self._queues.get(key, ()))
        waiter = self._waiters.get(key)
        if waiter is not None:
            return {"channel": channel, "session": session, "mode": waiter["mode"], "armed": True, "queued": queued}
        codex = self._codex.get(key)
        if codex is not None:
            return {
                "channel": channel, "session": session, "mode": "codex",
                "armed": True, "thread": codex[0], "checkout": codex[1], "queued": queued,
            }
        if key in self._rearming:
            return {"channel": channel, "session": session, "mode": "rearming", "armed": False, "queued": queued}
        return {"channel": channel, "session": session, "mode": "unarmed", "armed": False, "queued": queued}

    def status_snapshot(self) -> dict:
        with self._lock:
            connected_flag = self._connected
            probe = self._is_connected
            sessions: list[dict] = []
            seen_keys: set[tuple[str, str]] = set()
            for channel, names in self._allowed_sessions.items():
                for name in names:
                    seen_keys.add((channel, name))
                    sessions.append(self._session_status_locked(channel, name))
            for key in sorted(
                set(self._waiters) | set(self._codex) | set(self._rearming) | set(self._queues)
            ):
                if key not in seen_keys:
                    sessions.append(self._session_status_locked(key[0], key[1]))
        connected = connected_flag
        if connected and probe is not None:
            try:
                connected = bool(probe())
            except Exception:
                connected = False
        snapshot = {"ok": True, "running": True, "connected": connected, "pid": self._pid, "sessions": sessions}
        if callable(self._status_extra):
            extra = self._status_extra()
            if isinstance(extra, dict):
                snapshot.update(extra)
        return snapshot

    def _notify(self, callback, message: dict) -> None:
        if callback is None or message.get("via") == "channel_all":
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
        if slack_platform.lstat_if_exists(self._bindings_path) is None:
            return
        with slack_platform.open_private_read(self._bindings_path, binary=True) as stream:
            try:
                raw = json.load(stream)
            except ValueError:
                return
        if not isinstance(raw, dict):
            return
        dropped_mismatch = False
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
                expected_checkout = self._session_checkouts.get((channel, session))
                if expected_checkout is not None and not slack_platform.same_checkout(checkout, expected_checkout):
                    self._logger.warning(
                        "Dropped persisted Codex binding for session %s on channel %s: "
                        "saved checkout %s no longer matches configured project %s. "
                        "Re-bind from %s with forge-slack bind %s.",
                        session, channel, checkout, expected_checkout, expected_checkout, session,
                    )
                    dropped_mismatch = True
                    continue
                self._codex[(channel, session)] = (canonical, checkout)
        if dropped_mismatch:
            try:
                self._save_bindings_locked(self._codex)
            except (OSError, ValueError):
                pass

    def _save_bindings_locked(self, bindings: dict[tuple[str, str], tuple[str, str]]) -> None:
        data: dict[str, dict[str, dict[str, str]]] = {}
        for (channel, session), (thread, checkout) in bindings.items():
            data.setdefault(channel, {})[session] = {"thread": thread, "checkout": checkout}
        write_private_text(self._bindings_path, ".bindings", json.dumps(data, indent=2) + "\n")

    def _load_pending(self, allowed_sessions: dict[str, list[str]]) -> None:
        if slack_platform.lstat_if_exists(self._pending_path) is None:
            return
        try:
            with slack_platform.open_private_read(self._pending_path, binary=True) as stream:
                raw = json.load(stream)
        except (OSError, ValueError):
            self._logger.warning("Could not read Slack pending wakes file; starting with empty queues.")
            return
        if not isinstance(raw, dict):
            return
        changed = False
        for channel, entries in raw.items():
            if channel not in allowed_sessions or not isinstance(entries, dict):
                changed = True
                continue
            for session, entry in entries.items():
                if session not in allowed_sessions[channel] or not isinstance(entry, dict):
                    changed = True
                    continue
                saved_checkout = entry.get("checkout")
                expected_checkout = self._session_checkouts.get((channel, session))
                if (expected_checkout is not None and isinstance(saved_checkout, str)
                        and saved_checkout and not slack_platform.same_checkout(saved_checkout, expected_checkout)):
                    changed = True
                    continue
                raw_msgs = entry.get("messages")
                items = [m for m in raw_msgs if isinstance(m, dict)] if isinstance(raw_msgs, list) else []
                if len(items) > REARM_QUEUE_LIMIT:
                    items = items[-REARM_QUEUE_LIMIT:]
                if items:
                    self._queues[(channel, session)] = deque(items)
                dropped = entry.get("dropped")
                if isinstance(dropped, int) and dropped > 0:
                    self._dropped[(channel, session)] = dropped
        if changed:
            self._save_pending_locked()

    def _save_pending_locked(self) -> None:
        data: dict[str, dict[str, dict[str, object]]] = {}
        for channel, session in set(self._queues) | set(self._dropped):
            items = list(self._queues.get((channel, session), ()))
            dropped = self._dropped.get((channel, session), 0)
            if not items and not dropped:
                continue
            entry: dict[str, object] = {"messages": items, "dropped": dropped}
            checkout = self._session_checkouts.get((channel, session))
            if checkout:
                entry["checkout"] = checkout
            data.setdefault(channel, {})[session] = entry
        if not data and not self._pending_path.exists():
            return
        try:
            write_private_text(self._pending_path, ".pending", json.dumps(data, indent=2) + "\n")
        except (OSError, ValueError):
            self._logger.warning("Could not save Slack pending wakes file.")

    def pending_receipts(self) -> list[dict]:
        with self._lock:
            return [item for q in self._queues.values() for item in q]

    def serve(self, server: socket.socket, stop: Event) -> None:
        self._stop = stop
        expected_token = slack_platform.inbox_token(server)
        server.settimeout(0.25)
        try:
            while not stop.is_set():
                try:
                    connection, _ = server.accept()
                except (TimeoutError, ConnectionAbortedError, ConnectionResetError, InterruptedError):
                    continue
                except OSError as error:
                    if not stop.is_set() and server.fileno() != -1 and slack_platform.is_transient_accept_error(error):
                        continue
                    break
                if not self._preauth.acquire(blocking=False):
                    try:
                        connection.close()
                    except OSError:
                        pass
                    continue
                try:
                    Thread(
                        target=self._handle,
                        args=(connection, expected_token, True),
                        daemon=True,
                    ).start()
                except Exception:
                    self._preauth.release()
                    try:
                        connection.close()
                    except OSError:
                        pass
        finally:
            with self._lock:
                active = list(self._waiters.values())
                self._waiters.clear()
            for waiter in active:
                self._close_waiter(waiter)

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
            expected_checkout = self._session_checkouts.get(key)
            if self._session_checkouts and (
                expected_checkout is None or not slack_platform.same_checkout(checkout, expected_checkout)
            ):
                error = self._checkout_mismatch_error(checkout, key)
            elif key in self._waiters:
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
                        if pending or dropped:
                            self._save_pending_locked()
        if error is not None:
            _send_bounded(connection, {"ok": False, "error": error})
            return
        delivered_pending = 0
        queued_unresumed = 0
        for index, item in enumerate(pending):
            with self._lock:
                owned = self._owns_checkout_locked(key, checkout)
                extra = tuple(self._session_checkouts.values())
            status = (
                deliver_codex(self._directory, key[1], canonical, item, checkout, extra_checkouts=extra)
                if owned else "checkout_changed"
            )
            if status == "delivered":
                delivered_pending += 1
                self._notify_delivered(item)
            elif status == "queued_unresumed":
                queued_unresumed += 1
                self._notify_failed(item)
            else:
                with self._lock:
                    still_owned = self._owns_checkout_locked(key, checkout)
                    if still_owned:
                        restored = deque(pending[index:])
                        if key in self._queues:
                            restored.extend(self._queues[key])
                        self._queues[key] = restored
                        self._save_pending_locked()
                for failed_item in (item,) if still_owned else pending[index:]:
                    self._notify_failed(failed_item)
                msg = (
                    f"Bound Codex thread {canonical}, but delivering a pending message failed. "
                    "Pending messages were kept; check Codex and retry."
                    if still_owned
                    else self._checkout_mismatch_error(checkout, key)
                )
                _send_bounded(connection, {"ok": False, "error": msg})
                return
        _send_bounded(connection, {
            "ok": True,
            "delivered_pending": delivered_pending,
            "queued_unresumed": queued_unresumed,
            "dropped_before": dropped,
            "thread": canonical,
        })

    def _handle(
        self,
        connection: socket.socket,
        expected_token: str | None = None,
        has_preauth_slot: bool = False,
    ) -> None:
        key = None
        waiter = None
        action = None
        preauth_held = has_preauth_slot

        def _release_preauth() -> None:
            nonlocal preauth_held
            if preauth_held:
                preauth_held = False
                self._preauth.release()

        try:
            request = slack_platform.read_inbox_request(
                connection,
                expected_token=expected_token,
                timeout=WRITE_TIMEOUT,
            )
            if request is None:
                return
            _release_preauth()
            if self._on_before_request is not None:
                self._on_before_request()
            action = request.get("action")
            if action == "status":
                _send_bounded(connection, self.status_snapshot())
                return
            if action == "shutdown":
                self._stop.set()
                _send_bounded(connection, {"ok": True})
                return
            if action in ("track_thread", "untrack_thread", "mark_thread_ambiguous"):
                channel = request.get("channel")
                thread_ts = request.get("thread_ts")
                session = request.get("session")
                if not (isinstance(channel, str) and channel
                        and isinstance(thread_ts, str) and thread_ts):
                    _send_bounded(connection, {"ok": False, "error": "Invalid Slack thread request."})
                    return
                if action == "track_thread":
                    if not (isinstance(session, str) and session):
                        _send_bounded(connection, {"ok": False, "error": "Invalid Slack thread request."})
                        return
                    raw_item = request.get("item")
                    self.track_thread(channel, thread_ts, session, explicit=False, item=raw_item if isinstance(raw_item, str) and raw_item else None)
                elif action == "mark_thread_ambiguous":
                    self.mark_thread_ambiguous(channel, thread_ts)
                else:
                    if session is not None and not (isinstance(session, str) and session):
                        _send_bounded(connection, {"ok": False, "error": "Invalid Slack thread request."})
                        return
                    self.untrack_thread(channel, thread_ts, session=session)
                _send_bounded(connection, {"ok": True})
                return
            channel = request.get("channel")
            session = request.get("session")
            replace = bool(request.get("replace"))
            if not (isinstance(channel, str) and channel and isinstance(session, str) and session):
                _send_bounded(connection, {"ok": False, "error": "Invalid Slack session request."})
                return
            key = (channel, session)
            if action not in ("bind", "wait", "channel"):
                _send_bounded(connection, {"ok": False, "error": "Unknown Slack inbox action."})
                return
            with self._lock:
                checkouts = self._session_checkouts
            if checkouts:
                expected_checkout = checkouts.get(key)
                req_checkout = request.get("checkout")
                has_checkout = isinstance(req_checkout, str) and bool(req_checkout)
                if (expected_checkout is None or not has_checkout
                        or not slack_platform.same_checkout(req_checkout, expected_checkout)):
                    mismatch_key = (
                        action,
                        channel,
                        session,
                        req_checkout if has_checkout else None,
                        expected_checkout,
                    )
                    should_warn = False
                    with self._lock:
                        if mismatch_key not in self._warned_mismatches:
                            self._warned_mismatches[mismatch_key] = None
                            if len(self._warned_mismatches) > 256:
                                self._warned_mismatches.popitem(last=False)
                            should_warn = True
                    if should_warn:
                        if not has_checkout:
                            self._logger.warning(
                                "Rejected Slack %s registration for session %s on channel %s "
                                "without a checkout path (likely a pre-upgrade client; further "
                                "identical rejections will be suppressed). Restart forge-slack %s "
                                "%s from %s.",
                                action, session, channel, action, session,
                                expected_checkout or "its configured project checkout",
                            )
                        else:
                            self._logger.warning(
                                "Rejected Slack %s registration for session %s on channel %s: "
                                "checkout %r does not match configured project %r "
                                "(further identical rejections will be suppressed).",
                                action, session, channel, req_checkout, expected_checkout,
                            )
                    error_msg = (
                        f"Slack {action} registration for session {session} on channel {channel} "
                        "omitted its checkout path. Restart this session from the configured "
                        "project checkout."
                        if not has_checkout
                        else self._checkout_mismatch_error(req_checkout, key)
                    )
                    _send_bounded(connection, {
                        "ok": False,
                        "code": "checkout_mismatch",
                        "error": error_msg,
                    })
                    return
            if action == "bind":
                self._handle_bind(connection, key, request)
                return
            immediate_message = None
            dropped = 0
            error = None
            error_code = None
            req_checkout = request.get("checkout")
            reg_checkout = req_checkout if isinstance(req_checkout, str) and req_checkout else None
            with self._lock:
                expected_checkout = self._session_checkouts.get(key)
                if self._session_checkouts and (
                    reg_checkout is None
                    or expected_checkout is None
                    or not slack_platform.same_checkout(reg_checkout, expected_checkout)
                ):
                    error_code = "checkout_mismatch"
                    error = self._checkout_mismatch_error(reg_checkout, key)
                elif key in self._waiters:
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
                            self._save_pending_locked()
                        elif action == "wait":
                            self._rearming.discard(key)
                            waiter = {
                                "conn": connection, "mode": "wait", "delivered": False,
                                "ready": Event(), "closed": Event(), "checkout": reg_checkout,
                            }
                            self._waiters[key] = waiter
                        else:
                            self._rearming.discard(key)
                            channel_pending = list(self._queues.pop(key, ()))
                            if channel_pending or dropped:
                                self._save_pending_locked()
                            outbox: queue.Queue[tuple[bytes, dict | None] | None] = queue.Queue(
                                maxsize=CHANNEL_OUTBOX_LIMIT + len(channel_pending) + 2,
                            )
                            outbox.put_nowait((_encode({"ok": True, "dropped_before": dropped}), None))
                            for item in channel_pending:
                                outbox.put_nowait((_encode({"message": item}), item))
                            waiter = {
                                "conn": connection, "mode": "channel", "delivered": False,
                                "outbox": outbox, "closed": Event(), "checkout": reg_checkout,
                            }
                            self._waiters[key] = waiter
            if error is not None:
                reply_err: dict[str, object] = {"ok": False, "error": error}
                if error_code:
                    reply_err["code"] = error_code
                _send_bounded(connection, reply_err)
                return
            if immediate_message is not None:
                try:
                    _send_bounded(connection, {"ok": True, "dropped_before": dropped})
                    _send_bounded(connection, {"message": immediate_message})
                except (OSError, TimeoutError):
                    with self._lock:
                        if self._owns_checkout_locked(key, reg_checkout):
                            self._queues.setdefault(key, deque()).appendleft(immediate_message)
                            if dropped:
                                self._dropped[key] = self._dropped.get(key, 0) + dropped
                            self._save_pending_locked()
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
            _release_preauth()
            if key is not None and waiter is not None:
                with self._lock:
                    if self._waiters.get(key) is waiter:
                        del self._waiters[key]
                    if action == "wait" and not waiter["delivered"] and not waiter.get("invalidated"):
                        self._rearming.discard(key)
                        had_q = self._queues.pop(key, None)
                        had_d = self._dropped.pop(key, None)
                        if had_q or had_d:
                            self._save_pending_locked()
            try:
                connection.close()
            except OSError:
                pass

    def deliver(
        self, channel: str, session: str, message: dict,
        *, buffer_unarmed: bool = False, expected_checkout: str | None = None,
    ) -> tuple[str, str | None]:
        key = (channel, session)
        wait_target = None
        codex_target = None
        stale_conn = None
        dropped_overflow = None
        unarmed_overflow = False
        with self._lock:
            if expected_checkout is not None and not self._owns_checkout_locked(key, expected_checkout):
                return "checkout_changed", None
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
            elif key in self._codex:
                codex_target = self._codex[key]
            elif key in self._rearming or buffer_unarmed:
                unarmed_overflow = key not in self._rearming
                buffered = self._queues.setdefault(key, deque())
                if len(buffered) >= REARM_QUEUE_LIMIT:
                    dropped_overflow = buffered.popleft()
                    self._dropped[key] = self._dropped.get(key, 0) + 1
                buffered.append(message)
                self._save_pending_locked()
                if dropped_overflow is None:
                    return ("unregistered_buffered" if unarmed_overflow else "buffered"), None
            else:
                return "unregistered", None
        if dropped_overflow is not None:
            self._notify_failed(dropped_overflow)
            return ("unregistered_overflow" if unarmed_overflow else "overflow"), None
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
                    if self._owns_checkout_locked(key, expected_checkout or wait_target.get("checkout")):
                        self._queues.setdefault(key, deque()).appendleft(message)
                        self._save_pending_locked()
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
        with self._lock:
            extra = tuple(self._session_checkouts.values())
        return deliver_codex(self._directory, session, thread, message, checkout, extra_checkouts=extra), thread


def _connect(path: Path, request: dict) -> tuple[socket.socket, object, dict]:
    try:
        connection = slack_platform.connect_inbox(path, request, timeout=WRITE_TIMEOUT)
    except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError):
        raise ListenerDisconnectedError("Start forge-slack listen before connecting a session.") from None
    try:
        stream = connection.makefile("rb")
        try:
            reply_line = stream.readline()
        except OSError:
            raise ListenerDisconnectedError("The Slack listener closed the connection.") from None
        if not reply_line:
            raise ListenerDisconnectedError("The Slack listener closed the connection.")
        reply = json.loads(reply_line)
        if not reply.get("ok"):
            message = reply.get("error") or "Could not connect to the Slack listener."
            if reply.get("code") == "checkout_mismatch":
                raise CheckoutMismatchError(message)
            raise ValueError(message)
        connection.settimeout(None)
        return connection, stream, reply
    except Exception:
        connection.close()
        raise


def wait_one(path: Path, channel: str, session: str, *, checkout: str | None = None,
             replace: bool = False, on_armed=None) -> tuple[dict, int]:
    payload = {"action": "wait", "channel": channel, "session": session, "replace": replace}
    if checkout:
        payload["checkout"] = checkout
    connection, stream, reply = _connect(path, payload)
    dropped = int(reply.get("dropped_before") or 0)
    try:
        if on_armed is not None:
            on_armed(dropped)
        with stream:
            try:
                line = stream.readline()
            except OSError:
                raise ListenerDisconnectedError(
                    f"The Slack listener stopped before a message arrived. "
                    f"Restart forge-slack listen and re-arm forge-slack wait {session}."
                ) from None
            if not line:
                raise ListenerDisconnectedError(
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
def open_channel(path: Path, channel: str, session: str, *, checkout: str | None = None,
                 replace: bool = False):
    payload = {"action": "channel", "channel": channel, "session": session, "replace": replace}
    if checkout:
        payload["checkout"] = checkout
    connection, stream, reply = _connect(path, payload)
    try:
        with stream:
            yield stream, int(reply.get("dropped_before") or 0)
    finally:
        connection.close()


def _rpc_once(path: Path, payload: dict[str, object]) -> dict | None:
    connection = slack_platform.connect_inbox(path, payload, timeout=WRITE_TIMEOUT)
    try:
        with connection.makefile("rb") as stream:
            reply_line = stream.readline()
        if not reply_line:
            return None
        reply = json.loads(reply_line)
        return reply if isinstance(reply, dict) and reply.get("ok") else None
    finally:
        connection.close()


def query_status(path: Path) -> dict | None:
    if slack_platform.lstat_if_exists(path) is None:
        return None
    try:
        return _rpc_once(path, {"action": "status"})
    except (FileNotFoundError, ConnectionError, TimeoutError):
        return None


def request_shutdown(path: Path) -> bool:
    if slack_platform.lstat_if_exists(path) is None:
        return False
    try:
        return _rpc_once(path, {"action": "shutdown"}) is not None
    except (FileNotFoundError, ConnectionError, TimeoutError):
        return False


def notify_thread(
    path: Path,
    action: str,
    channel: str,
    thread_ts: str,
    *,
    session: str | None = None,
    item: str | None = None,
) -> bool:
    if action not in ("track_thread", "untrack_thread", "mark_thread_ambiguous"):
        return False
    if slack_platform.lstat_if_exists(path) is None:
        return False
    payload: dict[str, object] = {"action": action, "channel": channel, "thread_ts": thread_ts}
    if session is not None:
        payload["session"] = session
    if item:
        payload["item"] = item
    try:
        return _rpc_once(path, payload) is not None
    except (OSError, ValueError, TimeoutError):
        return False
