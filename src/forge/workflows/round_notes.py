"""Coordinator notes share the build lock and its guard across linked checkouts."""
from __future__ import annotations

import contextlib
import os
import uuid
from pathlib import Path
from typing import Any, BinaryIO, Iterator

from forge.workflows import repo_runtime as repo
from forge.adapters.codex import REFUSALS as CODEX_REFUSALS
from forge.adapters.codex import _stop_leftover
from forge.adapters.process_control import _alive, identity as process_identity
from forge.git.item_records import _item_file
from forge.state.locks import _one_at_a_time, _try_lock
from forge.state.run_files import read_record as _json, write_record as _record
from forge.workflows import event_log

ENDED = ("That build round for {item} no longer accepts notes.",
         "run forge next for the current step.")
OLDER = ("The current build of {item} cannot receive notes.",
         "wait for the build to end, then run forge next.")
LAND = ("The land run for {item} has no active build round to receive the note.",
        "wait for the land run to end, then run forge next.")
EMPTY_NOTE = ("The --note text is empty.", 'forge work {item} --note "<text>"')


def owned(lock: Path, owner: dict[str, Any]) -> bool:
    current = _json(lock)
    return bool(current) and all(current.get(key) == owner.get(key)
                                 for key in ("pid", "started", "native_run", "note_round"))


def borrowed(lock: Path) -> bool:
    owner = _json(lock)
    return bool(owner.get("note_round") and not owner.get("native_run")
                and owner.get("pid") == os.getpid())


def live(lock: Path) -> dict[str, Any] | None:
    owner = _json(lock)
    alive = _alive(owner) if owner.get("note_round") else event_log.lock_alive(lock)
    return owner if alive is not False else None


def queue(top: Path, item: str, note: str) -> bool:
    from forge.workflows import status_facts
    from forge.adapters import live_note

    lock = _item_file(top, item, ".lock", "Build")
    first = live(lock)
    with _one_at_a_time(lock):
        current = live(lock)
        if first is None:
            first = current
        if first is None:
            return False
        identity = first.get("note_round")
        if current is None or (identity != current.get("note_round")
                               or not identity and current != first):
            repo.refuse(ENDED, item=item)
        if not identity:
            repo.refuse(OLDER, item=item)
        if "closed" in (first.get("note_phase"), current.get("note_phase")):
            repo.refuse(ENDED, item=item)
        if current["note_phase"] == "running" and not current.get("native_run"):
            runs = [run for run in status_facts.active_runs(top, item)
                    if run.get("kind") == "work" and run.get("family") == "codex"
                    and run.get("process", {}).get("pid") == current["pid"]]
            if len(runs) == 1:
                reply = live_note.send(top, runs[0]["id"], note)
                if reply.get("steered"):
                    print(f"Codex received the note for {item}.", flush=True)
                    return True
                if "steered" not in reply:
                    repo.refuse(("Forge could not confirm delivery of the note for {item}. "
                                 "Forge did not queue it.",
                                 "Check the work log before you send it again."), item=item)
        _record(lock, notes=[*current["notes"], note])
    print(f"Note queued for {item}.", flush=True)
    return True


def drain(lock: Path, *, finish: bool = False, last: bool = False) -> list[str]:
    """Caller holds the item guard. Close only when there is no message left to send."""
    state = _json(lock)
    if not state.get("note_round") or state["note_phase"] == "closed":
        return []
    notes = state["notes"]
    _record(lock, notes=[], note_phase="closed" if last or (finish and not notes) else "running")
    return notes


def take(top: Path, item: str, *, finish: bool = False, last: bool = False) -> list[str]:
    lock = _item_file(top, item, ".lock", "Build")
    with _one_at_a_time(lock):
        return drain(lock, finish=finish, last=last) if borrowed(lock) else []


def seal(top: Path, item: str) -> None:
    lock = _item_file(top, item, ".lock", "Build")
    with _one_at_a_time(lock):
        if borrowed(lock):
            _record(lock, note_phase="closed", notes=[])


