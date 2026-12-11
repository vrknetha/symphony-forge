"""Process groups, process identity, and shared file locks for Forge."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from forge import repo

if os.name == "nt":
    import msvcrt
else:
    import fcntl

GROUP = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
         else {"start_new_session": True})


def identity(pid: int) -> dict[str, Any] | None:
    """A running process by its id, start time and command, so a reused id never passes for it.

    None when no process has the id. Only the id when Forge can't read the rest: that matches no
    record, and its owner counts as running.
    """
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetProcessTimes.argtypes = (wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4))
        kernel32.GetProcessTimes.restype = wintypes.BOOL
        kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD,
                                                        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None if ctypes.get_last_error() == 87 else {"pid": pid}  # invalid process id
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                return {"pid": pid}
            if exited.dwLowDateTime or exited.dwHighDateTime:
                return None
            path = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path))
            if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)) or not path.value:
                return {"pid": pid}
            started = str((created.dwHighDateTime << 32) | created.dwLowDateTime)
            return {"pid": pid, "started": started, "command": path.value}
        finally:
            kernel32.CloseHandle(handle)
    done = repo.run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-ww", "-o",
                    "stat=,lstart=,command=", "-p", str(pid))  # -ww: whole command
    gone = done.returncode == 1 and not (done.stdout + done.stderr).strip()
    fields = done.stdout.split(None, 1)
    if not done.returncode and fields and fields[0].startswith("Z"):
        return None
    *start, command = (fields[1] if len(fields) > 1 else "").split(None, 5) or [""]
    started = " ".join(start)
    if gone:
        return None
    if done.returncode or not started.strip() or not command.strip():
        return {"pid": pid}
    return {"pid": pid, "started": "UTC " + started.strip(), "command": command.strip()}


def _legacy_identity(recorded: dict[str, Any]) -> bool:
    # Older POSIX text has no timezone: it cannot prove a PID was reused or is safe to signal.
    started = str(recorded.get("started", ""))
    return os.name != "nt" and len(started.split()) == 5


def _alive(recorded: dict[str, Any]) -> bool | None:
    """Whether the recorded process still runs: False once its id is free or another process has
    it, None when Forge can't tell, which counts as running. It goes by id and start time: a
    program that starts itself again (`env`, a macOS framework Python) keeps both but changes its
    command, so a record made right after it started must still match once it runs."""
    pid = recorded.get("pid")
    now = identity(pid) if isinstance(pid, int) else {}
    if now is not None and ("command" not in now or _legacy_identity(recorded)):
        return None
    return now is not None and now["started"] == recorded.get("started")


def _group_alive(pid: int) -> bool | None:
    """A group is ended only when every non-zombie member has ended, not just its leader."""
    listed = repo.run("ps", "-axo", "pgid=,stat=")
    if listed.returncode:
        return None
    return any(int(fields[0]) == pid and not fields[1].startswith("Z")
               for line in listed.stdout.splitlines() if len(fields := line.split()) == 2)


def _stop_tree(recorded: dict[str, Any]) -> bool:
    """Stop an ungrouped run without signalling the terminal's shared process group."""
    targets = {recorded["pid"]: recorded}
    frozen = []
    try:
        deadline = time.monotonic() + 5
        while True:
            for pid, process in targets.items():
                if pid not in frozen:
                    live = _alive(process)
                    if live is None:
                        return False
                    if live:
                        os.kill(pid, signal.SIGSTOP)
                        frozen.append(pid)
            listed = repo.run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-axo",
                              "pid=,ppid=,lstart=,stat=")
            if listed.returncode:
                return False
            rows = [parts for line in listed.stdout.splitlines()
                    if len(parts := line.split()) == 8 and not parts[7].startswith("Z")]
            parents = {int(parts[0]) for parts in rows if int(parts[0]) in targets
                       and "UTC " + " ".join(parts[2:7]) == targets[int(parts[0])].get("started")}
            children = [parts for parts in rows if int(parts[1]) in parents and int(parts[0]) not in targets]
            if not children:
                break
            if time.monotonic() > deadline:
                return False
            for parts in children:
                targets[int(parts[0])] = {"pid": int(parts[0]), "started": "UTC " + " ".join(parts[2:7])}
        # Keep identities after parents exit and their descendants are reparented.
        # Kill while frozen: a termination handler must not fork an untracked child.
        for pid, process in reversed(list(targets.items())):
            if _alive(process) is True:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
        for _ in range(50):
            listed = repo.run("ps", "-axo", "pid=,stat=")
            if listed.returncode:
                return False
            live = {int(parts[0]) for line in listed.stdout.splitlines()
                    if len(parts := line.split()) == 2 and not parts[1].startswith("Z")}
            if all(pid not in live or _alive(process) is False for pid, process in targets.items()):
                return True
            time.sleep(0.1)
        return False
    except OSError:
        return False
    finally:
        for pid in frozen:
            if _alive(targets[pid]) is True:
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGCONT)


def _stop(recorded: dict[str, Any], group: bool) -> bool:
    """Stop a process, with its process group when `group`, and wait until it has gone: SIGTERM,
    then SIGKILL five seconds on. On Windows taskkill ends it and everything it started."""
    pid = recorded["pid"]
    if os.name != "nt":
        try:
            group = group and os.getpgid(pid) == pid
        except ProcessLookupError:
            pass  # A dedicated group can outlive its leader.
        except OSError:
            return False
        if not group:
            return _stop_tree(recorded)
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        with contextlib.suppress(OSError):  # it may have ended on its own meanwhile
            if os.name == "nt":
                repo.run("taskkill", "/T", "/F", "/PID", str(pid))
            elif group:
                os.killpg(pid, sig)
                os.killpg(pid, signal.SIGCONT)  # a stopped member acts on it too
            else:
                os.kill(pid, sig)
        for _ in range(50):
            if (_group_alive(pid) if group and os.name != "nt" else _alive(recorded)) is False:
                return True
            time.sleep(0.1)
    return False


def kill_driver_group(pid: int) -> bool:
    """End a dedicated POSIX driver group even when the record could not name its app-server."""
    # The group outlives its leader while any member remains.
    with contextlib.suppress(OSError):
        os.killpg(pid, signal.SIGKILL)
        for _ in range(300):  # SIGKILL only asks: wait until the group has no member
            os.killpg(pid, 0)  # raises once none is left
            time.sleep(0.1)
        return False
    return True


@contextlib.contextmanager
def _one_at_a_time(lock: Path) -> Iterator[None]:
    """Hold the lock's guard file while a call checks, clears or takes the lock, so two calls that
    find one stale lock never both clear it, and one clears another's new lock. The system lets
    go of the guard when its holder ends, however it ends, so it is never stale itself."""
    with lock.with_suffix(".guard").open("ab") as guard:
        if os.name != "nt":
            fcntl.flock(guard, fcntl.LOCK_EX)
            yield
            return
        guard.seek(0)
        while True:  # LK_LOCK gives up after ten seconds
            try:
                msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:
                pass
        try:
            yield
        finally:
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_UNLCK, 1)


def _dropped_if_dead(ticket: Path) -> bool:
    """Delete a ticket whose holder has ended, which is when its lock is free. True if deleted."""
    with ticket.open("ab") as handle:
        if not _try_lock(handle):
            return False
        _unlock(handle)
    ticket.unlink(missing_ok=True)
    return True


def _try_lock(handle: Any) -> bool:
    try:
        if os.name == "nt":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle: Any) -> None:
    """Windows wants its lock let go before the file closes; elsewhere closing lets go."""
    if os.name == "nt":
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
