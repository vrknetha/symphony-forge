"""Measure waits at task admission and at the separate stacked close gate."""
import json
import os
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from forge.workflows import repo_runtime as repo
from forge.workflows import plan_scope, refusals, task_records as task, time_records
from forge.workflows.status_facts import when

Row = dict[str, Any]


def allows_stack(top: Path, item: str, dep: str) -> bool:
    return item.partition("/")[0] == dep.partition("/")[0] and repo.config(top)["stack"] != "off"


def _on_branch(top: Path, commit: str, head: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit)) and repo.run(
        "git", "merge-base", "--is-ancestor", commit, head, cwd=top).returncode == 0


def can_start(item: str, waiting: list[str], scope: list[str], started: dict[str, list[str]],
              main: str, top: Path, *, for_timing: bool = False) -> tuple[str | None, repo.Refused | None]:
    """The shared waiting-part admission rule, returning its base or refusal."""
    from forge import file_queue

    key = item.split("/", 1)[0]
    waiting = [dep for dep in waiting if not task._merged(main, dep, top)]
    try:
        if len(waiting) > 1 and any(part.split("/", 1)[0] != key for part in waiting):
            raise repo.Refused(f"{item} has open blockers: {', '.join(waiting)}. "
                               "Parts of another story must merge first.", "forge next")
        stacked = (stack_base(item, waiting, main, top)
                   if waiting and (for_timing or not os.environ.get("FORGE_RUNNER")) else None)
        if waiting and not stacked:
            repo.refuse(refusals.TASK["waiting"], item=item, deps=", ".join(waiting))
        items = repo.command_fact(("file_queue items", main), top, lambda: file_queue.collect_items(top, main))
        wait = file_queue.check_item(
            top, item,
            target_scope=scope,
            target_after=waiting,
            main=main,
            items=items,
            stacked_parent=waiting[0] if stacked else None,
        )
        if wait is not None:
            if waiting and "/" in wait.blocker and wait.blocker.split("/", 1)[0] != key:
                blockers = list(dict.fromkeys([*waiting, wait.blocker]))
                raise repo.Refused(
                    f"{item} has open blockers: {', '.join(blockers)}. "
                    "Parts of another story must merge first.",
                    "forge next",
                )
            detail = f"{wait.message}\nScope overlap: {wait.path}." if not wait.unknown else wait.message
            raise repo.Refused(detail, f"forge close {wait.blocker}", entry=file_queue.WAIT_REFUSAL)
        return stacked, None
    except repo.Refused as error:
        if error.entry is file_queue.WAIT_REFUSAL:
            return None, error
        shared = []
        items = repo.command_fact(("file_queue items", main), top, lambda: file_queue.collect_items(top, main))
        by_name = {entry.item: entry for entry in items}
        for other in dict.fromkeys([*waiting, *started]):
            if other == item:
                continue
            entry = by_name.get(other)
            if entry is not None:
                theirs = list(entry.effective_scope)
                b_actual = entry.has_changes
            else:
                theirs = list(started.get(other) or ())
                b_actual = False
            for a in scope:
                for b in theirs:
                    if hit := file_queue.shared_path(a, b, a_actual=False, b_actual=b_actual):
                        shared.append(hit)
        if shared:
            problem, _, next_step = str(error).partition("\nNext: ")
            error = repo.Refused(f"{problem}\nScope overlap: {', '.join(dict.fromkeys(shared))}.",
                                 next_step, error.code, error.entry)
        return None, error


