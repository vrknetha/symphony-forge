"""The work both `forge next` and Now can see, in one order."""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from functools import cache
from pathlib import Path
from typing import Any

from forge import approval, board, board_facts, codex, githooks, machine, mainred, native, nextstep, owner_choices, plan_scope, repo, review, stops, story, task

Item = dict[str, Any]
CHECK_WAIT = "Wait for the checks to finish."
APPROVER_WAIT = (
    "Automatic start cannot verify the approver. "
    "Assign it to yourself with forge assign, or start it manually with forge task start."
)
TRAIN = re.compile(r"Forge merge train: (.+) \(do not merge\)")
NEXT_ITEM = re.compile(r"Next: forge (task start|work|close|merge|land) (\S+)")
PART_KEY = re.compile(r"(?<![\w/-])[A-Z][A-Z0-9-]*/[A-Z0-9][A-Z0-9-]*(?![\w/-])")


def _saved(top: Path) -> dict[str, bool]:
    value = repo.git("config", "--local", "--default", "", "--get", "forge.queueOrder", cwd=top)
    return {token.removeprefix("*"): token.startswith("*") for token in value.split()}


def _ordered(saved: dict[str, bool], ids: Iterable[str]) -> list[str]:
    visible = set(ids)
    return [key for key in saved if key in visible] + sorted(visible - saved.keys())


def ordered_ids(top: Path, ids: Iterable[str]) -> list[str]:
    return _ordered(_saved(top), ids)


def move(top: Path, queue: list[Item], item: str, target: str, after: bool) -> int:
    visible = {row["key"]: row for row in queue}
    for key in (item, target):
        if key not in visible:
            raise repo.Refused(f'No item in the queue has the key "{key}". Choose a key from the list.', "forge next --queue")
    if item == target:
        raise repo.Refused("Choose two different items from the queue.", "forge next --queue")
    saved = _saved(top)
    order = list(dict.fromkeys([*saved, *visible]))
    order.remove(item)
    order.insert(order.index(target) + int(after), item)
    saved[item] = True
    value = " ".join(("*" if saved.get(key) else "") + key for key in order)
    repo.git("config", "--local", "forge.queueOrder", value, cwd=top)
    keys = [key for key in order if key in visible]
    row = visible[item]
    print(f'Moved "{row["title"]}" from {row["place"]} to {keys.index(item) + 1}.')
    if row["state"] != "Can start now":
        print(row["state"] + ". " + row["action"])
    for place, key in enumerate(keys, 1):
        if visible[key]["state"] == "Can start now":
            print(f'Item {place} is next: "{visible[key]["title"]}".')
            break
    else:
        print("No item can start now.")
    return 0


