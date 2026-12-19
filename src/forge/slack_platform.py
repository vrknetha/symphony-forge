"""Compatibility path for the state Slack platform helpers."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from forge.state import slack_platform as _canonical


def stop_listener_process(
    pid: int,
    inbox_path: Path,
    *,
    shutdown: Callable[[Path], bool] | None = None,
) -> bool:
    """Preserve the legacy two-argument Windows call via slack_inbox."""
    if shutdown is None and _canonical.os.name == "nt":
        from forge.state import slack_inbox

        shutdown = slack_inbox.request_shutdown
    return _canonical.stop_listener_process(pid, inbox_path, shutdown=shutdown)


def __getattr__(name: str):
    return getattr(_canonical, name)


def __dir__() -> list[str]:
    return sorted({*globals(), *dir(_canonical)})
