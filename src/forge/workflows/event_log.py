"""Connect event storage to repository paths, process identity and machine lanes."""

import json
import os
import subprocess
import uuid
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from forge import repo
from forge.state import event_log
from forge.state.event_log import _append as _append, _end as _end, _live as _live, _read as _read
from forge.state.locks import _dropped_if_dead, _one_at_a_time, _try_lock, _unlock
from forge.state.retention import THREAD_LIMIT, trim_thread
from forge.state.run_files import item_file, read_record


def work_log(top: Path, item: str) -> Path:
    """The item's work log in `.git/forge/`, where its worker's progress goes."""
    return repo.forge_dir(top) / f"work-{item.replace('/', '-')}.log"


def record_timing(top: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *,
                  worker_round: int | None = None, cause: str | None = None,
                  after_clean: bool | None = None, mechanical: bool | None = None) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    if worker_round is None:
        worker_round = (repo.read_state(item, top) or {}).get("round", 0)
    # Timing is diagnostic. An unwritable Git directory must not fail the command.
    with suppress(OSError):
        event_log.record_timing(repo.forge_dir(top), item, step, start, clock, outcome, model,
                                worker_round=worker_round, cause=cause,
                                after_clean=after_clean, mechanical=mechanical)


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
    if kind == "ask":
        fields["checkout"] = top.resolve().as_posix()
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
        from forge.workflows import codex

        process = codex.identity(os.getpid()) or {"pid": os.getpid()}
        event["process"] = {key: process[key] for key in ("pid", "started") if key in process}
    if not event_log.append(folder, event):
        return
    if event["event"] == "item finished" or event["event"] == "run end" and event.get("kind") == "work":
        from forge.workflows import machine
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
    from forge.workflows import antigravity, machine, story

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


@contextmanager
def _idle(guard: Path):
    """Skip a guard in use instead of waiting for its owner to finish."""
    with guard.open("ab") as handle:
        if not _try_lock(handle):
            yield False
            return
        try:
            yield True
        finally:
            _unlock(handle)


def _clean_item(top: Path, folder: Path, item: str, paths: set[Path]) -> None:
    from forge.workflows import native

    lock = item_file(folder, item, ".lock", "Build", create=False)
    record = read_record(lock.with_suffix(".json"))
    if any(record.get(k) for k in ("pending", "question", "native_round")) or native.lock_alive(lock) is not False:
        return
    receipt = read_record(folder / "ready" / f"{item}.json")
    archiving = receipt.get("pending_archives") or (
        receipt and not receipt.get("tidied") and repo.merge_setting(top) == "agent")
    for path in paths:
        if archiving and record.get("conversation") and record.get("claude") and path.name.startswith("work-"):
            continue  # Earlier records use the launch log to choose between the two chats.
        if path.parent == folder:
            path.unlink(missing_ok=True)
    if any(p.parent == lock.parent for p in paths):
        guard = lock.with_suffix(".guard")
        with _idle(guard) as idle:
            if not idle or native.lock_alive(lock) is not False:
                return
            if not archiving:
                lock.with_suffix(".log").unlink(missing_ok=True)
            lock.unlink(missing_ok=True)
        _dropped_if_dead(guard)