def rows(top: Path, history: Item, github: Item | None, checks: list[Item], full_run_failed: bool,
         entries: Item | None = None) -> list[Item]:
    from forge import recovery

    trees = history["worktrees"]
    pr_checks = {pr["headRefName"]: pr for pr in checks if pr.get("headRefName")}
    opened = {pr["headRefName"]: pr for pr in (github or {}).get("open", []) if pr.get("headRefName")}
    prs = {branch: {**pr_checks.get(branch, {}), **pr} for branch, pr in opened.items()}
    if github is None or not github.get("open_complete", True):
        prs = {**pr_checks, **prs}
    merged = {pr["headRefName"] for pr in board_facts.merged_prs(github)} - prs.keys()
    retained: dict[str, dict[str, Path]] = {}
    for rel, state, where in history["copies"]:
        if (isinstance(where, Path) and (match := board.STATE.fullmatch(rel)) and (part := match["task"])
                and where == trees.get(branch := f"task/{match['key']}-{part}")
                and (rel in history["states"] or branch in merged or state.get("status") in ("merged", "done"))):
            retained.setdefault(match["key"], {})[part] = where
    plans = nextstep._stories(top, history)
    for key in retained.keys() & history["stories"].keys():
        state = history["stories"][key]
        if state.get("status") == "done":
            plans[key] = None, state, history["docs"].get(f"{history['landed']}:plans/{key}.md", "")
    for ref in history["ref_states"]:
        if ref.startswith("refs/heads/story/") and (key := ref.removeprefix("refs/heads/story/")) not in plans:
            state = story.state_of(top, key, story.plan_ref(top, key, history), history)
            if state.get("status") != "dropped":
                plans[key] = None, state, ""
    main_checkout = Path(board.repo_root(top))
    roadmap = {entry["key"]: entry.get("status") for entry in repo.roadmap(main_checkout)}
    planned = {}
    names = {}
    for key in plans:
        if roadmap.get(key) in ("dropped", "superseded"):
            continue
        path, state, plan = plans[key]
        done = state.get("status") == "done"
        if done and key not in retained:
            continue
        if not (done or state.get("approval") or state.get("status") == "approved"):
            continue
        if not done:
            plan = story._plan(top, key, history=history)
        parts = {name: spec for name, spec in task.rows(task.sections(plan)).items()
                 if repo.ITEM.fullmatch(f"{key}/{name}")}
        for name, where in retained.get(key, {}).items():
            if name not in parts:
                title, _ = board_facts.part_identity(top, key, name, plan, where, history)
                parts[name] = {"Name": title}
        names.update((f"{key}/{name}", spec.get("Name") or "A part with no name yet") for name, spec in parts.items())
        planned[key] = path, state, plan, parts

    @cache
    def busy() -> dict[str, list[str]]:
        return task._started(history["landed"], top, history)

    @cache
    def title(item: str) -> str:
        if item in names:
            return names[item]
        state = history["best"].get(repo.state_path(item), {})
        return (state.get("title") or state.get("why") or "A fix with no name yet") if "/" not in item else "an earlier part"

    def owner_stop(item: str, reason: str, step: str) -> tuple[str, str]:
        if stops.stopped(top, item):
            return "Held", "You paused this work."
        if step.startswith("Next: merge "):
            return "Needs you", "Merge the pull request."
        if reason.startswith(f"{item} "):
            reason = "This work" + reason[len(item):]
        return "Needs you", PART_KEY.sub(lambda match: f'“{title(match[0])}”', reason)

    owner_stops = {item: owner_stop(item, reason, step) for item, reason, step in stops.open_list(top)}
    root = main_checkout.as_posix()
    slot_waits = {run.get("item") for run in machine.entries()
                  if run.get("repo_root") == root and not machine._admitted(run)}
    result = []

    def landed(item: str) -> bool:
        key, _, part = item.partition("/")
        return f"task/{key}-{part}" in merged or task._merged(history["landed"], item, top)

    def add(item: str, kind: str, name: str, state: str, action: str) -> None:
        result.append(dict(place=len(result) + 1, key=item, title=" ".join(name.split()), kind=kind,
                           state=state, action=" ".join(action.split()), group=None))

    for key, (path, record, plan, parts) in planned.items():
        approved = (record.get("approval") or {}).get("hash")
        current_approval = not approved or approved == story.approval_hash(plan)
        story_owner = task.owner(plan)

        @cache
        def plan_wait() -> tuple[str, str] | None:
            return _plan_wait(top, key, record, plan, path, history)

        @cache
        def approver_ok() -> bool:
            return approval.runner_is_approver(top, key, record.get("approval") or {})

        for part, spec in parts.items():
            item, branch = f"{key}/{part}", f"task/{key}-{part}"
            tree = trees.get(branch)
            if not tree and (record.get("status") == "done" or repo.state_path(item) in history["states"]
                             or branch in merged):
                continue
            state = nextstep._task(top, key, part, trees, merged, history, prs)
            pr = prs.get(branch)
            if state:
                state = nextstep.at_ref(top, item, {**state, "branch": state.get("branch") or branch}, pr)
            finished = state.get("status") in ("merged", "done")
            if (state.get("status") == "dropped" or (finished and not tree)
                    or (record.get("status") == "done" and not finished)):
                continue
            if state:
                status, action = _started(top, item, state, tree, pr, full_run_failed, owner_stops, slot_waits, title, landed)
            elif pr:
                status, action = "Waiting", CHECK_WAIT
            elif current_approval:
                status, action = (owner_stops.get(item) or plan_wait()
                                  or _unstarted(top, item, spec, parts, history, busy(), title,
                                                assigned=bool(task.developer(spec) or story_owner),
                                                approver_ok=approver_ok))
            else:
                continue
            add(item, "Story part", title(item), status, action)

    promoted = {state["from_fix"] for _, state, _ in history["copies"] if state.get("from_fix")}
    landed_fixes = history.get("landed_fixes", history["states"])
    branches = set(trees) | prs.keys() | {ref.removeprefix("refs/remotes/origin/") for ref in history["tips"]
                                         if ref.startswith(("refs/remotes/origin/fix/", "refs/remotes/origin/forge/"))}
    fixes = set()
    for branch in sorted(branches, key=lambda branch: (branch.partition("/")[2], branch not in trees, branch not in prs, branch)):
        kind, _, item = branch.partition("/")
        if kind not in ("fix", "forge") or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", item) or item in promoted | fixes:
            continue
        tree, pr = trees.get(branch), prs.get(branch)
        done = branch in merged or repo.state_path(item) in landed_fixes
        if done and not tree:
            continue
        state = (repo.read_state(item, tree) if tree else nextstep.remote_state(top, item, branch, pr, history)) or {}
        published = not state and pr and nextstep.remote_state(top, item, branch, history=history)
        if published and published.get("status") not in ("dropped", "merged", "done"):
            fixes.add(item)
            add(item, "Fix", published.get("title") or published.get("why") or title(item), "Waiting", CHECK_WAIT)
            continue
        if not state:
            continue
        state = {**state, "branch": state.get("branch") or branch}
        state = {**state, "status": "merged"} if done else nextstep.at_ref(top, item, state, pr)
        if state.get("status") == "dropped" or not tree and state.get("status") in ("merged", "done"):
            continue
        fixes.add(item)
        status, action = _started(top, item, state, tree, pr, full_run_failed, owner_stops, slot_waits, title, landed)
        add(item, "Fix", state.get("title") or state.get("why") or title(item), status, action)

    _mark_groups(result, pr_checks, prs)
    if entries:
        result = recovery.queue_rows(result, entries)
    saved = _saved(top)
    visible = {row["key"]: row for row in result}
    queue = []
    for place, key in enumerate(_ordered(saved, visible), 1):
        row = visible[key]
        row["place"] = place
        if saved.get(key):
            row["moved"] = True
        queue.append(row)
    return queue


