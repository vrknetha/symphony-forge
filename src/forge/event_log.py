"""Append-only event history and a small, atomic live record for each agent run."""
import json
import os
import time
import uuid
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import codex, repo


def work_log(top: Path, item: str) -> Path:
    """The item's work log in `.git/forge/`, where its worker's progress goes."""
    return repo.forge_dir(top) / f"work-{item.replace('/', '-')}.log"


def record_timing(top: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *, worker_round: int | None = None) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    if worker_round is None:
        worker_round = (repo.read_state(item, top) or {}).get("round", 0)
    line = {"item": item, "round": worker_round, "step": step, "start": start,
            "seconds": round(time.monotonic() - clock, 3), "outcome": outcome}
    if model:
        line.update({key: model[key] for key in ("model", "effort") if key in model})
    try:
        with (repo.forge_dir(top) / "timings.jsonl").open("a", encoding="utf-8") as out:
            out.write(json.dumps(line) + "\n")
    except OSError:
        pass  # Timing is diagnostic; a full or unwritable Git directory must not fail the command.


def record_event(top: Path, item: str, event: str, **fields: Any) -> str:
    """Write an occurrence once; consumers use its random id, never its text or timestamp."""
    identity = str(uuid.uuid4())
    if "round" not in fields:
        fields["round"] = (repo.read_state(item, top) or {}).get("round", 0)
    line = {"id": identity, "item": item, "event": event, "at": repo.now(), **fields}
    append(top, line)
    return identity


@contextmanager
def record_run(top: Path, item: str, kind: str, **fields: Any):
    """Keep starts and ends even for a run entirely between two board refreshes."""
    identity = record_event(top, item, "run start", kind=kind, **fields)
    result = {"outcome": "failed", "run_id": identity,
              **{key: fields[key] for key in ("family", "model", "effort") if fields.get(key)}}
    if "round" in fields:
        result["round"] = fields["round"]
    try:
        yield result
    finally:
        record_event(top, item, "run end", kind=kind, **result)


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
    if progress := codex._json(live).get("progress"):
        _append(history, progress)
    _append(history, event)
    live.unlink(missing_ok=True)


def append(top: Path, event: dict[str, Any]) -> None:
    folder = repo.forge_dir(top)
    history = folder / "events.jsonl"
    if event["event"] == "run start" and "process" not in event:
        process = codex.identity(os.getpid()) or {"pid": os.getpid()}
        event["process"] = {key: process[key] for key in ("pid", "started") if key in process}
    with codex._one_at_a_time(folder / "events.lock"):
        if event["event"] == "run end":
            if not _live(folder, event["run_id"]).exists() and any(
                    row.get("event") == "run end" and row.get("run_id") == event["run_id"]
                    for row in _read(folder)):
                return
            _end(folder, event)
        else:
            _append(history, event)
        if event["event"] == "run start":
            codex._record(_live(folder, event["id"]), round=event.get("round"))
    if event["event"] == "item finished" or event["event"] == "run end" and event.get("kind") == "work":
        from forge import machine
        root = machine.main_checkout(top).as_posix()
        for entry in machine.entries():
            if (entry.get("native") and entry["kind"] == "work"
                    and entry["repo_root"] == root and entry["item"] == event["item"]
                    and (event["event"] == "item finished" or entry.get("round") == event.get("round"))):
                machine.leave(entry)
    if event["event"] == "item finished":
        clean_test_output(top, event["item"], merged=True)


