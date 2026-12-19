"""Account for elapsed seconds using positioned observations."""
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from forge import repo
from forge.adapters import process_control
from forge.workflows.status_facts import when

Row = dict[str, Any]
Span = tuple[datetime, datetime, str]
CAUSES = (
    "own_tests", "waiting_in_line", "waiting_for_ci", "reviewing", "cold_read", "building",
    "waiting_for_answer", "waiting_for_approval", "waiting_for_merge", "waiting_for_default_branch",
    "waiting_for_dependency", "between_steps", "unmeasured",
)
RUNS = {"work": "building", "worker": "building", "forge": "building", "read": "cold_read",
        "review": "reviewing", "test": "own_tests", "ci": "waiting_for_ci"}


def resolve(start: datetime | None, end: datetime | None, spans: list[Span]) -> Row:
    if start is None or end is None or end < start:
        return {"item_time": {"total_seconds": None, "seconds": None},
                "accounted": [], "accounting_start": start.isoformat() if start else None}
    start, end = (_second(point) for point in (start, end))
    changes: dict[datetime, Counter[str]] = {start: Counter(), end: Counter()}
    for a, b, cause in spans:
        a, b = max(start, _second(a)), min(end, _second(b))
        if a < b:
            changes.setdefault(a, Counter())[cause] += 1
            changes.setdefault(b, Counter())[cause] -= 1
    active: Counter[str] = Counter()
    seconds = dict.fromkeys(CAUSES, 0)
    positioned = []
    points = sorted(changes)
    for a, b in zip(points, points[1:]):
        active.update(changes[a])
        cause = next((cause for cause in CAUSES if active[cause]), "unmeasured")
        seconds[cause] += int((b - a).total_seconds())
        if cause == "unmeasured":
            continue
        if positioned and positioned[-1][1] == a.isoformat() and positioned[-1][2] == cause:
            positioned[-1][1] = b.isoformat()
        else:
            positioned.append([a.isoformat(), b.isoformat(), cause])
    return {"item_time": {"total_seconds": sum(seconds.values()), "seconds": seconds},
            "accounted": positioned, "accounting_start": start.isoformat()}


def _second(point: datetime) -> datetime:
    return point.astimezone(timezone.utc).replace(microsecond=0)


def intervals(data: Row) -> list[Span]:
    if "accounted" not in data:
        return [(a, b, "building" if cause == "fixing_findings" else cause)
                for row in data.get("intervals", [])
                if (cause := row.get("category")) in (*CAUSES, "fixing_findings")
                and (a := when(row.get("start"))) and (b := when(row.get("end")))]
    return [(a, b, row[2]) for row in data.get("accounted", [])
            if isinstance(row, list) and len(row) == 3 and row[2] in CAUSES
            and (a := when(row[0])) and (b := when(row[1]))]


def live_lanes(top: Path) -> dict[str, Row]:
    from forge.workflows import machine

    def read():
        try:
            root = machine.main_checkout(top).as_posix()
            entries = repo.command_fact("live worker processes", top, lambda: machine.entries(read_only=True))
            return {entry["id"]: entry for entry in entries
                    if entry.get("repo_root") == root}
        except (OSError, ValueError):
            return {}

    return repo.command_fact("item time lanes", top, read)


def _same_process(recorded: Row | None, process: Row | None) -> bool:
    return bool(recorded and process and recorded.get("pid") and recorded["pid"] == process.get("pid")
                and recorded.get("started") == process.get("started"))


def _test_lane_alive(lane_id: str, run_id: str, item: str, events: list[Row], lanes: dict[str, Row]) -> bool:
    lane = lanes.get(lane_id, {})
    return bool(lane.get("started_at") and lane.get("item") == item and lane.get("kind") == "test"
                and not any(e.get("lane_id") == lane_id and (e.get("event") == "lane left"
                            or e.get("event") == "test attempt end" and e.get("run_id") == run_id)
                            for e in events))


def live_step(item: str, run: Row, events: list[Row], lanes: dict[str, Row]) -> bool:
    kind, run_id, process = run.get("kind"), run.get("id"), run.get("process")
    if kind == "test":
        attempts = [e.get("lane_id") for e in events if e.get("event") == "lane started"
                    and e.get("run_id") == run_id and e.get("lane_id")]
        if not attempts:
            # Before attempt IDs were recorded, the run named Forge's PID and the lane named its child.
            attempts = [lane_id for lane_id, lane in lanes.items()
                        if lane_id == run.get("lane_id") or (
                            _same_process(process, lane.get("forge")) and (not lane.get("output_path")
                            or Path(lane["output_path"]).name == f"test-{run_id}.log"))]
        return any(_test_lane_alive(lane_id, run_id, item, events, lanes) for lane_id in attempts)
    if run.get("requested"):
        # A session can outlive its read. Require the matching handout's live machine place.
        return any(lane.get("item") == item and lane.get("kind") == kind and lane.get("started_at")
                   and lane.get("round") == run.get("round") and _same_process(process, lane.get("agent"))
                   for lane in lanes.values())
    return bool(process and process_control._alive(process) is True)


