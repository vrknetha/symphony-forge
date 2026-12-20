"""Shared status facts and timing primitives used below board, release, and runner callers."""
from __future__ import annotations

import functools
import re
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo

Item = dict[str, Any]

from forge.workflows.event_log import STATE as STATE, _timestamp as _timestamp, when as when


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


def _commit(top: Path, ref: str) -> str:
    tips = branch_tips(top)
    if ref.startswith(("refs/heads/", "refs/remotes/")):
        return tips.get(ref, "")
    if ref in tips.values():
        return ref
    return repo.command_fact(("commits", "resolve", ref), top, lambda: repo.run(
        "git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", cwd=top).stdout.strip())


def event_history(top: Path) -> tuple[list[Item], dict[str, list[Item]]]:
    def read():
        from forge.workflows import event_log
        recorded, by_item = event_log.read(top), {}
        for event in recorded:
            by_item.setdefault(event.get("item"), []).append(event)
        return recorded, by_item
    return repo.command_fact("board events", top, read)


def worker_alive(top: Path, item: str, kind: str, round_number: int | None) -> bool:
    """A worker keeps its round while either its item lock or its machine place is live."""
    from forge.workflows import codex_records as codex, event_log, lane_state

    lock = codex._item_file(top, item, ".lock", "Grill" if kind == "read" else "Build")
    live = repo.command_fact("live worker processes", top, lane_state.entries)
    root = repo.command_fact("main checkout", top, lambda: lane_state.main_checkout(top).as_posix())
    return event_log.lock_alive(lock) is not False or any(
        run.get("repo_root") == root and run.get("item") == item
        and run.get("kind") in (("read",) if kind == "read" else ("work", "worker"))
        and run.get("round") == round_number for run in live)


def active_runs(top: Path, item: str, activity: list[Item] | None = None,
                round_number: int | None = None) -> list[Item]:
    from forge.workflows import item_time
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
        if kind in ("work", "worker") and not worker_alive(top, item, kind, event.get("round")):
            continue
        if kind in ("test", "read") and not item_time.live_step(item, event, activity, item_time.live_lanes(top)):
            continue
        runs.append(event)
    return runs


def wait_records(top: Path, item: str, pr_events: Sequence[Item] = ()) -> list[Item]:
    """The item's waits on a person, oldest first, from this machine's log and its pull request's
    record together, each marked `open` while nothing has ended it. Earlier workers answered
    questions without recording an end: a question with a later worker round, or one this
    machine asked whose record it has since cleared, counts as answered."""
    from forge.workflows import codex_records as codex
    local = event_history(top)[1].get(item, [])  # the log is read once per command
    events = {e.get("id"): e for e in [*pr_events, *local] if e.get("item") == item}
    ended = {e.get("wait_id") for e in events.values() if e.get("event") == "owner wait end"}
    rounds = [at for e in events.values() if e.get("event") == "run start" and e.get("kind") in ("work", "worker")
              and (at := when(e.get("at")))]
    asked_here = {e.get("id") for e in local}
    cleared = (any(e.get("event") == "worker question" and e.get("id") in asked_here for e in events.values())
               and codex.record(top, item).get("question", "") is None)

    def answered(e: Item) -> bool:
        at = when(e.get("at"))
        return e.get("event") == "worker question" and (
            bool(at and any(start > at for start in rounds)) or cleared and e.get("id") in asked_here)
    return sorted(({**e, "open": e.get("id") not in ended and not answered(e)} for e in events.values()
                   if e.get("event") in ("owner wait start", "worker question")), key=lambda e: str(e.get("at")))


def person_waits(top: Path, item: str, state: dict[str, Any], stage: str, *,
                 pr_open: bool = False, pr_events: Sequence[Item] = (),
                 blocker: dict[str, Any] | None = None) -> list[Item]:
    """What the item waits on a person for, each {reason, since, detail}: a plan waiting for
    approval, a stop no one has answered (unless close will record its default), a worker
    question, a merge conflict close stopped on, a ready pull request a human merges, or a story
    plan blocked by a problem forge next reports (`blocker`, from its story readiness). The one
    decision behind the board's Needs you; `bool()` of it is whether the item needs a person."""
    if blocker:
        return [{"reason": "blocked plan", "since": blocker["since"], "detail": blocker["problem"]},
                *person_waits(top, item, state, stage, pr_open=pr_open, pr_events=pr_events)]
    if stage == "waiting for approval":
        from forge.workflows import plan_records as story, read_notes
        notes = story.show(top, story.plan_ref(top, item), f"plans/{item}.read.md") or ""
        return [{"reason": "approval", "since": read_notes._record(notes)[0].get("read_at"),
                 "detail": None}]
    recorded, waits = wait_records(top, item, pr_events), []
    opened = [e for e in recorded if e["open"]]

    def since(reason: str) -> str | None:
        return next((e.get("at") for e in reversed(opened) if e.get("reason") == reason), None)
    stop = state.get("stop") or {}
    ended = {e.get("id") for e in recorded if not e["open"]}
    # A choice recorded on another machine ends the stop's wait in the pull request's record. A
    # stop the repo's default will answer still waits until that choice is committed.
    if stop and not stop.get("choice") and stop.get("wait_id") not in ended:
        waits.append({"reason": "review loop",  # a review loop or stuck worker's choice
                      "since": stop.get("at") or since("stuck" if "question" in stop else "review loop"),
                      "detail": stop.get("question")})
    asked = [e for e in opened if e.get("event") == "worker question"]
    branch_q = state.get("worker_question") or {}
    if asked or (branch_q.get("question") and branch_q.get("wait_id") not in ended):
        src = asked[-1] if asked else branch_q
        waits.append({"reason": "worker question", "since": src.get("at"), "detail": src.get("question")})
    if conflict := since("merge conflict"):
        waits.append({"reason": "conflict", "since": conflict, "detail": None})
    # An older open pull request, ready before merge waits were recorded, still waits on its human
    # merge. This checkout's forge.toml, so the board needs no fetch.
    if stage == "ready" and (since("merge") or pr_open
                             and repo.config(top)["merge"] == "human"
                             and not any(e.get("reason") == "merge" for e in recorded)):
        waits.append({"reason": "merge", "since": since("merge"), "detail": None})
    return waits