def _plan_wait(top: Path, key: str, record: Item, plan: str, path: Path | None, history: Item) -> tuple[str, str] | None:
    main = history["landed"]
    ref = story.plan_ref(top, key, history)
    notes = board._read(top, path if path and ref == f"story/{key}" else ref, f"plans/{key}.read.md", history)
    try:
        if story.rounds(notes, json.dumps(record)):
            story.gate(key, f"plans/{key}.md", notes, repo.blob_hash(plan), plan, top)
    except repo.Refused:
        return "Waiting", "Wait for the updated plan to pass its review."
    if ref != main and story.plan_behind(top, key, main, history):
        return "Needs you", "Bring the latest changes into the story plan."
    return None


def _unstarted(top: Path, item: str, spec: Item, parts: Item, history: Item, busy: dict[str, list[str]],
               title: Callable[[str], str], *, assigned: bool = False,
               approver_ok: Callable[[], bool] | None = None) -> tuple[str, str]:
    main = history["landed"]
    after = plan_scope.after_parts(top, item.split("/", 1)[0], spec, parts, history)
    scope = task.cell_list(spec.get("Scope", ""))
    _, error = repo.command_fact(("can start", item, tuple(after), tuple(scope), main), top,
                                 lambda: task.can_start(item, after, scope, busy, main, top))
    pending = [dep for dep in task.waits_for(item, after, scope, busy) if not task._merged(main, dep, top)]
    if pending or error:
        files = next((line.removeprefix("Scope overlap: ").rstrip(".") for line in str(error).splitlines()
                      if line.startswith("Scope overlap: ")), "")
        blockers = ", ".join(f'“{title(dep)}”' for dep in pending)
        detail = f" before changing {files}" if files else ""
        return "Waiting", f"Wait for {blockers} to merge{detail}." if blockers else "Wait for earlier work to merge."
    if not assigned and approver_ok is not None and not approver_ok():
        return "Waiting", APPROVER_WAIT
    return "Can start now", "Start building."