def text(notes: list[str]) -> str:
    return "\n\n## From the coordinator\n\n" + "\n\n".join(notes) + "\n" if notes else ""


def append(brief: str, notes: list[str]) -> str:
    if notes and "\n## From the coordinator\n\n" in brief:
        start, rest = brief.split("\n## From the coordinator\n\n", 1)
        message, heading, tail = rest.partition("\n## ")
        return start + text([message.rstrip(), *notes]) + heading + tail
    return brief + text(notes)


@contextlib.contextmanager
def hold(top: Path, item: str, kind: str, *, notes: bool = False) -> Iterator[None]:
    lock = _item_file(top, item, ".lock", kind)
    if borrowed(lock):
        yield
        return
    owner = {**(process_identity(os.getpid()) or {"pid": os.getpid()}), "saves_chat": True}
    command = "read" if kind == "Grill" else "work"
    if held := acquire(lock, owner, notes=notes):
        other, alive = held
        repo.refuse(CODEX_REFUSALS["busy" if alive else "unknown"], pid=other.get("pid"),
                    lock=lock, item=item, command=command)
    record = lock.with_suffix(".json")
    try:
        _, unknown = _stop_leftover(record)
        if unknown:
            repo.refuse(CODEX_REFUSALS["leftover"], pid=unknown, item=item, command=command)
        yield
    finally:
        with _one_at_a_time(lock):
            if owned(lock, owner):
                _stop_leftover(record)
                lock.unlink(missing_ok=True)


def acquire(lock: Path, owner: dict[str, Any], *, notes: bool = False) -> tuple[dict[str, Any], bool | None] | None:
    with _one_at_a_time(lock):
        current = _json(lock)
        alive = event_log.lock_alive(lock)
        if alive is not False:
            if not (notes and owner.get("native_run") and borrowed(lock)):
                if alive and current.get("native_run") and (notes or owner.get("saves_chat")):
                    pending = _json(lock.with_suffix(".json")).get("pending") or {}
                    entry = pending.get("entry", {})
                    if ("role" in pending
                            and entry.get("process", {}).get("native_run") == current["native_run"]):
                        brief = lock.with_suffix(".fresh.md")
                        subagent = pending.get("subagent") or "<its id>"
                        repo.refuse(
                            (CODEX_REFUSALS["busy"][0] + "\nSaved brief: {brief}",
                             "forge handback {item} --round {round} --subagent {subagent}, "
                             "with its last message on stdin."),
                            command="work", item=entry["item"], pid=current["pid"],
                            brief=brief.as_posix(), round=entry["round"], subagent=subagent)
                return current, alive
            owner["saves_chat"] = False
            if current.get("note_phase") != "closed":
                owner["note_round"] = current["note_round"]
        else:
            lock.unlink(missing_ok=True)
        if "command" not in owner:
            return owner, None
        if notes and "note_round" not in owner:
            owner.update(note_round=uuid.uuid4().hex, note_phase="starting", notes=[])
        _record(lock, **owner)
        return None


def land_lock(top: Path, item: str) -> BinaryIO | None:
    handle = (repo.forge_dir(top) / f"land-{item.replace('/', '-')}.lock").open("ab")
    if _try_lock(handle):
        return handle
    handle.close()
    return None


def route(item: str, note: str, holding: contextlib.ExitStack) -> bool:
    from forge.workflows import pins

    match = repo.ITEM.fullmatch(item)
    if not match or not (match["task"] or match["fix"]):
        repo.refuse(repo.REFUSALS["bad_item"], item=item)
    if not note.strip():
        repo.refuse(EMPTY_NOTE, item=item)
    top = repo.root()
    if queue(top, item, note):
        return True
    handle = land_lock(top, item)
    if handle is None:
        if queue(top, item, note):
            return True
        # Land may have ended while we checked for its build round.
        handle = land_lock(top, item)
        if handle is None:
            repo.refuse(LAND, item=item)
    pins._active_lock = handle
    holding.callback(pins._release_lock)
    return queue(top, item, note)
