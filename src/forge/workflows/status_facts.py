"""Shared status facts and timing primitives used below board, release, and runner callers."""
from __future__ import annotations

import functools
import re
from datetime import datetime, timezone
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


def parsed_when(text: Any) -> datetime | None:
    return _parsed_time(str(text))


@functools.lru_cache(maxsize=8192)
def _parsed_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    except ValueError:
        return None


def rollup(pr: Item) -> list[Item]:
    try:
        commit = pr["commits"]["nodes"][-1]["commit"]
        if not pr.get("headRefOid") or commit.get("oid") != pr["headRefOid"]:
            return []
        nodes = commit["statusCheckRollup"]["contexts"]["nodes"]
        return [{**n, "startedAt": n.get("createdAt")} if n.get("__typename") == "StatusContext" else n
                for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []
    except (KeyError, TypeError, IndexError):
        return []


def branch_tips(top: Path) -> dict[str, str]:
    return repo.command_fact(("commits", "ref tips"), top, lambda: dict(
        line.split("\0", 1) for line in repo.git(
            "for-each-ref", "--format=%(refname)%00%(objectname)",
            "refs/heads", "refs/remotes", cwd=top).splitlines()))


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
