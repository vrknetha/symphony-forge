"""Append-only event history and atomic live records in the shared Forge directory."""

import json
import os
import time
import uuid
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from forge.state.item_records import ITEM, now
from forge.state.locks import _one_at_a_time
from forge.state.run_files import read_record, write_record


def record_timing(folder: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *, worker_round: int) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    line = {"item": item, "round": worker_round, "step": step, "start": start,
            "seconds": round(time.monotonic() - clock, 3), "outcome": outcome}
    if model:
        line.update({key: model[key] for key in ("model", "effort") if key in model})
    with (folder / "timings.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(line) + "\n")


def _append(path: Path, event: dict[str, Any]) -> None:
    with path.open("a+b") as out:
        end = out.tell()
        if end:
            out.seek(end - 1)
            if out.read(1) != b"\n":
                # An interrupted append can leave only its final line unfinished.
                cursor = end
                while cursor:
                    length = min(cursor, 8192)
                    cursor -= length
                    out.seek(cursor)
                    chunk = out.read(length)
                    newline = chunk.rfind(b"\n")
                    if newline >= 0:
                        cursor += newline + 1
                        break
                out.truncate(cursor)
        out.write((json.dumps(event) + "\n").encode("utf-8"))
        out.flush()
        os.fsync(out.fileno())  # Persist history before replacing or removing its live copy.


def _live(folder: Path, run_id: str) -> Path:
    path = folder / "progress" / f"{run_id}.json"
    path.parent.mkdir(exist_ok=True)
    return path


def _end(folder: Path, event: dict[str, Any]) -> None:
    live = _live(folder, event["run_id"])
    history = folder / "events.jsonl"
    progress = read_record(live).get("progress") or {}
    if progress:
        _append(history, progress)
    if event.get("family") in ("claude", "codex", "antigravity"):
        for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
            event.setdefault(key, progress.get(key))
    _append(history, event)
    live.unlink(missing_ok=True)


def append(folder: Path, event: dict[str, Any]) -> bool:
    """Return whether the event was added."""
    history = folder / "events.jsonl"
    with _one_at_a_time(folder / "events.lock"):
        if event["event"] == "run end":
            if not _live(folder, event["run_id"]).exists() and any(
                    row.get("event") == "run end" and row.get("run_id") == event["run_id"]
                    for row in _read(folder)):
                return False
            _end(folder, event)
        else:
            _append(history, event)
        if event["event"] == "run start":
            write_record(_live(folder, event["id"]), round=event.get("round"))
    return True


def clean_test_output(folder: Path, item: str | None, active: set[str], live: set[str],
                      logs: set[str], results: dict[str, str]) -> None:
    if item is None:
        live_items = {branch.partition("/")[2] for branch in live
                      if branch.startswith(("fix/", "task/", "story/", "forge/"))}
        # A cached pass can write results without any test event for the item.
        kept = live_items | {name.replace("/", "-") for name in live | active} | {""}
        expired = {name for name, owner in results.items() if owner not in kept}
    else:
        expired = {name for name, owner in results.items() if owner == item.replace("/", "-")}
    events = []
    if logs:
        with _one_at_a_time(folder / "events.lock"):
            events = _read(folder)
    for event in events:
        name = event.get("item")
        if (event.get("kind") != "test" or not isinstance(name, str)
                or not ITEM.fullmatch(name) or name in active):
            continue
        flattened = name.replace("/", "-")
        branch = event.get("test_branch")
        if branch == "":
            continue
        if item is not None:
            if name != item:
                continue
        elif branch is not None:
            if branch in live:
                continue
        elif name in live or flattened in live_items:
            continue
        if event.get("event") == "run start":
            identity = event.get("id")
        elif event.get("event") == "lane joined":
            identity = event.get("lane_id")
        else:
            continue
        filename = f"test-{identity}.log"
        if filename in logs:
            expired.add(filename)
    for filename in expired:
        with suppress(OSError):
            (folder / filename).unlink(missing_ok=True)


def record_progress(folder: Path, item: str, run_id: str, **fields: Any) -> None:
    """Coalesce a run's live updates into at most one record per ten seconds."""
    history = folder / "events.jsonl"
    with _one_at_a_time(folder / "events.lock"):
        live = _live(folder, run_id)
        saved = read_record(live)
        if not saved:
            # A run started on the earlier release may still be running after upgrade.
            events = _read(folder)
            start = next(row for row in events if row.get("id") == run_id)
            saved = {"round": start.get("round"), "progress": next((row for row in reversed(events)
                     if row.get("event") == "progress" and row.get("run_id") == run_id), None)}
        old = saved.get("progress") or {}
        stamp = now()
        same = bool(old) and (datetime.fromisoformat(stamp) - datetime.fromisoformat(
            old["recorded_at"])).total_seconds() < 10
        if old and not same:
            _append(history, old)
        event = {**old, "id": old["id"] if same else str(uuid.uuid4()), "item": item,
                 "event": "progress", "run_id": run_id, "kind": "progress",
                 "round": saved["round"], "at": stamp, **fields}
        if not same:
            event.update(recorded_at=stamp, _position=[history.stat().st_size, time.time_ns()])
        write_record(live, round=saved["round"], progress=event)


def _read(folder: Path) -> list[dict[str, Any]]:
    history = folder / "events.jsonl"
    rows, positions, progress_ids = [], [], {}
    offset = 0
    for line in history.read_bytes().splitlines(keepends=True) if history.is_file() else []:
        try:
            event = json.loads(line)
            if isinstance(event, dict):
                position = event.pop("_position", [offset, float("inf")])
                identity = event.get("id") if event.get("event") == "progress" else None
                if identity and identity in progress_ids:
                    rows[progress_ids[identity]] = event
                else:
                    if identity:
                        progress_ids[identity] = len(rows)
                    positions.append(position)
                    rows.append(event)
        except ValueError:
            pass
        offset += len(line)
    for path in (folder / "progress").glob("*.json"):
        event = read_record(path).get("progress")
        if not event:
            continue
        position = event.pop("_position", [offset, float("inf")])
        if event["id"] in progress_ids:
            rows[progress_ids[event["id"]]] = event
        else:
            positions.append(position)
            rows.append(event)
    return [event for _, event in sorted(zip(positions, rows), key=lambda pair: pair[0])]


def read(
    folder: Path, interrupted: Callable[[list[dict[str, Any]]], Iterable[dict[str, Any]]],
) -> list[dict[str, Any]]:
    # Check the processes while the lock still protects this snapshot.
    with _one_at_a_time(folder / "events.lock"):
        rows = _read(folder)
        ended = {row.get("run_id") for row in rows if row.get("event") == "run end"}
        open_runs = [row for row in rows if row.get("event") == "run start"
                     and row.get("id") not in ended and isinstance(row.get("process"), dict)
                     and isinstance(row["process"].get("pid"), int)]
        for start in interrupted(open_runs):
            end = {key: start[key] for key in
                   ("item", "kind", "round", "family", "model", "effort", "requested") if key in start}
            end.update(id=str(uuid.uuid4()), event="run end", run_id=start["id"],
                       at=now(), outcome="interrupted", end_known=False)
            _end(folder, end)
            rows.append(end)
        return rows