def dependency_phase(item: str, readiness: dict[str, Row]) -> str | None:
    story, _, part = item.partition("/")
    ready = readiness.get(story, {})
    if ready.get("parts", {}).get(part) == "Waiting":
        return "pre_start"
    if ready.get("stacked", {}).get(part, "").startswith("Waiting for "):
        return "stacked_merge"
    return None


def merge_steps(local: Row, published: Row) -> list[Row]:
    steps = [*local.get("steps", []), *published.get("steps", [])]
    starts = [step for step in steps if step.get("step") == "start" and when(step.get("at"))]
    distinct = {json.dumps(step, sort_keys=True): step for step in steps if step.get("step") != "start"}
    return ([min(starts, key=lambda step: when(step["at"]))] if starts else []) + list(distinct.values())


def validate_record(data: Row) -> None:
    folded = (data.get("summary") or {}).get("accounting_folded")
    if folded is not None and (not isinstance(folded, dict) or any(
            type(seconds) is not int or seconds < 0 for seconds in folded.values())):
        raise ValueError("Invalid folded item time")
    if any(e.get("event") == "run start" and e.get("process") is not None
           and not isinstance(e["process"], dict) for e in data.get("events", [])):
        raise ValueError("Invalid run process")


def finished_event(events: list[Row]) -> str | None:
    return next((event["at"] for event in reversed(events)
                 if event.get("event") == "item finished" and when(event.get("at"))), None)