def _started(top: Path, item: str, state: Item, tree: Path | None, pr: Item | None, full_run_failed: bool,
             owner_stops: dict[str, tuple[str, str]], slot_waits: set[str], title: Callable[[str], str],
             landed: Callable[[str], bool]) -> tuple[str, str]:
    if state.get("status") in ("merged", "done"):
        return "Merged", "Remove its finished work folder."
    branch = state["branch"]
    if pr:
        head = nextstep.review_ref(top, branch, pr)
        if head != pr.get("headRefOid"):
            pr = {field: pr[field] for field in ("headRefName", "headRefOid", "state") if field in pr}
        elif head and not nextstep._commit(top, head):
            return "Waiting", CHECK_WAIT
    required = nextstep._report_config(tree or top, {})["checks"] if pr else []
    check = board._checks(pr, required)[0]
    runs = board.active_runs(top, item, round_number=state.get("round"))
    status, receipt = nextstep._item_readiness(item, state, top, check, runs, pr)
    checks_pending = check == "running" or (required and check == "unknown" and status == "ready")
    waits = nextstep.person_waits(top, item, state, "waiting" if checks_pending else status or "started", pr)
    if any(wait["reason"] == "worker question" for wait in waits) or owner_choices.worker_question(top, item, pr):
        return "Needs you", "Answer the worker’s question."
    if any(wait["reason"] == "review loop" for wait in waits):
        return "Needs you", "Decide how the worker should continue."
    if ((repair := state.get(mainred.FIELD)) and repair != mainred.RELEASED
            and not mainred.ended(top, story.landed_ref(top), repair)):
        return "Held", f'Wait for “{title(repair)}” to fix the default branch.'
    if full_run_failed and "/" in item and status == "ready" and not checks_pending:
        return "Held", "Wait for the full test run to pass on the default branch."
    if item in owner_stops:
        return owner_stops[item]
    if status == "conflict":
        return "Needs you", "Resolve the changes that conflict."
    if item in slot_waits:
        return "Waiting", "Wait for a free place."
    if status == "reviewing":
        return "In review", "Act on the review when it finishes."
    if status == "working" and (tree or runs):
        if step := stopped_worker(top, item, state, runs):
            if any(run.get("kind") == "test" for run in runs):
                return "Waiting", "Wait for the tests to finish."
            return "Can start now", "Resume building." if step == "forge work {item}" else "Check the changes."
        return "Building", "Check the changes when the build finishes."
    if any(run.get("kind") == "test" for run in runs):
        return "Waiting", "Wait for the tests to finish."
    if (base := state.get("stacked_on")) and "/" in base and stacked_built(top, item, state, status, pr):
        if not landed(base):
            return "Waiting", f'Wait for “{title(base)}” to merge.'
        if not (closed_base := receipt.get("base")) or story.show(top, closed_base, repo.state_path(base)) is None:
            return "Can start now", f'Check the changes now that “{title(base)}” has merged.'
    if checks_pending or status == "waiting for checks":
        return "Waiting", CHECK_WAIT
    if status == "ready":
        if any(wait["reason"] == "merge" for wait in waits):
            return "Needs you", "Merge the pull request."
        return "Can start now", "Merge the changes."
    if status in ("fixing", "checks failed"):
        action = "Fix the failed checks." if status == "checks failed" else "Fix the problems found in review."
        return "Can start now", action
    if not tree:
        return "Waiting", "Continue from a checkout of this work."
    if status == "started" and state.get("kind") == "fix" and not task.unbuilt_fix(item, state, tree):
        return "Can start now", "Check the changes."
    if state.get("kind") == "story-done":
        return "Can start now", "Check the story outcome."
    return "Can start now", "Start building."