def stack_base(item: str, blockers: list[str], main: str, top: Path | None = None) -> str | None:
    """The single reviewed remote base for a new part; refuse before any start mutation."""
    top = top or repo.root()
    if not blockers or not all(allows_stack(top, item, base) for base in blockers):
        return None
    if len(blockers) != 1:
        repo.refuse(refusals.TASK["two_bases"], item=item, deps=", ".join(blockers))
    base = blockers[0]
    ref = "origin/task/" + base.replace("/", "-")
    state = json.loads(task.show(ref, repo.state_path(base), top) or "{}")
    if not state or state.get("branch") != ref.removeprefix("origin/"):
        local = ref.removeprefix("origin/")
        local_state = json.loads(task.show(local, repo.state_path(base), top) or "{}")
        if local_state.get("branch") == local:
            repo.refuse(refusals.TASK["base_local"], item=item, base=base)
        repo.refuse(refusals.TASK["base_not_started"], item=item, base=base)
    if below := state.get("stacked_on"):
        merged = task._merge_commit(main, below, top)
        if not merged:
            repo.refuse(refusals.TASK["base_stacked"], item=item, base=base, below=below)
        if repo.run("git", "merge-base", "--is-ancestor", merged, ref, cwd=top).returncode:
            repo.refuse(refusals.TASK["base_behind"], item=item, base=base, below=below,
                        default=main.removeprefix("origin/"))
    if repo._pin(task.show(ref, "forge.toml", top) or "") != repo._pin(task.show(main, "forge.toml", top) or ""):
        repo.refuse(refusals.TASK["base_older"], item=item, base=base)
    from forge.workflows import review_records as review
    result = state.get("review") or {}
    if (result.get("status") != "clean" or not _on_branch(top, str(result.get("commit", "")), ref)
            or review.blocking(result)
            or result.get("changed") != review.fingerprint(ref, base, top, state, main)):
        repo.refuse(refusals.TASK["base_not_built"], item=item, base=base)
    return ref


def waiting_to_stack(top: Path, item: str, main: str) -> bool:
    """True when an unstarted task in this story can stack on item once its review is pushed."""
    if "/" not in item or repo.config(top)["stack"] == "off":
        return False
    from forge.workflows import plan_scope
    from forge.workflows import plan_records as story
    key = item.split("/", 1)[0]
    rows = task.rows(task.sections(story._plan(top, key)))
    if not rows:
        return False
    busy = task._started(main, top)
    for name, row in rows.items():
        child = f"{key}/{name}"
        if child == item or child in busy or task._merged(main, child, top):
            continue
        after = [dep for dep in plan_scope.after_parts(top, key, row, rows) if not task._merged(main, dep, top)]
        if plan_scope.waits_for(child, after, task.cell_list(row.get("Scope", "")), busy) == [item]:
            return True
    return False


def admissions(top, key, rows, states, main, history):
    busy = task._started(main, top, history)
    waits = {row["id"]: plan_scope.waits_for(f"{key}/{row['id']}", [dep for dep in row["after"]
             if not task._merged(main, dep, top)], row["scope"], busy)
             for row in rows if not states[row["id"]]}
    admission = {row["id"]: repo.command_fact(
        ("can start", f"{key}/{row['id']}", tuple(row["after"]), tuple(row["scope"]), main), top,
        lambda: can_start(f"{key}/{row['id']}", row["after"], row["scope"], busy, main, top))
        for row in rows if row["id"] in waits}
    return waits, admission


def _start(item, dep, phase, at):
    return dict(item=item, dependency=dep, phase=phase, wait_id=str(uuid4()),
                event="dependency wait start", at=at)


def _end(start, at):
    return {**{k: start[k] for k in ("item", "dependency", "phase", "wait_id")},
            "event": "dependency wait end", "at": at}


def _save(top, events):
    for event in events:
        repo.record_event(top, **event)


def _merge_date(top, main, dep):
    from forge.workflows import plan_records as story

    if "/" not in dep:
        parts = task.rows(task.sections(task.show(main, f"plans/{dep}.md", top) or ""))
        dates = [_merge_date(top, main, f"{dep}/{name}") for name in parts]
        return max(dates, key=when) if dates and all(dates) else None
    return story.merged_at(top, main, repo.state_path(dep))


