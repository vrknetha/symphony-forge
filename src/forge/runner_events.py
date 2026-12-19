"""Compatibility path for the native OS runner event adapter."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from forge.adapters import runner_events as _canonical


def tidy_finished(
    tidy_fn: Callable[[Path], int],
    top: Path,
    *,
    pending_fn: Callable[[Path], Any] | None = None,
) -> None:
    """Preserve the legacy two-argument Windows retry call via recovery."""
    if pending_fn is None and _canonical.os.name == "nt":
        from forge import recovery

        pending_fn = recovery.pending_cleanups
    return _canonical.tidy_finished(tidy_fn, top, pending_fn=pending_fn)


def __getattr__(name: str):
    return getattr(_canonical, name)


def __dir__() -> list[str]:
    return sorted({*globals(), *dir(_canonical)})
