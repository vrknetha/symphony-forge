"""Compatibility path for forge.workflows.work_queue."""
from __future__ import annotations

from forge.workflows import work_queue as _canonical

_MOVED = ("blocked_story", "story_blockers")


def __getattr__(name: str):
    if name in _MOVED:
        from forge.workflows import workqueue

        return getattr(workqueue, name)
    return getattr(_canonical, name)


def __dir__() -> list[str]:
    return sorted({*globals(), *dir(_canonical), *_MOVED})
