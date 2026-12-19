"""Connect event storage to repository paths, process identity and machine lanes."""

import functools
import json
import os
import re
import uuid
from collections.abc import Callable
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from forge.git.item_records import read_state
from forge.git.transport import _common_path, command_fact, forge_dir, git, run
from forge.state.item_records import now, state_path
from forge.adapters import process_control
from forge.state import event_log
from forge.state.event_log import _append as _append, _end as _end, _live as _live, _read as _read
from forge.state.run_files import read_record

STATE = re.compile(r"\.factory/(?:stories/(?P<key>[A-Z][A-Z0-9-]*)/(?:story|tasks/(?P<task>[A-Z0-9][A-Z0-9-]*))"
                   r"|fixes/(?P<fix>[A-Z][A-Z0-9-]*))\.json")
BOOKKEEPING = (".factory/", "plans/")
DOC_EXCLUDES = [f":(exclude,glob){path}**" for path in (*BOOKKEEPING, ".forge/", "docs/")]
DOC_EXCLUDES += [":(exclude,glob,icase)**/*.md"]
DOC_EXCLUDES += [f":(exclude,glob,icase)**/*.{suffix}" for suffix in
                 ("png", "jpg", "jpeg", "gif", "svg", "webp", "avif", "ico", "bmp",
                  "tif", "tiff", "icns", "woff", "woff2", "ttf", "otf", "eot")]
_append_hooks: dict[str, Any] = {}
_live_lanes: Any = None


def when(value: Any) -> datetime | None:
    return _timestamp(value) if isinstance(value, str) else None


@functools.lru_cache(maxsize=8192)
def _timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def _history(top: Path, item: str, base: str, previous: dict[str, Any],
             ref: str = "HEAD", *, state: dict[str, Any] | None = None,
             path: str = "", section: str = "", include_merged: bool = False,
             bind: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """Git owns earlier reviews; later dismissals replace that round's original result."""
    path = path or state_path(item)
    rounds = {}
    traversal = "--full-history" if include_merged else "--first-parent"
    for sha in git("rev-list", "--reverse", traversal, f"{base}..{ref}" if base else ref, "--", path,
                   cwd=top).split():
        saved = json.loads(git("show", f"{sha}:{path}", cwd=top))
        result = (saved.get(section, {}) if section else saved).get("review") or {}
        if result.get("commit"):  # one per round: two rounds at one commit differ in their findings
            if state is not None and bind is not None:
                bind(top, item, state, result)
            rounds[result["commit"], str(result.get("findings"))] = result
    if previous.get("commit"):
        if state is not None and bind is not None:
            bind(top, item, state, previous)
        rounds[previous["commit"], str(previous.get("findings"))] = previous
    return list(rounds.values())


def main_checkout(path: Path) -> Path:
    """Resolve the main checkout from Git's folder shared by all worktrees."""
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir",
                    cwd=path)).resolve().parent


def _identities(pids: set[int]) -> dict[int, dict[str, Any] | None]:
    """Observe each process once; POSIX can list the whole set with one ps call."""
    if os.name == "nt":
        return {pid: process_control.identity(pid) for pid in pids}
    if not pids:
        return {}
    done = run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-ww", "-o",
                    "pid=,stat=,lstart=,command=", "-p", ",".join(map(str, sorted(pids))))
    if done.returncode == 1 and not (done.stdout + done.stderr).strip():
        return {pid: None for pid in pids}
    if done.returncode:
        return {pid: {"pid": pid} for pid in pids}
    identities: dict[int, dict[str, Any] | None] = {}
    malformed = False
    for line in done.stdout.splitlines():
        fields = line.split(None, 7)
        try:
            pid = int(fields[0])
        except (IndexError, ValueError):
            malformed = True
            continue
        if pid not in pids:
            continue
        if len(fields) > 1 and fields[1].startswith("Z"):
            identities[pid] = None
        elif len(fields) < 8 or not fields[7].strip():
            identities[pid] = {"pid": pid}
        else:
            identities[pid] = {"pid": pid, "started": "UTC " + " ".join(fields[2:7]),
                               "command": fields[7].strip()}
    for pid in pids - identities.keys():
        identities[pid] = {"pid": pid} if malformed else None
    return identities