def _maintain(top: Path, folder: Path, only: str | None = None, *, share_history: bool = False) -> None:
    history = folder / "events.jsonl"
    oversized = history.is_file() and history.stat().st_size > event_log.EVENT_LIMIT
    files = {p.name: p for pattern in ("review-*.log", "review-*.json", "work-*.log",
                                      "pr-body-*.md", "worktree-*.guard") for p in folder.glob(pattern)}
    threads = folder / "threads"
    builds: dict[str, set[Path]] = {}
    large = {}
    for path in threads.rglob("*"):
        if path.suffix not in (".lock", ".guard", ".log", ".json") or path.is_symlink():
            continue
        family, *parts = path.relative_to(threads).with_suffix("").parts
        item = "/".join(parts)
        match = repo.ITEM.fullmatch(item)
        if match and ((family == "task" and match["task"]) or (family == "fix" and match["fix"])):
            builds.setdefault(item, set())
            if path.suffix != ".json":
                builds[item].add(path)
        if (not only and family in ("task", "fix", "story", "read", "ask")
                and path.suffix == ".log" and path.stat().st_size > THREAD_LIMIT):
            large[path] = item
    if not files and not any(builds.values()) and not large and not oversized:
        return

    from forge.workflows import machine, native, story, task
    from forge.board import STATE

    finished = {only} if only else set()
    owners = set(builds)
    outputs: dict[str, set[str]] = {}
    running = {}
    if history.is_file():
        with _one_at_a_time(folder / "events.lock"):
            snapshot = repo.command_fact("retained history", top, dict) if share_history else None
            for row in event_log.history_rows(folder, snapshot):
                item = row.get("item")
                if not isinstance(item, str) or not repo.ITEM.fullmatch(item):
                    continue
                owners.add(item)
                if row.get("event") == "item finished":
                    finished.add(item)
                if row.get("event") == "run end":
                    running.pop(row.get("run_id"), None)
                elif row.get("event") == "run start" and isinstance(row.get("process"), dict):
                    running[row.get("id")] = (item, row["process"])
                if row.get("kind") == "review" and row.get("event") == "run start":
                    name = f"review-{row.get('id')}.log"
                    if name in files:
                        outputs.setdefault(name, set()).add(item)

    # Pre-upgrade work may have only its state on the default branch left.
    landed = repo.run("git", "ls-tree", "-r", "--name-only", story.landed_ref(top), "--", ".factory", cwd=top)
    for rel in landed.stdout.splitlines():
        if (state := STATE.fullmatch(rel)) and (state["task"] or state["fix"]):
            finished.add(state["fix"] or f"{state['key']}/{state['task']}")
    root = machine.main_checkout(top).as_posix()
    active = {entry["item"] for entry in machine.entries(read_only=True)
              if entry.get("repo_root") == root and entry.get("item")}
    active.update(item for item, process in running.values()
                  if isinstance(process.get("pid"), int) and machine._running(process))
    for name, items in outputs.items():
        if len(items) == 1:
            builds.setdefault(next(iter(items)), set()).add(files[name])
    if files and finished:
        # A newly started checkout may not have written any events yet.
        for entry in story.live_worktree_entries(top):
            branch = entry.get("branch", "").removeprefix("refs/heads/")
            if found := task.branch_item(branch, Path(entry["worktree"])):
                owners.add(found[0])
    names: dict[str, set[str]] = {}
    for item in owners | finished | active:
        names.setdefault(item.replace("/", "-").casefold(), set()).add(item)

    deferred = set()
    for item in ({only} if only else finished):
        flat = item.replace("/", "-")
        paths = builds.get(item, set()).copy()
        key = f"worktree-{flat.casefold()}"
        guard = files.get(key + ".guard")
        if names[flat.casefold()] == {item}:
            paths.update(files[name] for name in (f"work-{flat}.log", f"review-{flat}.json",
                                                  f"pr-body-{flat}.md") if name in files)
        else:
            guard = None
        if not paths and not guard:
            continue
        deferred.add(item)
        if item in active:
            continue
        with suppress(OSError):
            if guard:
                with _idle(guard) as idle:
                    if not idle or any(not _dropped_if_dead(p) for p in folder.glob(key + ".*.use")):
                        continue
                    _clean_item(top, folder, item, paths)
                _dropped_if_dead(guard)
            elif names[flat.casefold()] != {item} or not any(
                    not _dropped_if_dead(p) for p in folder.glob(key + ".*.use")):
                _clean_item(top, folder, item, paths)
            if not any(p.exists() for p in paths):
                deferred.discard(item)

    for path, item in large.items():
        if item in active or not path.exists():
            continue
        if path in builds.get(item, ()) and (item in finished or (folder / "ready" / f"{item}.json").exists()):
            continue
        lock = path.with_suffix(".lock")
        with suppress(OSError, ValueError), _idle(path.with_suffix(".guard")) as idle:
            if idle and native.lock_alive(lock) is False:
                record = read_record(path.with_suffix(".json"))
                if any(record.get(k) for k in ("pending", "question", "native_round")):
                    continue
                # The saved chat survives trimming. Only build logs can hold
                # additional conversations that merge still needs to archive.
                if path in builds.get(item, ()):
                    saved = record.get("conversation")
                    with path.open("rb") as log:
                        turns = (json.loads(line) for line in log if line.endswith(b"\n"))
                        if any(not isinstance(turn, dict) or turn.get("conversation") not in (None, saved)
                               for turn in turns):
                            continue
                trim_thread(path)
    if oversized and not only:
        clean_test_output(top)
        output_ids = {path.stem.partition("-")[2] for pattern in ("review-*.log", "test-*.log")
                      for path in folder.glob(pattern)}
        event_log.compact(folder, deferred, output_ids)


def retain_local(top: Path, *, share_history: bool = False) -> None:
    """Run before a command reads shared history, including in an idle checkout."""
    from forge import runner_log

    folder = repo._common_path(top) / "forge"
    if folder.is_dir():
        with suppress(OSError):
            runner_log.retain(folder)
        with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
            _maintain(top, folder, share_history=share_history)


def clean_finished_item(top: Path, item: str) -> None:
    """Run after the last use of the pull request draft and worktree guard."""
    with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
        _maintain(top, repo._common_path(top) / "forge", item)


def record_progress(top: Path, item: str, run_id: str, **fields: Any) -> None:
    event_log.record_progress(repo.forge_dir(top), item, run_id, **fields)


def attempt_ended(top: Path, lane_id: str) -> bool:
    """Keep the stop command's confirmed end when the test parent returns later."""
    return any(row.get("lane_id") == lane_id and row.get("event") == "test attempt end"
               for row in event_log.history_rows(repo.forge_dir(top)))


def read(top: Path) -> list[dict[str, Any]]:
    from forge import item_time
    from forge.workflows import machine

    folder = repo._common_path(top) / "forge"
    if not folder.is_dir():
        return []

    def interrupted(open_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        identities = machine._identities({row["process"]["pid"] for row in open_runs})
        return [start for start in open_runs if not machine._running(start["process"], identities)]

    rows = event_log.read(folder, interrupted, repo.command_fact("retained history", top, dict))
    # Keep the parent's interruption in history, but its child can still own a live test lane.
    interrupted_tests = {row.get("run_id") for row in rows if row.get("event") == "run end"
                         and row.get("kind") == "test" and row.get("end_known") is False}
    if interrupted_tests:
        live = {lane["run_id"] for lane in item_time.live_lanes(top).values()
                if lane.get("kind") == "test" and lane.get("run_id")}
        if running := interrupted_tests & live:
            return [row for row in rows if not (row.get("event") == "run end"
                    and row.get("end_known") is False and row.get("run_id") in running)]
    return rows