def steps(events, phase):
    ends = {e["wait_id"]: e.get("at") for e in events if e.get("event") == "dependency wait end"
            and e.get("wait_id") and e.get("phase") == phase}
    for e in events:
        if e.get("event") != "dependency wait start" or e.get("phase") != phase:
            continue
        stop = ends.get(e.get("wait_id"))
        if e.get("dependency") and when(stop) and when(e.get("at")) and when(stop) >= when(e["at"]):
            yield dict(step="dependency wait", at=e["at"], ended_at=stop, phase=phase,
                       dependency=e["dependency"], wait_id=e["wait_id"])


def before_start(top: Path, item: str, after: list[str], blockers: list[str], decision: tuple,
                 approval: Row, main: str, by_item: dict[str, list[Row]], *, record: bool) -> list[Row]:
    """Return observations for a snapshot. Only commands that make decisions write them."""
    approved, now = when(approval.get("at")), when(repo.now())
    if not approved or not now or approved > now:
        return []
    stacked, refusal = decision
    # The runner cannot launch stacks. Its list already includes scope
    # overlaps, so check the sole blocker for interactive eligibility.
    if refusal and len(blockers) == 1 and os.environ.get("FORGE_RUNNER"):
        stacked, refusal = can_start(item, blockers, [], {}, main, top, for_timing=True)
    events = by_item.get(item, [])
    starts = {e["dependency"]: e for e in events if e.get("event") == "dependency wait start"
              and e.get("phase") == "pre_start" and e.get("wait_id") and e.get("dependency")
              and (at := when(e.get("at"))) and approved <= at <= now}
    ended = {e.get("wait_id") for e in events if e.get("event") == "dependency wait end"}
    changes = []
    for dep in dict.fromkeys([*starts, *blockers]):
        start = starts.get(dep)
        if start and start["wait_id"] in ended:
            if not refusal or dep not in blockers:
                continue
            start = None
        if refusal and dep in blockers:
            if not start:
                # A scope overlap can arise later. An explicit prerequisite
                # blocks from approval unless a review could have released it.
                at = repo.now()
                reviewed = any(e.get("event") == "review result" and e.get("outcome") == "clean"
                               for e in by_item.get(dep, []))
                if dep in after and dep not in starts and not (reviewed and allows_stack(top, item, dep)):
                    at = approval["at"]
                if record or at == approval["at"]:
                    changes.append(_start(item, dep, "pre_start", at))
            continue
        if stacked and dep in blockers:
            # Admission verified this single remote base. Another clone may
            # have published its review without a local release event.
            from forge.workflows import plan_records as story

            state = story.json_of(task.show(stacked, repo.state_path(dep), top))
            reviews = [s.get("at") for s in state.get("steps", []) if s.get("step") == "review"]
            at = reviews[-1] if reviews else None
            if not start and dep in after and len(reviews) == 1 and when(at) and approved < when(at) <= now:
                start = _start(item, dep, "pre_start", approval["at"])
                changes.append(start)
        elif start and dep not in blockers:
            at = _merge_date(top, main, dep)
        else:
            continue
        if start and when(at) and when(start["at"]) <= when(at) <= now:
            changes.append(_end(start, at))
    if record:
        _save(top, changes)
    return changes


def observe(top, key, text, state, rows, main, waits, admission, by_item, *, record):
    approval = state.get("approval") or {}
    approved = when(approval.get("at"))
    if not approved or not approval.get("hash") or approval["hash"] != task.approval_hash(text):
        return {}
    snapshots = {}
    for row in rows:
        name = row["id"]
        item = f"{key}/{name}"
        if name not in waits:
            continue
        changes = before_start(top, item, row["after"], waits[name], admission[name],
                               approval, main, by_item, record=record)
        events = [*by_item.get(item, []), *changes]
        ended = {e.get("wait_id") for e in events if e.get("event") == "dependency wait end"}
        events = [e for e in events if e.get("event") != "dependency wait start"
                  or e.get("wait_id") in ended or (e.get("dependency") in waits[name]
                  and when(e.get("at")) and when(e["at"]) >= approved)]
        if any(e.get("event") == "dependency wait start" and when(e.get("at"))
               and when(e["at"]) < when(repo.now()) for e in events):
            snapshots[item] = events
    return snapshots


