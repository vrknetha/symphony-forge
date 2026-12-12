"""Connect event storage to repository paths, process identity and machine lanes."""

import os
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from forge import repo
from forge.state import event_log
from forge.state.event_log import _append as _append, _end as _end, _live as _live, _read as _read


def work_log(top: Path, item: str) -> Path:
    """The item's work log in `.git/forge/`, where its worker's progress goes."""
    return repo.forge_dir(top) / f"work-{item.replace('/', '-')}.log"


def record_timing(top: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *, worker_round: int | None = None) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    if worker_round is None:
        worker_round = (repo.read_state(item, top) or {}).get("round", 0)
    # Timing is diagnostic. An unwritable Git directory must not fail the command.
    with suppress(OSError):
        event_log.record_timing(repo.forge_dir(top), item, step, start, clock, outcome, model,
                                worker_round=worker_round)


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


def append(top: Path, event: dict[str, Any]) -> None:
    folder = repo.forge_dir(top)
    if event["event"] == "run start" and "process" not in event:
        from forge import codex

        process = codex.identity(os.getpid()) or {"pid": os.getpid()}
        event["process"] = {key: process[key] for key in ("pid", "started") if key in process}
    if not event_log.append(folder, event):
        return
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
    live = set()
    if item is None:
        live = {entry.get("branch", "").removeprefix("refs/heads/")
                for entry in story.live_worktree_entries(top)}
        live.update((repo.default_branch(top), "HEAD"))
    event_log.clean_test_output(folder, item, active, live, logs, results)


def record_progress(top: Path, item: str, run_id: str, **fields: Any) -> None:
    event_log.record_progress(repo.forge_dir(top), item, run_id, **fields)


def read(top: Path) -> list[dict[str, Any]]:
    from forge import machine

    def interrupted(open_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        identities = machine._identities({row["process"]["pid"] for row in open_runs})
        return [start for start in open_runs if not machine._running(start["process"], identities)]

    return event_log.read(repo.forge_dir(top), interrupted)