def _running(process: dict[str, Any] | None,
             identities: dict[int, dict[str, Any] | None] | None = None) -> bool:
    """Whether a recorded process still runs; one recorded by id alone runs while its id does."""
    if not process:
        return False
    if identities is not None:
        current = identities.get(process["pid"])
        if "started" not in process:
            return current is not None
        if current is not None and ("command" not in current or process_control._legacy_identity(process)):
            return True
        return current is not None and current["started"] == process["started"]
    if "started" not in process:
        return process_control.identity(process["pid"]) is not None
    return process_control._alive(process) is not False


def lock_alive(lock: Path) -> bool | None:
    """A completed native round frees its lock even while its host session survives."""
    owner, saved = read_record(lock), read_record(lock.with_suffix(".json"))
    native = saved.get("native") or {}
    completed = not saved.get("pending") and (
            owner.get("native_run") and owner["native_run"] == native.get("native_run")
            or not owner.get("native_run") and not owner.get("saves_chat")
            and native.get("rounds") is not None and not saved.get("native_round")
            and native.get("session", "").endswith(f":{owner.get('pid')}:{owner.get('started')}"))
    return False if completed or not lock.is_file() else process_control._alive(owner)


def work_log(top: Path, item: str) -> Path:
    """The item's work log in `.git/forge/`, where its worker's progress goes."""
    return forge_dir(top) / f"work-{item.replace('/', '-')}.log"


def record_timing(top: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *,
                  worker_round: int | None = None, cause: str | None = None,
                  after_clean: bool | None = None, mechanical: bool | None = None) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    if worker_round is None:
        worker_round = (read_state(item, top) or {}).get("round", 0)
    # Timing is diagnostic. An unwritable Git directory must not fail the command.
    with suppress(OSError):
        event_log.record_timing(forge_dir(top), item, step, start, clock, outcome, model,
                                worker_round=worker_round, cause=cause,
                                after_clean=after_clean, mechanical=mechanical)


def record_event(top: Path, item: str, event: str, **fields: Any) -> str:
    """Write an occurrence once; consumers use its random id, never its text or timestamp."""
    identity = str(uuid.uuid4())
    if "round" not in fields:
        fields["round"] = (read_state(item, top) or {}).get("round", 0)
    line = {"id": identity, "item": item, "event": event, "at": now(), **fields}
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
    folder = forge_dir(top)
    if event["event"] == "run start" and "process" not in event:
        process = process_control.identity(os.getpid()) or {"pid": os.getpid()}
        event["process"] = {key: process[key] for key in ("pid", "started") if key in process}
    if not event_log.append(folder, event):
        return
    for hook in list(_append_hooks.values()):
        hook(top, event)


def record_progress(top: Path, item: str, run_id: str, **fields: Any) -> None:
    event_log.record_progress(forge_dir(top), item, run_id, **fields)


def attempt_ended(top: Path, lane_id: str) -> bool:
    """Keep the stop command's confirmed end when the test parent returns later."""
    return any(row.get("lane_id") == lane_id and row.get("event") == "test attempt end"
               for row in event_log.history_rows(forge_dir(top)))


def read(top: Path) -> list[dict[str, Any]]:
    folder = _common_path(top) / "forge"
    if not folder.is_dir():
        return []

    def interrupted(open_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        identities = _identities({row["process"]["pid"] for row in open_runs})
        return [start for start in open_runs if not _running(start["process"], identities)]

    rows = event_log.read(folder, interrupted, command_fact("retained history", top, dict))
    # Keep the parent's interruption in history, but its child can still own a live test lane.
    interrupted_tests = {row.get("run_id") for row in rows if row.get("event") == "run end"
                         and row.get("kind") == "test" and row.get("end_known") is False}
    if interrupted_tests and _live_lanes is not None:
        live = {lane["run_id"] for lane in _live_lanes(top).values()
                if lane.get("kind") == "test" and lane.get("run_id")}
        if running := interrupted_tests & live:
            return [row for row in rows if not (row.get("event") == "run end"
                    and row.get("end_known") is False and row.get("run_id") in running)]
    return rows
