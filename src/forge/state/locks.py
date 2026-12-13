"""Shared, cross-process file locks."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
else:
    import fcntl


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
