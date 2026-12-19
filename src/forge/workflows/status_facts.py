"""Shared status facts and timing primitives used below board, release, and runner callers."""
from __future__ import annotations

import functools
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import repo

Item = dict[str, Any]
STATE = re.compile(r"\.factory/(?:stories/(?P<key>[A-Z][A-Z0-9-]*)/(?:story|tasks/(?P<task>[A-Z0-9][A-Z0-9-]*))"
                   r"|fixes/(?P<fix>[a-z0-9][a-z0-9-]*))\.json")


def when(value: Any) -> datetime | None:
    return _timestamp(value) if isinstance(value, str) else None


@functools.lru_cache(maxsize=8192)
def _timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def event_history(top: Path) -> tuple[list[Item], dict[str, list[Item]]]:
    def read():
        from forge.workflows import event_log
        recorded, by_item = event_log.read(top), {}
        for event in recorded:
            by_item.setdefault(event.get("item"), []).append(event)
        return recorded, by_item
    return repo.command_fact("board events", top, read)


def active_runs(top: Path, item: str, activity: list[Item] | None = None,
                round_number: int | None = None) -> list[Item]:
    from forge.workflows import item_time, native
    if activity is None:
        activity = event_history(top)[1].get(item, [])
    ended = {e.get("run_id") for e in activity if e.get("event") == "run end"}
    runs = []
    for event in activity:
        if (event.get("event") != "run start" or event.get("id") in ended
                or round_number is not None and event.get("round") is not None
                and event["round"] != round_number):
            continue
        kind = event.get("kind")
        if kind == "forge":  # Close and recovery measure time without reserving the item.
            continue
        if kind in ("work", "worker") and not native.worker_alive(top, item, kind, event.get("round")):
            continue
        if kind in ("test", "read") and not item_time.live_step(item, event, activity, item_time.live_lanes(top)):
            continue
        runs.append(event)
    return runs