def clean_test_output(top: Path, item: str | None = None, *, merged: bool = False) -> None:
    """Remove finished work's test output and, for a named item, its Antigravity data."""
    from forge import antigravity, machine, story

    if item is not None:
        antigravity.clean_finished_data(top, item, merged=merged)
    folder = repo.forge_dir(top)
    logs = {path.name for path in folder.glob("test-*.log")}
    results = {path.name: path.stem.removeprefix(prefix)
               for prefix in ("test-results-", "replay-results-")
               for path in folder.glob(f"{prefix}*.txt")}
    if not logs and not results:
        return
    root = machine.main_checkout(top).as_posix()
    active = {entry["item"] for entry in machine.entries()
              if entry["kind"] == "test" and entry["repo_root"] == root and entry["item"]}
    if item in active:
        return
    if item is None:
        live = {entry.get("branch", "").removeprefix("refs/heads/")
                for entry in story.live_worktree_entries(top)}
        live.update((repo.default_branch(top), "HEAD"))
        live_items = {branch.partition("/")[2] for branch in live
                      if branch.startswith(("fix/", "task/", "story/", "forge/"))}
        # A cached pass can write results without any test event for the item.
        kept = live_items | {name.replace("/", "-") for name in live | active} | {""}
        expired = {name for name, owner in results.items() if owner not in kept}
    else:
        expired = {name for name, owner in results.items() if owner == item.replace("/", "-")}
    events = []
    if logs:
        with codex._one_at_a_time(folder / "events.lock"):
            events = _read(folder)
    for event in events:
        name = event.get("item")
        if (event.get("kind") != "test" or not isinstance(name, str)
                or not repo.ITEM.fullmatch(name) or name in active):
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


def record_progress(top: Path, item: str, run_id: str, **fields: Any) -> None:
    """Coalesce a run's live updates into at most one record per ten seconds."""
    folder = repo.forge_dir(top)
    history = folder / "events.jsonl"
    with codex._one_at_a_time(folder / "events.lock"):
        live = _live(folder, run_id)
        saved = codex._json(live)
        if not saved:
            # A run started on the earlier release may still be running after upgrade.
            events = _read(folder)
            start = next(row for row in events if row.get("id") == run_id)
            saved = {"round": start.get("round"), "progress": next((row for row in reversed(events)
                     if row.get("event") == "progress" and row.get("run_id") == run_id), None)}
        old = saved.get("progress") or {}
        stamp = repo.now()
        same = bool(old) and (datetime.fromisoformat(stamp) - datetime.fromisoformat(
            old["recorded_at"])).total_seconds() < 10
        if old and not same:
            _append(history, old)
        event = {**old, "id": old["id"] if same else str(uuid.uuid4()), "item": item,
                 "event": "progress", "run_id": run_id, "kind": "progress",
                 "round": saved["round"], "at": stamp, **fields}
        if not same:
            event.update(recorded_at=stamp, _position=[history.stat().st_size, time.time_ns()])
        codex._record(live, round=saved["round"], progress=event)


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
        event = codex._json(path).get("progress")
        if not event:
            continue
        position = event.pop("_position", [offset, float("inf")])
        if event["id"] in progress_ids:
            rows[progress_ids[event["id"]]] = event
        else:
            positions.append(position)
            rows.append(event)
    return [event for _, event in sorted(zip(positions, rows), key=lambda pair: pair[0])]


def read(top: Path) -> list[dict[str, Any]]:
    from forge import machine

    folder = repo.forge_dir(top)
    with codex._one_at_a_time(folder / "events.lock"):
        rows = _read(folder)
        ended = {row.get("run_id") for row in rows if row.get("event") == "run end"}
        open_runs = [row for row in rows if row.get("event") == "run start"
                     and row.get("id") not in ended and isinstance(row.get("process"), dict)
                     and isinstance(row["process"].get("pid"), int)]
        identities = machine._identities({row["process"]["pid"] for row in open_runs})
        for start in open_runs:
            if not machine._running(start["process"], identities):
                end = {key: start[key] for key in
                       ("item", "kind", "round", "family", "model", "effort", "requested") if key in start}
                end.update(id=str(uuid.uuid4()), event="run end", run_id=start["id"],
                           at=repo.now(), outcome="interrupted", end_known=False)
                _end(folder, end)
                rows.append(end)
        return rows