def account(top: Path, key: str, state: Row, events: list[Row], timings: list[Row], *,
            now: datetime | None, ended_at: Any, summary: Row | None = None,
            dependency_phase: str | None = None) -> Row:
    since = when(state.get("accounting_since"))
    finished = state.get("status") in ("merged", "done")
    end = now if not finished else when(ended_at or state.get("finished") or finished_event(events))
    steps = state.get("steps", [])
    starts = [at for e in events if e.get("event") == "item started" and (at := when(e.get("at")))]
    starts.extend(at for step in steps if (step.get("step") == "start" or
                  step.get("step") == "dependency wait" and when(step.get("ended_at")))
                  and (at := when(step.get("at"))))
    starts.extend(at for at in (since, when((summary or {}).get("accounting_start"))) if at)
    spans = intervals(summary or {})
    cut = when((summary or {}).get("until"))
    if cut and not (summary or {}).get("accounting_start") and isinstance((summary or {}).get("total_seconds"), (int, float)):
        starts.append(cut - timedelta(seconds=summary["total_seconds"]))
    if not starts:
        starts = [a for a, _, _ in spans] + [at for row in timings if (at := when(row.get("start")))]
        starts.extend(at for e in events if e.get("event") in ("run start", "work phase", "lane joined", "lane started")
                      and (at := when(e.get("at"))))
    uncertain = []
    boundaries = set()

    def add(a, b, cause, *, interrupted=False):
        if a and cut:
            a = max(a, cut)
        if a and b and a <= b:
            spans.append((a, b, cause))
            boundaries.update((a, b))
        if interrupted and a and end and (b or a) < end:
            uncertain.append((b or a, end))

    by_type: dict[str, list[Row]] = {}
    for event in events:
        by_type.setdefault(event.get("event", ""), []).append(event)
    run_ends = {e.get("run_id"): e for e in by_type.get("run end", []) if e.get("run_id")}
    progress = {e.get("run_id"): when(e.get("at")) for e in by_type.get("progress", [])}
    lanes = live_lanes(top) if key and not finished and any(
        name in by_type for name in ("run start", "lane joined", "lane started")) else {}
    runs = by_type.get("run start", [])
    tests = by_type.get("lane started", [])
    checks = _check_attempts(by_type.get("CI check observation", []))
    first_check = min((at for e in checks if (at := when(e.get("started_at") or e.get("at")))), default=None)
    for run in runs:
        kind, identity = run.get("kind"), run.get("id")
        if kind not in RUNS or (
                kind == "test" and any(e.get("run_id") == identity for e in tests)):
            continue
        stop = run_ends.get(identity)
        live = bool(key) and not stop and not finished and live_step(key, run, events, lanes)
        known = stop and stop.get("end_known", True)
        boundary = when(stop.get("at")) if known else end if live else progress.get(identity)
        if kind != "ci" or not first_check or boundary and boundary <= first_check:
            add(when(run.get("at")), boundary, RUNS[kind], interrupted=not (known or live))
    exits = {}
    for event in events:
        if event.get("event") in ("lane admitted", "lane left") and event.get("lane_id"):
            exits.setdefault(event["lane_id"], event)
    for event in by_type.get("lane joined", []):
        lane_id = event.get("lane_id")
        stop = exits.get(lane_id)
        known = stop and stop.get("end_known", True)
        live = not stop and lane_id in lanes
        add(when(event.get("at")), when(stop.get("at")) if known else end if live else None,
            "waiting_in_line", interrupted=not (known or live))
    stopped = {(e.get("lane_id"), e.get("run_id")): e for e in by_type.get("test attempt end", [])}
    left = {e.get("lane_id"): e for e in by_type.get("lane left", []) if e.get("end_known", True)}
    for event in tests:
        lane_id, run_id = event.get("lane_id"), event.get("run_id")
        stop = stopped.get((lane_id, run_id)) or left.get(lane_id)
        live = not stop and _test_lane_alive(lane_id, run_id, key, events, lanes)
        add(when(event.get("at")), when(stop.get("at")) if stop else end if live else progress.get(run_id),
            "own_tests", interrupted=not (stop or live))
    timing_kinds = {"worker round": "worker", "test run": "test", "review": "review", "CI wait": "ci"}
    for row in timings:
        kind = timing_kinds.get(row.get("step"))
        if not kind or row.get("outcome") in ("skipped", "interrupted"):
            continue
        a, seconds = when(row.get("start")), row.get("seconds")
        if not a or type(seconds) not in (int, float) or not 0 <= seconds <= 315360000:
            continue
        b = a + timedelta(seconds=seconds)
        if kind == "ci" and first_check and b > first_check:
            continue
        if any(e.get("round") == row.get("round") and (e.get("kind") == kind or
                   kind == "worker" and e.get("kind") == "work") and
               (at := when(e.get("at"))) and a <= at <= b for e in runs):
            continue
        add(a, b, RUNS[kind])
    for e in checks:
        end_at = when(e.get("completed_at"))
        add(when(e.get("started_at")), end_at or when(e.get("at")), "waiting_for_ci", interrupted=end_at is None)
    waits = {e.get("wait_id"): e for e in by_type.get("owner wait end", []) if e.get("wait_id")}
    worker_starts = sorted(at for e in runs if e.get("kind") in ("work", "worker") and (at := when(e.get("at"))))
    for event in [*by_type.get("owner wait start", []), *by_type.get("worker question", [])]:
        cause = {"merge": "waiting_for_merge", "approval": "waiting_for_approval"}.get(
            event.get("reason"), "waiting_for_answer")
        a = when(event.get("at"))
        stop = waits.get(event.get("id"))
        b = when(stop.get("at")) if stop else None
        if b is None and a and event.get("event") == "worker question":
            b = next((start for start in worker_starts if start > a), None)
        active = not finished and (since and a and a >= since or event.get("id") and
                                   (state.get("stop") or {}).get("wait_id") == event["id"])
        if b or event.get("reason") == "merge" or active:
            add(a, b or end, cause)
    holds = [e for e in events if e.get("event") in ("hold", "owner decision", "resume")]
    for e, following in zip(holds, [*holds[1:], {}]):
        if e.get("event") == "hold":
            add(when(e.get("at")), when(following.get("at")) if following else end, "waiting_for_answer")
    approval = state.get("approval") or {}
    add(when(approval.get("read_at")), when(approval.get("at")), "waiting_for_approval")
    releases = {s.get("repair"): s for s in steps if s.get("step") == "default branch release"}
    for step in steps:
        if step.get("step") == "default branch hold":
            release = releases.get(step.get("repair"))
            add(when(step.get("at")), when(release.get("at")) if release else end if not finished else None,
                "waiting_for_default_branch")
        if step.get("step") == "dependency wait":
            add(when(step.get("at")), when(step.get("ended_at")), "waiting_for_dependency")
    deps = {e.get("wait_id"): e for e in by_type.get("dependency wait end", []) if e.get("wait_id")}
    for e in by_type.get("dependency wait start", []):
        stop = deps.get(e.get("wait_id"))
        a = when(e.get("at"))
        active = not finished and dependency_phase and e.get("phase") == dependency_phase
        b = when(stop.get("at")) if stop else end if active else None
        if a and b and a <= b:
            starts.append(a)
            add(a, b, "waiting_for_dependency")
    if since:
        points = sorted(at for at in boundaries if at >= since)
        for a, b in zip(points, points[1:]):
            if not any(x < b and y > a for x, y in uncertain):
                spans.append((a, b, "between_steps"))
    data = resolve(min(starts, default=None), end, spans)
    folded = (summary or {}).get("accounting_folded") or {}
    if totals := data["item_time"]["seconds"]:
        for cause in CAUSES[:-1]:
            seconds = folded.get(cause, 0)
            if type(seconds) is int and 0 <= seconds <= totals["unmeasured"]:
                totals[cause] += seconds
                totals["unmeasured"] -= seconds
    return data