def dependents(top, item, rows, approval, main, busy, events):
    """A direct start can be the first admission decision after approval."""
    for row in rows:
        child = f"{item.split('/')[0]}/{row['id']}"
        if item not in row["after"] or child in busy or task._merged(main, child, top):
            continue
        pending = [dep for dep in row["after"] if not task._merged(main, dep, top)]
        decision = can_start(child, pending, row["scope"], busy, main, top)
        before_start(top, child, row["after"], plan_scope.waits_for(child, pending, row["scope"], busy),
                     decision, approval, main, events, record=True)


def stacked_events(item, dep, pr, local):
    events = [*time_records.from_body((pr or {}).get("body") or "").get("events", []), *local]
    events = [e for e in events if e.get("item") == item and e.get("phase") == "stacked_merge"
              and e.get("dependency") == dep and e.get("wait_id") and when(e.get("at"))]
    ended = {e["wait_id"] for e in events if e.get("event") == "dependency wait end"}
    start = next((e for e in reversed(events) if e.get("event") == "dependency wait start"
                  and e["wait_id"] not in ended), None)
    return events, start


def stacked_end(top, main, start):
    if start:
        at = _merge_date(top, main, start["dependency"])
        if when(at) and when(start["at"]) <= when(at) <= when(repo.now()):
            return _end(start, at)


def stacked_wait(top, item, dep, state, main, pr, *, blocked):
    events, start = stacked_events(item, dep, pr, time_records.read(top, "events"))
    if blocked:
        if not start:
            _save(top, [_start(item, dep, "stacked_merge", repo.now())])
        return False
    if stop := stacked_end(top, main, start):
        _save(top, [stop])
        events.append(stop)
    changed = False
    for step in steps(events, "stacked_merge"):
        if step not in state.setdefault("steps", []):
            state["steps"].append(step)
            changed = True
    return changed


def released(top, dep, main, *, merged_at=None):
    """A published review can admit a child. A merge also releases stacked closes."""
    if "/" not in dep:
        return
    now = repo.now()
    at = now if merged_at is None else merged_at
    if not when(at) or when(at) > when(now):
        return
    events = time_records.read(top, "events")
    ended = {e.get("wait_id") for e in events if e.get("event") == "dependency wait end"}
    pending = [e for e in events if e.get("event") == "dependency wait start"
               and e.get("wait_id") and e["wait_id"] not in ended and e.get("dependency")
               and when(e.get("at")) and when(e["at"]) <= when(at)]
    affected = {e["item"] for e in pending if e["dependency"] == dep}
    if not affected:
        return
    busy = task._started(main, top)
    # A merge can release a stacked close, but cannot supply a missing
    # admission time for a child that already started.
    pending = [e for e in pending if e["item"] in affected and
               (e.get("phase") == "stacked_merge" or e["item"] not in busy)]
    if merged_at:
        _save(top, [_end(e, at) for e in pending if e["dependency"] == dep])
    # A merge can leave just one reviewed base and make the child eligible to stack.
    pending = [e for e in pending if e.get("phase") == "pre_start"
               and (not merged_at or e["dependency"] != dep)]
    if not pending:
        return
    from forge.workflows import plan_scope
    from forge.workflows import plan_records as story

    for item in {e["item"] for e in pending}:
        key, name = item.split("/")
        rows = task.rows(task.sections(story._plan(top, key)))
        row = rows.get(name)
        if row:
            after = plan_scope.after_parts(top, key, row, rows)
            base, error = can_start(item, after, task.cell_list(row["Scope"]), busy, main, top,
                                         for_timing=True)
            if base and not error:
                _save(top, [_end(e, at) for e in pending if e["item"] == item
                            and base == "origin/task/" + e["dependency"].replace("/", "-")])
