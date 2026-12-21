"""Compatibility path for forge.workflows.runner_claim."""
from __future__ import annotations

from forge.workflows import runner_claim as _canonical


def __getattr__(name: str):
    if name == "publish_owner_stop":
        from forge.workflows import runner_recovery

        return runner_recovery.publish_owner_stop
    return getattr(_canonical, name)


def __dir__() -> list[str]:
    return sorted({*globals(), *dir(_canonical), "publish_owner_stop"})