def story_account(parts: list[Row], reads: list[Row], *, end: datetime | None,
                  approval_pending: bool = False) -> Row:
    spans = [span for part in parts for span in intervals(part)]
    starts = [start for part in parts if (start := when(part.get("accounting_start")))]
    for read in reads:
        a, b = when(read.get("run_started_at")), when(read.get("run_ended_at"))
        if a and b:
            starts.append(a)
            spans.append((a, b, "cold_read"))
    if approval_pending and reads and end and (read_at := when(reads[0].get("read_at"))):
        spans.append((read_at, end, "waiting_for_approval"))
    return resolve(min(starts, default=None), end, spans)["item_time"]


def _check_attempts(checks: list[Row]) -> list[Row]:
    """Keep the last observation and both known boundaries, even from different polls."""
    attempts: dict[tuple, Row] = {}
    for event in checks:
        identity = (event.get("commit"), event.get("check_id"), event.get("attempt"))
        if event.get("required") is not True or not identity[0] or not any(identity[1:]):
            continue
        previous = attempts.get(identity, {})
        latest = event.copy()
        for field in ("started_at", "completed_at", "at"):
            if not when(latest.get(field)):
                latest[field] = previous.get(field)
        attempts[identity] = latest
    return list(attempts.values())


def history_events(events: list[Row]) -> list[Row]:
    # Once a run ends, its end carries the token counts and its process is no longer live.
    ends = {e["run_id"]: e for e in events if e.get("event") == "run end" and e.get("run_id")}
    exits = {e["lane_id"] for e in events if e.get("event") in ("lane admitted", "lane left") and e.get("lane_id")}
    progress = {e.get("run_id"): e for e in events if e.get("event") == "progress"}
    rows = []
    for event in events:
        name = event.get("event")
        if name in ("owner touch", "CI check observation", "usage attempt"):
            continue
        if name == "progress":
            run = event.get("run_id")
            stop = ends.get(run)
            # A test attempt can lose its own end even when its enclosing run ends.
            if progress[run] is not event or (stop and stop.get("end_known", True) and stop.get("kind") != "test"):
                continue
        if (name == "run start" and event.get("id") in ends
                or name == "lane joined" and event.get("lane_id") in exits):
            event = {key: value for key, value in event.items() if key != "process"}
        rows.append(event)
    rows.extend(_check_attempts([e for e in events if e.get("event") == "CI check observation"]))
    return sorted(rows, key=lambda e: e.get("at") or "")


def prefix_to_fold(rows: list, excess: int) -> int:
    for count, row in enumerate(rows, 1):
        excess -= len(json.dumps(row, separators=(",", ":"))) + 1
        if excess <= 0:
            return count
    return len(rows)


def fold(summary: Row, excess: int) -> None:
    spans = summary["accounted"]
    count = prefix_to_fold(spans, excess)
    totals = summary.setdefault("accounting_folded", {})
    for a, b, cause in intervals({"accounted": spans[:count]}):
        totals[cause] = totals.get(cause, 0) + int((b - a).total_seconds())
    del spans[:count]


def checkpoint(data: Row, summary: Row | None, past: Row, until: datetime) -> Row:
    # Ends outside the prefix can still establish the cause inside it.
    events = data["events"]
    result = account(Path("."), "", {**data["state"], "status": "merged"}, events, past["timings"],
                     now=None, ended_at=until.isoformat(), summary=summary)
    return {"accounted": result["accounted"], "accounting_start": result["accounting_start"],
        "accounting_folded": (summary or {}).get("accounting_folded", {})}
