"""Bounded event history and atomic live records in the shared Forge directory."""

import json
import os
import time
import uuid
from collections import deque
from collections.abc import Callable, Iterable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from forge.state.item_records import ITEM, now
from forge.state.locks import _one_at_a_time
from forge.state.retention import complete_end
from forge.state.run_files import read_record, write_record

EVENT_LIMIT = 16 * 1024 * 1024


def _lines(folder: Path):
    history = folder / "events.jsonl"
    if history.is_file():
        with history.open("rb") as source:
            end = complete_end(source, os.fstat(source.fileno()).st_size)
            source.seek(0)
            offset = 0
            while offset < end and (line := source.readline()):
                with suppress(ValueError):
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield offset, len(line), row
                offset += len(line)


def _version(stat: os.stat_result) -> tuple[int, int, int]:
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def history_rows(folder: Path, snapshot: dict | None = None):
    lines = _lines(folder)
    if snapshot is not None and (stat := (folder / "events.jsonl").stat()).st_size <= EVENT_LIMIT:
        # Save offsets too. Live progress can change between cleanup and the board read.
        lines = list(lines)
        snapshot[_version(stat)] = lines
    for _, _, row in lines:
        yield row


def _encoded(row: dict[str, Any]) -> bytes:
    # The replacement stores rows in order, without the live position hint.
    if "_position" in row:
        row = {k: v for k, v in row.items() if k != "_position"}
    return (json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def _progress(folder: Path):
    for path in (folder / "progress").glob("*.json"):
        if event := read_record(path).get("progress"):
            yield event


def compact(folder: Path, preserve: set[str], output_ids: set[str]) -> None:
    """Budget completed groups by their last event. Open groups stay recoverable."""
    path = folder / "events.jsonl"
    if not path.is_file() or path.stat().st_size <= EVENT_LIMIT:
        return
    with _one_at_a_time(folder / "events.lock"):
        if path.stat().st_size <= EVENT_LIMIT:
            return
        # Count live progress once, even if an earlier pass already placed it
        # in history. _ordered keeps its position but writes the live fields.
        live = list(_progress(folder))
        live_ids = {event["id"] for event in live if event.get("id")}
        live_size = sum(len(_encoded(event)) for event in live)
        # Index offsets and replacement sizes only. A run that spans the entire
        # file can end near the tail, so a fixed tail read would lose its start.
        pending: dict[str, list[tuple[int, int]]] = {}
        merge_waits: dict[str, set[str]] = {}
        recent: deque[tuple[int, list[tuple[int, int]]]] = deque()
        required = set()
        size = 0
        count = 0
        for count, (offset, _, row) in enumerate(_lines(folder), 1):
            kind = row.get("event")
            length = 0 if kind == "progress" and row.get("id") in live_ids else len(_encoded(row))
            span = (offset, length)
            if kind in ("run start", "worker question", "owner wait start", "lane joined"):
                key = row.get("lane_id") if kind == "lane joined" else row.get("id")
                if key:
                    pending[key] = [span]
                    if kind == "owner wait start" and row.get("reason") == "merge" and row.get("item"):
                        merge_waits.setdefault(row["item"], set()).add(key)
                    continue
            if kind in ("run end", "progress"):
                key = row.get("run_id")
            elif kind == "owner wait end":
                key = row.get("wait_id")
                if waits := merge_waits.get(row.get("item")):
                    waits.discard(key)
            else:
                key = row.get("lane_id")
            if key in pending and kind not in ("run end", "owner wait end", "lane left"):
                pending[key].append(span)
                continue
            group = pending.pop(key, [])
            if kind == "item finished":
                # Human merges finish the wait without a separate wait end.
                for wait in merge_waits.pop(row.get("item"), ()):
                    group.extend(pending.pop(wait, []))
            group.append(span)
            if kind == "item finished" and row.get("item") in preserve:
                required.add(span)
            elif kind in ("run end", "lane left") and key in output_ids:
                # Retry needs ownership and completion, not all the old output.
                required.update((group[0], span))
            cost = sum(n for _, n in group)
            if cost > EVENT_LIMIT and (kind != "run end" or len(group) <= 2):
                continue
            recent.append((cost, group))
            size += cost
            # Keep the group across the cutoff until we know how much of its
            # progress fits between the start and end.
            while size - recent[0][0] >= EVENT_LIMIT:
                size -= recent.popleft()[0]

        for group in pending.values():
            required.update(group)
        # Recovery takes priority. Charge only the extra bytes of each group,
        # newest first, so retained output evidence doesn't count twice.
        remaining = EVENT_LIMIT - live_size - sum(n for _, n in required)
        if remaining <= 0 and len(required) == count:
            return  # Only recovery data remains. Rewriting it cannot free space.
        for _, group in reversed(recent):
            group = [span for span in group if span not in required]
            cost = sum(n for _, n in group)
            if cost > remaining and len(group) > 2:
                # A verbose run can exceed the entire budget. Keep its endpoints
                # and the newest progress that fits between them.
                cost = group[0][1] + group[-1][1]
                first = len(group) - 1
                while first > 1 and cost + group[first - 1][1] <= remaining:
                    first -= 1
                    cost += group[first][1]
                group = [group[0], *group[first:]]
            if cost > remaining:
                break
            required.update(group)
            remaining -= cost

        def selected():
            with path.open("rb") as source:
                for start, _ in sorted(required):
                    source.seek(start)
                    line = source.readline()
                    yield start, len(line), json.loads(line)

        # Materialize live progress at its original position. Its live copy
        # still supplies newer fields by id, even across a crash during rename.
        temp = path.with_suffix(".jsonl.tmp")
        try:
            with temp.open("wb") as out:
                for row in _ordered(selected(), live):
                    out.write(_encoded(row))
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def record_timing(folder: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *,
                  worker_round: int, cause: str | None = None,
                  after_clean: bool | None = None, mechanical: bool | None = None) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    line: dict[str, Any] = {"item": item, "round": worker_round, "step": step, "start": start,
                            "seconds": round(time.monotonic() - clock, 3), "outcome": outcome}
    if model:
        line.update({key: model[key] for key in ("model", "effort") if key in model})
    if cause is not None:
        line["cause"] = cause
    if after_clean is not None:
        line["after_clean"] = after_clean
    if mechanical is not None:
        line["mechanical"] = mechanical
    with (folder / "timings.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(line) + "\n")


def _append(path: Path, event: dict[str, Any]) -> None:
    with path.open("a+b") as out:
        end = out.tell()
        if end:
            out.seek(end - 1)
            if out.read(1) != b"\n":
                out.truncate(complete_end(out, end))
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
                    for row in history_rows(folder)):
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
            events = [row for row in history_rows(folder) if row.get("kind") == "test"
                      and (f"test-{row.get('id')}.log" in logs or f"test-{row.get('lane_id')}.log" in logs)]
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
    return _ordered(_lines(folder), _progress(folder))


def _ordered(lines: Iterable[tuple[int, int, dict[str, Any]]],
             live: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    rows, positions, progress_ids = [], [], {}

    def add(event: dict[str, Any], offset: int) -> None:
        position = event.pop("_position", [offset, float("inf")])
        identity = event.get("id") if event.get("event") == "progress" else None
        if identity and identity in progress_ids:
            rows[progress_ids[identity]] = event
        else:
            if identity:
                progress_ids[identity] = len(rows)
            positions.append(position)
            rows.append(event)

    offset = 0
    for start, length, event in lines:
        add(event, start)
        offset = start + length
    for event in live:
        add(event, offset)
    return [event for _, event in sorted(zip(positions, rows), key=lambda pair: pair[0])]


def read(
    folder: Path, interrupted: Callable[[list[dict[str, Any]]], Iterable[dict[str, Any]]],
    snapshot: dict | None = None,
) -> list[dict[str, Any]]:
    # Check the processes while the lock still protects this snapshot.
    with _one_at_a_time(folder / "events.lock"):
        # Consume the scan once, only if no writer appended or replaced the file.
        lines = None
        if snapshot:
            version, saved = snapshot.popitem()
            history = folder / "events.jsonl"
            if history.is_file() and _version(history.stat()) == version:
                lines = saved
        rows = _read(folder) if lines is None else _ordered(lines, _progress(folder))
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
