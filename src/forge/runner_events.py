"""Native filesystem, child-exit and held-lock waits for the background runner."""
from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from watchdog.events import (
    EventsLostEvent,
    FileAttribEvent,
    FileClosedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileSystemEvent,
    FileSystemEventHandler,
)
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

_CHANGE_EVENTS: tuple[type[FileSystemEvent], ...] = (
    FileCreatedEvent,
    FileModifiedEvent,
    FileDeletedEvent,
    FileMovedEvent,
    FileAttribEvent,
    FileClosedEvent,
    EventsLostEvent,
)
_WATCH_RETRY = 1.0

if os.name == "nt":
    import msvcrt
    from ctypes import wintypes

    class _Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped),
    ]
    _kernel32.LockFileEx.restype = wintypes.BOOL
    _kernel32.UnlockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_Overlapped),
    ]
    _kernel32.UnlockFileEx.restype = wintypes.BOOL
else:
    import fcntl


def _resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _path_key(path: Path) -> str:
    return os.path.normcase(str(_resolve(path)))


def _stat_sig(path: Path) -> tuple[int, int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


def _wait_and_release_lock(path: Path) -> None:
    """Block until an exclusive lock on `path` is free, then release it immediately."""
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("ab") as handle:
            if os.name == "nt":
                os_handle = msvcrt.get_osfhandle(handle.fileno())
                overlapped = _Overlapped()
                if _kernel32.LockFileEx(
                    os_handle, _LOCKFILE_EXCLUSIVE_LOCK, 0, 1, 0, ctypes.byref(overlapped)
                ):
                    _kernel32.UnlockFileEx(os_handle, 0, 1, 0, ctypes.byref(overlapped))
            else:
                fcntl.flock(handle, fcntl.LOCK_EX)
                fcntl.flock(handle, fcntl.LOCK_UN)


@dataclass
class _DirWatch:
    directory: Path
    recursive: bool
    handle: Any = None
    files: dict[str, Any] = field(default_factory=dict)
    predicates: dict[Any, Callable[[Path], bool] | None] = field(default_factory=dict)


class _DispatchHandler(FileSystemEventHandler):
    def __init__(self, waiter: EventWaiter, dir_key: tuple[str, bool]) -> None:
        super().__init__()
        self._waiter = waiter
        self._dir_key = dir_key

    def on_any_event(self, event: FileSystemEvent) -> None:
        if isinstance(event, EventsLostEvent):
            self._waiter._handle_events_lost(self._dir_key)
            return
        if event.is_directory or not isinstance(event, _CHANGE_EVENTS):
            return
        candidates = [event.src_path]
        dest = getattr(event, "dest_path", "")
        if dest:
            candidates.append(dest)
        self._waiter._handle_fs_event(self._dir_key, candidates)


def _native_observer() -> Any:
    if issubclass(Observer, PollingObserver):
        raise RuntimeError("Native filesystem notifications are unavailable on this platform.")
    return Observer()


class EventWaiter:
    """Combine native filesystem notifications, blocking child waits and held-lock waits."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._dirty = False
        self._pending: set[Any] = set()
        self._closed = False
        self._watches: dict[tuple[str, bool], _DirWatch] = {}
        self._self_writes: dict[str, tuple[int, int, int] | None] = {}
        self._child_waiters: set[int] = set()
        self._lock_waiters: set[str] = set()
        self._watched_global: set[str] = set()
        self._watched_repos: set[Path] = set()
        self._missing_global: set[str] = set()
        self._missing_repos: set[Path] = set()
        self._reported_errors: set[tuple[str, str]] = set()
        self._global_args: tuple[Path, Path, Path] | None = None
        self._observer = _native_observer()
        self._observer.start()

    def __enter__(self) -> EventWaiter:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def watch_path(
        self,
        path: Path,
        *,
        recursive: bool = False,
        tag: Any = None,
        match: Callable[[Path], bool] | None = None,
        is_dir: bool = False,
    ) -> None:
        """Register a file (via its parent directory for atomic replacement) or a directory."""
        resolved = _resolve(path)
        directory = resolved if is_dir else resolved.parent
        dir_key = (_path_key(directory), recursive)
        with self._lock:
            if self._closed:
                return
            entry = self._watches.get(dir_key)
            if entry is None:
                if not directory.is_dir():
                    raise FileNotFoundError(directory)
                entry = _DirWatch(directory=directory, recursive=recursive)
                handler = _DispatchHandler(self, dir_key)
                entry.handle = self._observer.schedule(
                    handler, str(directory), recursive=recursive, event_filter=list(_CHANGE_EVENTS),
                )
                self._watches[dir_key] = entry
            if is_dir:
                entry.predicates[tag] = match
            else:
                entry.files[_path_key(resolved)] = tag

    def unwatch_path(self, path: Path, *, recursive: bool = False, tag: Any = None, is_dir: bool = False) -> None:
        resolved = _resolve(path)
        directory = resolved if is_dir else resolved.parent
        dir_key = (_path_key(directory), recursive)
        handle = None
        with self._lock:
            entry = self._watches.get(dir_key)
            if entry is None:
                return
            if is_dir:
                entry.predicates.pop(tag, None)
            else:
                entry.files.pop(_path_key(resolved), None)
            if not entry.files and not entry.predicates:
                self._watches.pop(dir_key, None)
                handle = entry.handle
        if handle is not None:
            with contextlib.suppress(OSError, RuntimeError, KeyError):
                self._observer.unschedule(handle)

    def note_self_write(self, path: Path) -> None:
        """Record the runner's own write so delayed OS notifications for that stat are ignored."""
        resolved = _resolve(path)
        key = _path_key(resolved)
        sig = _stat_sig(resolved)
        with self._lock:
            self._self_writes[key] = sig

    def watch_child(self, proc: subprocess.Popen[Any], *, tag: Any = None) -> None:
        """Wait for a child process to exit on a daemon thread and signal immediately."""
        child_id = id(proc)
        with self._lock:
            if self._closed or child_id in self._child_waiters:
                return
            self._child_waiters.add(child_id)

        def _wait() -> None:
            try:
                proc.wait()
            except OSError:
                pass
            finally:
                with self._lock:
                    self._child_waiters.discard(child_id)
                self.signal(tag)

        threading.Thread(target=_wait, name=f"forge-child-{proc.pid}", daemon=True).start()

    def watch_process(
        self,
        pid: int,
        *,
        identity: dict[str, Any] | None = None,
        tag: Any = None,
    ) -> None:
        """Pinned exit-watch interface for unrelated processes; SLOTS implements the watch."""
        raise NotImplementedError("Unrelated process exit watches are implemented by SLOTS.")

    def watch_lock(self, path: Path, *, tag: Any = None) -> None:
        """Wait off-thread for a held lock file to become free, release immediately and signal."""
        resolved = _resolve(path)
        key = _path_key(resolved)
        with self._lock:
            if self._closed or key in self._lock_waiters:
                return
            self._lock_waiters.add(key)

        def _wait() -> None:
            try:
                _wait_and_release_lock(resolved)
            finally:
                with self._lock:
                    self._lock_waiters.discard(key)
                self.signal(tag)

        threading.Thread(target=_wait, name=f"forge-lock-{resolved.name}", daemon=True).start()

    def signal(self, tag: Any = None) -> None:
        with self._cond:
            if self._closed:
                return
            self._dirty = True
            if tag is not None:
                self._pending.add(tag)
            self._cond.notify_all()

    def has_pending(self) -> bool:
        with self._lock:
            return self._dirty

    def begin_pass(self) -> set[Any]:
        """Consume retained events before a pass reads state, so changes during the pass are kept."""
        with self._lock:
            events = set(self._pending)
            self._pending.clear()
            self._dirty = False
            return events

    def wait(self, deadline: float | None = None) -> set[Any]:
        """Block until a change is signaled or `deadline` (monotonic) is reached."""
        with self._cond:
            while not self._dirty and not self._closed:
                if deadline is None:
                    self._cond.wait()
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            return set(self._pending)

    def close(self) -> None:
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self._watches.clear()
            self._cond.notify_all()
        with contextlib.suppress(OSError, RuntimeError):
            self._observer.unschedule_all()
        with contextlib.suppress(OSError, RuntimeError):
            self._observer.stop()
        with contextlib.suppress(OSError, RuntimeError):
            self._observer.join(timeout=5.0)

    def _handle_fs_event(self, dir_key: tuple[str, bool], raw_paths: list[str]) -> None:
        matched_tags: list[Any] = []
        with self._lock:
            if self._closed:
                return
            entry = self._watches.get(dir_key)
            if entry is None:
                return
            files = dict(entry.files)
            predicates = list(entry.predicates.items())
            self_writes = dict(self._self_writes)

        for raw in raw_paths:
            path = _resolve(Path(raw))
            key = _path_key(path)
            if key in files:
                if key in self_writes:
                    if _stat_sig(path) == self_writes[key]:
                        continue
                    with self._lock:
                        self._self_writes.pop(key, None)
                matched_tags.append(files[key])
            for tag, pred in predicates:
                if pred is None or pred(path):
                    matched_tags.append(tag)

        for tag in matched_tags:
            self.signal(tag)

    def _handle_events_lost(self, dir_key: tuple[str, bool]) -> None:
        with self._lock:
            if self._closed:
                return
            entry = self._watches.get(dir_key)
            if entry is None:
                return
            tags = [*entry.files.values(), *entry.predicates.keys()]
        for tag in tags:
            self.signal(tag)

    @property
    def degraded(self) -> bool:
        return bool(self._missing_global or self._missing_repos)

    def _report_watch_error(
        self,
        key: str,
        exc: OSError,
        on_error: Callable[[str], None] | None,
    ) -> None:
        marker = (key, str(exc))
        if marker not in self._reported_errors:
            self._reported_errors.add(marker)
            if on_error is not None:
                on_error(f"[runner] Could not watch {key}: {exc}\n")

    def note_if_changed(self, path: Path, before: tuple[int, int, int] | None) -> None:
        if _stat_sig(path) != before:
            self.note_self_write(path)

    def arm_runner(
        self,
        wake_path: Path,
        repos_file: Path,
        source_dir: Path,
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._global_args = (wake_path, repos_file, source_dir)
        targets: list[tuple[str, Path, bool, Any, Callable[[Path], bool] | None, bool]] = [
            ("wake", wake_path, False, ("wake",), None, False),
            ("repos", repos_file, False, ("repos",), None, False),
            ("lanes", wake_path.parent / "agent-runs.json", False, ("lanes",), None, False),
            ("code", source_dir, True, ("code",), lambda p: p.suffix == ".py" and "__pycache__" not in p.parts, True),
        ]
        for name, path, recursive, tag, match, is_dir in targets:
            if name in self._watched_global:
                continue
            try:
                self.watch_path(path, recursive=recursive, tag=tag, match=match, is_dir=is_dir)
            except OSError as exc:
                self._missing_global.add(name)
                self._report_watch_error(str(path), exc, on_error)
            else:
                self._watched_global.add(name)
                self._missing_global.discard(name)

    def sync_repos(
        self,
        seen_repos: set[Path],
        remembered: list[Path],
        remote_checks: dict[Path, float],
        woken: set[Path],
        pass_needed: set[Path],
        stop_path: Callable[[Path], Path],
        *,
        on_error: Callable[[Path, str], None] | None = None,
        recheck_degraded: bool = False,
    ) -> set[Path]:
        if self._missing_global and self._global_args is not None:
            log_top = remembered[0] if remembered else None
            self.arm_runner(
                *self._global_args,
                on_error=(lambda msg: on_error(log_top, msg)) if on_error and log_top else None,
            )
        remembered_set = set(remembered)
        for stale in list(seen_repos - remembered_set):
            seen_repos.discard(stale)
            self._watched_repos.discard(stale)
            self._missing_repos.discard(stale)
            remote_checks.pop(stale, None)
            self.unwatch_path(stop_path(stale))
            self.unwatch_path(stale / "forge.toml")
        self._missing_repos.intersection_update(remembered_set)
        for top in remembered:
            if top not in self._watched_repos:
                stops_file = stop_path(top)
                toml_file = top / "forge.toml"
                try:
                    self.watch_path(stops_file, tag=("repo", top))
                    try:
                        self.watch_path(toml_file, tag=("repo", top))
                    except OSError:
                        self.unwatch_path(stops_file)
                        raise
                except OSError as exc:
                    self._missing_repos.add(top)
                    self._report_watch_error(
                        str(top), exc,
                        (lambda msg, repo_top=top: on_error(repo_top, msg)) if on_error else None,
                    )
                else:
                    self._watched_repos.add(top)
                    self._missing_repos.discard(top)
            if top not in seen_repos:
                seen_repos.add(top)
                woken.add(top)
                pass_needed.add(top)
        if recheck_degraded and self.degraded:
            pass_needed.update(remembered if self._missing_global else self._missing_repos)
        return remembered_set

    def wait_deadline(self, deadline: float | None, *, paused: bool, now: float) -> float | None:
        """Bound waits while required subscriptions are missing so the runner never sleeps forever."""
        effective = None if paused else deadline
        if not self.degraded:
            return effective
        cap = now + _WATCH_RETRY
        return cap if effective is None else min(effective, cap)


def apply_arrived(
    arrived: set[Any],
    remembered: list[Path],
    remembered_set: set[Path],
    pending_repos: set[Path],
    quiet: set[tuple[Path, str]],
    woken: set[Path],
    pass_needed: set[Path],
    *,
    wake_changed: bool,
) -> bool:
    """Apply arrived events to runner sets and return whether source code changed."""
    if wake_changed or ("wake",) in arrived:
        quiet.clear()
        woken.update(remembered)
        pass_needed.update(remembered)
    if ("repos",) in arrived:
        pass_needed.update(remembered)
    if ("lanes",) in arrived and pending_repos:
        pass_needed.update(pending_repos)
    for tag in arrived:
        if isinstance(tag, tuple) and len(tag) == 2 and tag[0] in ("repo", "lock") and tag[1] in remembered_set:
            pass_needed.add(tag[1])
    return ("code",) in arrived


def next_deadline(
    retries: dict[tuple[Path, str], float],
    repo_retries: dict[Path, float],
    stop_retries: dict[Path, float],
    remote_checks: dict[Path, float],
    polling: dict[tuple[Path, str], dict[str, Any]],
    epoch: float,
) -> float | None:
    deadlines: list[float] = [*retries.values(), *repo_retries.values(), *remote_checks.values()]
    deadlines.extend(due - epoch for due in stop_retries.values())
    for info in polling.values():
        if "next" in info:
            deadlines.append(info["next"])
        if info["deadline"] != float("inf"):
            deadlines.append(info["deadline"])
    return min(deadlines) if deadlines else None


def schedule_remote_check(
    remote_checks: dict[Path, float],
    top: Path,
    now: float,
    interval: float,
    polling: dict[tuple[Path, str], dict[str, Any]],
    *,
    elsewhere: bool,
    remote_claim_wait: bool,
    explicit_interval: bool,
) -> None:
    has_non_branch = any(k[0] == top and "branch" not in info for k, info in polling.items())
    has_branch = any(k[0] == top and "branch" in info for k, info in polling.items())
    if has_non_branch or elsewhere or remote_claim_wait or (has_branch and explicit_interval):
        remote_checks[top] = now + interval
    else:
        remote_checks.pop(top, None)