def stopped_worker(top: Path, item: str, state: Item, runs: list[Item]) -> str | None:
    """The next command when a saved build round has no running worker."""
    lock = codex._item_file(top, item, ".lock", "Build")
    if native.lock_alive(lock) is not False or any(run.get("kind") in ("work", "worker") for run in runs):
        return None
    activity = board._event_history(top)[1].get(item, [])
    ended = {event.get("run_id") for event in activity if event.get("event") == "run end"}
    interrupted = any(event.get("event") == "run start" and event.get("kind") in ("work", "worker")
                      and event.get("id") not in ended and event.get("round") == state.get("round")
                      for event in activity)
    return "forge work {item}" if codex._json(lock.with_suffix(".json")).get("native_round") or interrupted else "forge close {item}"


def stacked_built(top: Path, item: str, state: Item, status: str | None, pr: Item | None) -> bool:
    if status == "ready":
        return True
    if status != "waiting for checks" or (state.get("review") or {}).get("status") != "clean":
        return False
    head = nextstep.review_ref(top, state["branch"], pr)
    base = githooks.fix_base(top, state, story.landed_ref(top), head)
    return state["review"].get("changed") == review.fingerprint(head, item, top, state, base)


def _mark_groups(rows: list[Item], checks: dict[str, Item], prs: dict[str, Item]) -> None:
    # Legacy trains accept merge-ready items. The shared check can be running after their own checks pass.
    waiting = {row["key"]: row for row in rows if row["action"] in
               (CHECK_WAIT, "Merge the changes.", "Merge the pull request.")}
    number = 0
    for branch, draft in sorted(checks.items()):
        current = prs.get(branch, {})
        if (not branch.startswith("forge-merge-train/") or draft.get("isDraft") is not True
                or current.get("isDraft") is not True or draft.get("headRefOid") != current.get("headRefOid")
                or not (match := TRAIN.fullmatch(draft.get("title") or ""))
                or board._checks(draft, [], legacy_train=True)[0] != "running"):
            continue
        members = list(dict.fromkeys(match[1].split(", ")))
        if len(members) < 2 or not all(repo.ITEM.fullmatch(item) for item in members):
            continue
        marked = [waiting[item] for item in members if item in waiting]
        if len(marked) >= 2:
            group = chr(ord("A") + number) if number < 26 else str(number + 1)
            number += 1
            for row in marked:
                row.update(state="Testing together", action="Wait for the shared checks to finish.", group=group)
                del waiting[row["key"]]


def lines(queue: list[Item], *, preview: bool = False) -> list[str]:
    if not queue:
        return [] if preview else ["No work is in the queue."]
    count = len(queue)
    result = [f"{count} {'item' if count == 1 else 'items'}"]
    for row in queue[:5] if preview else queue:
        group = f" · Group {row['group']}" if row["group"] else ""
        result.append(f"{row['place']:>2} {row['title']} [{row['key']}] · {row['state']} · {row['action']}{group}")
    if preview:
        result.append(f"forge next --queue shows all {count}.")
    return result


def runner_advice(report: list[str], queue: list[Item] | None) -> list[str]:
    from forge import runner

    if not queue:
        return runner.next_action(report)
    places = {row["key"]: row["place"] for row in queue if row["state"] == "Can start now"}
    merges = {row["key"]: row["place"] for row in queue
              if row["action"] in ("Merge the changes.", "Merge the pull request.")}
    candidates = []
    for line in report:
        if match := NEXT_ITEM.match(line):
            verb, item = match.groups()
            rest = line[match.end():].split("  #", 1)[0].split()
            if verb == "land" and rest:
                if item in merges and all(key in merges for key in rest):
                    candidates.append((min(merges[key] for key in (item, *rest)), line))
            elif item in places:
                candidates.append((places[item], line))
    return runner.next_action([line for _, line in sorted(candidates)])
