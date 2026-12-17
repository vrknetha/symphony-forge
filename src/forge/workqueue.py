"""The work both `forge next` and Now can see, in one order."""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path
from threading import RLock
from typing import Any

from forge import approval, board, board_facts, codex, dependency_time, githooks, machine, mainred, native, nextstep, owner_choices, plan_scope, repo, review, stops, story, task
from forge.git import transport

Item = dict[str, Any]
CHECK_WAIT = "Wait for the checks to finish."
LOCAL_DISK_REASON = "local disk is full"
APPROVER_WAIT = (
    "Automatic start cannot verify the approver. "
    "Assign it to yourself with forge assign, or start it manually with forge task start."
)
TRAIN = re.compile(r"Forge merge train: (.+) \(do not merge\)")
NEXT_ITEM = re.compile(r"Next: forge (task start|work|close|merge|land) (\S+)")
PART_KEY = re.compile(r"(?<![\w/-])[A-Z][A-Z0-9-]*/[A-Z0-9][A-Z0-9-]*(?![\w/-])")
_UNSET = object()
_GIT_CACHE_LOCK = RLock()
_GIT_CACHE: dict[Path, Item] = {}


def invalidate_git_cache(top: Path) -> None:
    """Drop the latest reusable Git facts for this repo."""
    common = repo._common_path(top)
    with _GIT_CACHE_LOCK:
        _GIT_CACHE.pop(common, None)


def read_ref_snapshot(top: Path, landed: str, refs: dict[str, str], tips: dict[str, str],
                      omitted: set[str]) -> Item:
    """Reuse bulk ref/tree/blob reads while relevant refs are unchanged; keep only the latest per repo."""
    common = repo._common_path(top)
    landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
    landed_oid = tips.get(landed_ref, "")
    cache_key = (landed, tuple(sorted(refs.items())), tuple(sorted(tips.items())), frozenset(omitted))
    with _GIT_CACHE_LOCK:
        cached = _GIT_CACHE.get(common)
        if cached is not None and cached.get("ref_key") == cache_key:
            return cached["ref_data"]
        previous = _GIT_CACHE.pop(common, None)
    empty = repo.run("git", "hash-object", "-t", "tree", "--stdin", cwd=top)
    empty.check_returncode()
    # Apply each branch's differences to the default snapshot; retained branches share most blobs.
    snapshots: dict[str, dict[str, str]] = {tree: {} for tree in refs.values()}
    base_tree = refs[landed]
    # Git requires LF pairs; text-mode stdin adds CR on Windows and Git silently lists nothing.
    done = subprocess.run([shutil.which("git") or "git", "diff-tree", "--stdin", "-r", "--raw",
                           "-z", "--no-abbrev", "--no-renames", "--", ".factory/stories",
                           ".factory/fixes", "plans", "forge.toml"], cwd=top,
                          input=(f"{empty.stdout.strip()} {base_tree}\n" + "".join(
                              f"{base_tree} {tree}\n" for tree in snapshots if tree != base_tree)).encode("utf-8"),
                          capture_output=True, check=True, env={**os.environ, "FORGE_WORKER": "1"})
    fields = iter(done.stdout.decode("utf-8", errors="replace").split("\0"))
    tree = base_tree
    for field in fields:
        for line in field.splitlines():
            if line.startswith(":"):
                rel = next(fields)
                if rel not in omitted and (board.STATE.fullmatch(rel) or rel == "forge.toml"
                        or re.fullmatch(r"plans/[A-Z0-9][A-Z0-9-]*(\.read)?\.md", rel)):
                    blob = line.split()[3]
                    if blob == "0" * len(blob):
                        snapshots[tree].pop(rel, None)
                    else:
                        snapshots[tree][rel] = blob
            elif line:
                tree = line.split()[1]
                if tree != base_tree:
                    snapshots[tree] = dict(snapshots[base_tree])
    texts = board._blob_texts(top, list(dict.fromkeys(blob for files in snapshots.values() for blob in files.values())))
    blobs = {blob: repo.without_size_stop(story.json_of(text)) for blob, text in texts.items()}
    state_files = {tree_oid: {rel: blob for rel, blob in sorted(files.items()) if board.STATE.fullmatch(rel)}
                   for tree_oid, files in snapshots.items()}
    ref_copies: list[tuple[str, Item, str]] = []
    seen_states = set()
    for ref, tree_oid in refs.items():
        if ref == landed or ref.startswith("refs/remotes/"):
            for rel, blob in state_files[tree_oid].items():
                if ref == landed or (rel, blob) not in seen_states:
                    seen_states.add((rel, blob))
                    ref_copies.append((rel, blobs[blob], ref))
    ref_states = {ref: {rel: blobs[blob] for rel, blob in state_files[tree_oid].items()}
                  for ref, tree_oid in refs.items()}
    doc_refs = {alias for ref in refs
                for alias in (ref, ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"))}
    ref_trees = {alias: tree_oid for ref, tree_oid in refs.items()
                 for alias in (ref, ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"))}
    tip_trees = {oid: refs[landed] if ref == landed_ref else refs[ref]
                 for ref, oid in tips.items() if ref == landed_ref or ref in refs}
    docs = {f"{alias}:{rel}": texts[blob] for ref, tree_oid in refs.items()
            for alias in (ref, ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"))
            for rel, blob in snapshots[tree_oid].items() if rel not in state_files[tree_oid]}
    seen = list(dict.fromkeys(h for text in dict.fromkeys(docs.values())
                              for h in map(story._record(text)[0].get,  # pyright: ignore[reportPrivateUsage] -- shared plan-read frontmatter parser
                                           ("read_hash", "notes_seen")) if h))
    past_notes = board._blob_texts(top, seen, follow_notes=True)
    ref_data: Item = {
        "blobs": blobs,
        "texts": texts,
        "state_files": state_files,
        "ref_trees": ref_trees,
        "tip_trees": tip_trees,
        "ref_copies": ref_copies,
        "ref_states": ref_states,
        "docs": docs,
        "doc_refs": doc_refs,
        "past_notes": past_notes,
        "tips": dict(tips),
    }
    entry: Item = {"ref_key": cache_key, "ref_data": ref_data}
    if previous is not None and landed_oid and previous.get("landed_oid") == landed_oid and "landed_data" in previous:
        entry["landed_oid"] = landed_oid
        entry["landed_data"] = previous["landed_data"]
    with _GIT_CACHE_LOCK:
        _GIT_CACHE[common] = entry
    return ref_data


def landed_history_facts(
    top: Path, landed: str, landed_oid: str = "",
) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]], dict[str, str], dict[str, str]]:
    """Reuse merge dates and task outcomes while the landed commit OID is unchanged."""
    common = repo._common_path(top)
    oid = landed_oid or repo.resolve_commit(top, landed)
    with _GIT_CACHE_LOCK:
        cached = _GIT_CACHE.get(common)
        if cached is not None and cached.get("landed_oid") == oid and "landed_data" in cached:
            return cached["landed_data"]
    try:
        newest, first = board_facts.merge_dates(top, landed)
        dates = {rel: at.isoformat() for rel, (_, date) in newest.items()
                 if board.STATE.fullmatch(rel) and (at := board._when(date)) is not None}
        messages = board_facts.task_outcomes(top, landed, newest)
    except Exception:
        with _GIT_CACHE_LOCK:
            _GIT_CACHE.pop(common, None)
        raise
    data = (newest, first, dates, messages)
    with _GIT_CACHE_LOCK:
        entry = dict(_GIT_CACHE.get(common, {}))
        entry["landed_oid"] = oid
        entry["landed_data"] = data
        _GIT_CACHE[common] = entry
    return data


def eligibility_history(top: Path) -> Item:
    """Load bulk Git facts for queue eligibility, reusing unchanged ref/tree/blob snapshots."""
    common = repo._common_path(top)
    try:
        landed = story.landed_ref(top)
        history: Item = {"landed": landed}
        copies = board._copies(top, landed, history)
        landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
        landed_oid = history["tips"][landed_ref]
        _, _, dates, messages = landed_history_facts(top, landed, landed_oid)
    except Exception:
        with _GIT_CACHE_LOCK:
            _GIT_CACHE.pop(common, None)
        raise
    landed_states = {rel: state for rel, state, where in copies if where == landed}
    states = {match["key"]: state for rel, state in landed_states.items()
              if (match := board.STATE.fullmatch(rel)) and match["key"] and not match["task"]}
    history.update(copies=copies, stories=states, dates=dates, messages=messages, states=landed_states)
    for key in states:
        states[key] = story.completed(top, key, landed, history)
    cutoff = (board._when(repo.now()) or datetime.now(timezone.utc)) - timedelta(days=7)
    expired = {rel for rel, at in dates.items() if not rel.endswith("/story.json")
               and (when := board._when(at)) is not None and when < cutoff}
    for key, state in states.items():
        if state.get("status") == "done" and (at := board._when(state.get("finished"))) and at < cutoff:
            expired.add(repo.state_path(key))
    history["expired"] = expired
    transport.seed_history(top, history)
    return history


@dataclass(frozen=True)
class PartEligibility:
    """Structured eligibility for one unstarted story part, shared across queue, next and runner."""
    item: str
    story: str
    part: str
    blockers: tuple[str, ...]
    assignee: str | None
    who: str
    can_start_manually: bool
    can_start_automatically: bool
    stacked_base: str | None = None
    manual_error: repo.Refused | None = None
    hold: tuple[str, str] | None = None
    plan_wait: tuple[str, str] | None = None
    approver_wait: bool = False


@dataclass(frozen=True)
class EligibilityPlan:
    """Ordered unstarted-part eligibility and whether any eligible part waits on remote work."""
    parts: tuple[PartEligibility, ...]
    waiting_elsewhere: bool = False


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
    repo_disk_wait, item_disk_waits = _disk_waits(root)
    slot_waits = {
        **item_disk_waits,
        **{
            run["item"]: (run.get("wait_destination") or "this laptop", run.get("wait_reason") or "")
            for run in machine.entries()
            if run.get("repo_root") == root and run.get("item") and not machine._admitted(run)
        },
    }
    result = []

    def landed(item: str) -> bool:
        key, _, part = item.partition("/")
        return f"task/{key}-{part}" in merged or task._merged(history["landed"], item, top)

    def add(item: str, kind: str, name: str, state: str, action: str,
            wait: tuple[str, str] | None = None) -> None:
        row: Item = dict(place=len(result) + 1, key=item, title=" ".join(name.split()), kind=kind,
                         state=state, action=" ".join(action.split()), group=None)
        if wait and wait[0]:
            row["wait_destination"] = wait[0]
            if wait[1]:
                row["wait_reason"] = wait[1]
        result.append(row)

    for key, (path, record, plan, parts) in planned.items():
        pending_parts: dict[str, Item] = {}
        row_items: list[tuple[str, str, Item | None, Item | None]] = []
        for part, spec in parts.items():
            item, branch = f"{key}/{part}", f"task/{key}-{part}"
            tree = trees.get(branch)
            if not tree and (record.get("status") == "done" or repo.state_path(item) in history["states"]
                             or branch in merged):
                continue
            state = nextstep._task(top, key, part, trees, merged, history, prs)
            if state and incomplete_task_checkout(top, item, branch, tree, history):
                state = {}
            pr = prs.get(branch)
            if state:
                state = nextstep.at_ref(top, item, {**state, "branch": state.get("branch") or branch}, pr)
            finished = state.get("status") in ("merged", "done")
            if (state.get("status") == "dropped" or (finished and not tree)
                    or (record.get("status") == "done" and not finished)):
                continue
            row_items.append((part, item, state, pr))
            if not state and not pr:
                pending_parts[part] = spec
        eligibility = story_eligibility(
            top, key, plan, record, path, parts, pending_parts, history["landed"], history,
            busy=busy(), owner_stops=owner_stops, check_viewer=False,
        )
        for part, item, state, pr in row_items:
            wait = None
            if state:
                status, action = _started(top, item, state, trees.get(f"task/{key}-{part}"), pr,
                                          full_run_failed, owner_stops, slot_waits, title, landed)
                if status == "Can start now" and repo_disk_wait is not None:
                    status, action, wait = "Waiting", format_wait(*repo_disk_wait), repo_disk_wait
                elif status == "Waiting" and (slot := slot_waits.get(item)) and action == format_wait(*slot):
                    wait = slot
            elif pr:
                status, action = "Waiting", CHECK_WAIT
            elif part in eligibility:
                status, action = _unstarted_row(eligibility[part], title)
                if status == "Can start now" and (disk := item_disk_waits.get(item) or repo_disk_wait):
                    status, action, wait = "Waiting", format_wait(*disk), disk
            else:
                continue
            add(item, "Story part", title(item), status, action, wait)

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
        wait = None
        if status == "Can start now" and repo_disk_wait is not None:
            status, action, wait = "Waiting", format_wait(*repo_disk_wait), repo_disk_wait
        elif status == "Waiting" and (slot := slot_waits.get(item)) and action == format_wait(*slot):
            wait = slot
        add(item, "Fix", state.get("title") or state.get("why") or title(item), status, action, wait)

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


def _approval_current(key: str, record: Item, plan: str, path: Path | None) -> bool:
    if path is not None:
        return approval.waiting_digest(key, path) is None
    approved = (record.get("approval") or {}).get("hash")
    return not approved or approved == story.approval_hash(plan)


def _plan_wait(top: Path, key: str, record: Item, plan: str, path: Path | None,
               history: Item | None) -> tuple[str, str] | None:
    main = history["landed"] if history is not None else story.landed_ref(top)
    ref = story.plan_ref(top, key, history)
    local_plan = path is not None and ref == f"story/{key}" and (path / "plans" / f"{key}.md").is_file()
    if local_plan:
        notes_path, state_path = path / "plans" / f"{key}.read.md", path / repo.state_path(key)
        notes = notes_path.read_text(encoding="utf-8") if notes_path.is_file() else ""
        saved = state_path.read_text(encoding="utf-8") if state_path.is_file() else ""
    elif history is not None:
        notes = board._read(top, path if path and ref == f"story/{key}" else ref, f"plans/{key}.read.md", history)
        saved = json.dumps(record)
    else:
        notes = story.show(top, ref, f"plans/{key}.read.md") or ""
        saved = story.show(top, ref, repo.state_path(key)) or json.dumps(record)
    try:
        if story.rounds(notes, saved):
            story.gate(key, f"plans/{key}.md", notes, repo.blob_hash(plan), plan, top)
    except repo.Refused:
        return "Waiting", "Wait for the updated plan to pass its review."
    if ref != main and story.plan_behind(top, key, main, history):
        return "Needs you", "Bring the latest changes into the story plan."
    return None


def story_eligibility(
    top: Path,
    key: str,
    plan: str,
    record: Item,
    path: Path | None,
    parts: dict[str, Item],
    unstarted: Iterable[str],
    main: str,
    history: Item | None = None,
    *,
    busy: dict[str, list[str]] | None = None,
    owner_stops: dict[str, tuple[str, str]] | None = None,
    unavailable: set[str] | None = None,
    check_approval: bool = True,
    plan_wait: tuple[str, str] | None | object = _UNSET,
    check_viewer: bool = True,
    warn_login: bool = True,
    automatic_only: bool = False,
    in_flight: set[str] | None = None,
) -> dict[str, PartEligibility]:
    """Compute structured manual and automatic start eligibility for one story's unstarted parts."""
    names = list(unstarted)
    if not names:
        return {}
    if check_approval and not _approval_current(key, record, plan, path):
        return {}
    busy_map = task._started(main, top, history) if busy is None else busy
    story_wait = _plan_wait(top, key, record, plan, path, history) if plan_wait is _UNSET else plan_wait
    story_held = stops.stopped(top, key)
    story_owner = task.owner(plan)
    blocked_items = unavailable or set()
    active_children = in_flight or set()

    @cache
    def approver_ok() -> bool:
        return approval.runner_is_approver(top, key, record.get("approval") or {})

    @cache
    def viewer_login() -> str | None:
        return task.github_login(top, warn=warn_login)

    found: dict[str, PartEligibility] = {}
    for part in names:
        item = f"{key}/{part}"
        spec = parts[part]
        after = spec["after"] if "after" in spec else plan_scope.after_parts(top, key, spec, parts, history)
        scope = spec["scope"] if "scope" in spec else task.cell_list(spec.get("Scope", ""))
        pending = tuple(dep for dep in task.waits_for(item, after, scope, busy_map)
                        if dep in active_children or not task._merged(main, dep, top))
        hold = (owner_stops.get(item) if owner_stops is not None
                else (("Held", "You paused this work.") if stops.stopped(top, item) else None))
        if story_held and hold is None:
            hold = ("Held", "You paused this work.")
        if automatic_only:
            stacked_base, manual_error = None, None
        else:
            stacked_base, manual_error = repo.command_fact(
                ("can start", item, tuple(after), tuple(scope), main), top,
                lambda: task.can_start(item, after, scope, busy_map, main, top))
        assignee = task.developer(spec) or story_owner
        who = assignee or "approver"
        manual_ready = hold is None and story_wait is None and manual_error is None
        auto_ready = hold is None and story_wait is None and not pending and item not in blocked_items
        approver_wait = False
        if assignee:
            if check_viewer and (manual_ready or auto_ready):
                login = viewer_login()
                same_user = bool(login and assignee.casefold() == login.casefold())
                if manual_ready and login is not None and not same_user:
                    manual_ready = False
                if auto_ready and not same_user:
                    auto_ready = False
            elif not check_viewer:
                auto_ready = False
        elif auto_ready and not approver_ok():
            auto_ready = False
            approver_wait = True
        found[part] = PartEligibility(
            item=item,
            story=key,
            part=part,
            blockers=pending,
            assignee=assignee,
            who=who,
            can_start_manually=manual_ready,
            can_start_automatically=auto_ready,
            stacked_base=stacked_base,
            manual_error=manual_error,
            hold=hold,
            plan_wait=story_wait if isinstance(story_wait, tuple) else None,
            approver_wait=approver_wait,
        )
    return found


def _unstarted_row(entry: PartEligibility, title: Callable[[str], str]) -> tuple[str, str]:
    if entry.hold:
        return entry.hold
    if entry.plan_wait:
        return entry.plan_wait
    if entry.blockers or entry.manual_error:
        files = next((line.removeprefix("Scope overlap: ").rstrip(".")
                      for line in str(entry.manual_error or "").splitlines()
                      if line.startswith("Scope overlap: ")), "")
        blockers = ", ".join(f'“{title(dep)}”' for dep in entry.blockers)
        detail = f" before changing {files}" if files else ""
        return "Waiting", f"Wait for {blockers} to merge{detail}." if blockers else "Wait for earlier work to merge."
    if entry.approver_wait:
        return "Waiting", APPROVER_WAIT
    return "Can start now", "Start building."


def start_eligibility(
    top: Path,
    *,
    history: Item | None = None,
    local: Iterable[str] = (),
    unavailable: Iterable[str] = (),
    exclude: Iterable[str] = (),
    in_flight: Iterable[str] = (),
    candidates: Iterable[str] | None = None,
    record_waits: bool = False,
    prs: dict[str, Item] | None = None,
    merged_prs: set[str] | None = None,
) -> EligibilityPlan:
    """Return ordered eligibility for all unstarted approved story parts."""
    allowed = set(candidates) if candidates is not None else None
    if allowed is not None and not allowed:
        return EligibilityPlan((), waiting_elsewhere=False)
    with repo.command_cache(snapshot=True):
        if history is None:
            history = eligibility_history(top)
        else:
            transport.seed_history(top, history)
        return _start_eligibility(
            top, history=history, local=local, unavailable=unavailable, exclude=exclude,
            in_flight=in_flight, allowed=allowed, record_waits=record_waits, prs=prs, merged_prs=merged_prs,
        )


def _start_eligibility(
    top: Path,
    *,
    history: Item,
    local: Iterable[str] = (),
    unavailable: Iterable[str] = (),
    exclude: Iterable[str] = (),
    in_flight: Iterable[str] = (),
    allowed: set[str] | None = None,
    record_waits: bool = False,
    prs: dict[str, Item] | None = None,
    merged_prs: set[str] | None = None,
) -> EligibilityPlan:
    main = history["landed"]
    local_set, unavailable_set, exclude_set = set(local), set(unavailable), set(exclude)
    active_children = set(in_flight)
    merged_set, prs_map = merged_prs or set(), prs or {}
    try:
        busy = task._started(main, top, history)
    except subprocess.CalledProcessError as error:
        # A merge can delete a task ref between listing it and reading it.
        if error.cmd[:2] != ["git", "ls-tree"] or repo.run(
                "git", "show-ref", "--verify", "--quiet", error.cmd[4], cwd=top).returncode != 1:
            raise
        return EligibilityPlan((), waiting_elsewhere=True)
    trees = history["worktrees"] if history is not None and "worktrees" in history else story.worktrees(top)
    plans = nextstep._stories(top, history)
    story_refs = history["ref_states"] if history is not None else nextstep.branch_tips(top)
    for ref in story_refs:
        if ref.startswith("refs/heads/story/") and (key := ref.removeprefix("refs/heads/story/")) not in plans:
            state = story.state_of(top, key, story.plan_ref(top, key, history), history)
            if state.get("status") != "dropped":
                plans[key] = None, state, ""
    main_checkout = Path(board.repo_root(top))
    roadmap = {entry["key"]: entry.get("status") for entry in repo.roadmap(main_checkout)}
    owner_stops = {
        item: (("Held", "You paused this work.") if stops.stopped(top, item) else ("Needs you", reason))
        for item, reason, _ in stops.open_list(top)
    }
    event_history = board._event_history(top)[1] if record_waits else None
    by_item: dict[str, PartEligibility] = {}
    for key, (path, record, _) in plans.items():
        if roadmap.get(key) in ("dropped", "superseded"):
            continue
        if record.get("status") in ("done", "dropped"):
            continue
        if not (record.get("approval") or record.get("status") == "approved"):
            continue
        plan = story._plan(top, key, history=history)
        if not _approval_current(key, record, plan, path):
            continue
        story_title = record.get("title") or key
        doc: Item | None = None
        if (nextstep._native_round(top, key, story_title, "Grill")
                or any(run.get("kind") == "read" for run in board.active_runs(top, key))):
            story_wait: tuple[str, str] | None = ("Waiting", "Wait for the updated plan to pass its review.")
            parts = {name: spec for name, spec in task.rows(task.sections(plan)).items()
                     if repo.ITEM.fullmatch(f"{key}/{name}")}
        else:
            try:
                doc = story.parse(plan, top, history=history, key=key)
            except ValueError:
                story_wait = ("Needs you", "Fix the malformed story plan.")
                parts = {name: spec for name, spec in task.rows(task.sections(plan)).items()
                         if repo.ITEM.fullmatch(f"{key}/{name}")}
            else:
                parts = {row["id"]: row for row in doc["tasks"] if repo.ITEM.fullmatch(f"{key}/{row['id']}")}
                story_wait = _plan_wait(top, key, record, plan, path, history)
        unstarted = []
        for part in parts:
            item, branch = f"{key}/{part}", f"task/{key}-{part}"
            if allowed is not None and item not in allowed:
                continue
            if (item in busy or item in local_set or item in exclude_set
                    or (branch in trees and not incomplete_task_checkout(top, item, branch, trees[branch], history))
                    or branch in merged_set or branch in prs_map):
                continue
            if repo.state_path(item) in history["states"] if history is not None else task._merged(main, item, top):
                continue
            unstarted.append(part)
        entries = story_eligibility(
            top, key, plan, record, path, parts, unstarted, main, history,
            busy=busy, owner_stops=owner_stops, unavailable=unavailable_set,
            check_approval=False, plan_wait=story_wait, check_viewer=True,
            warn_login=False, automatic_only=not record_waits, in_flight=active_children,
        )
        if record_waits and story_wait is None and doc is not None and entries and event_history is not None:
            dependency_time.observe(
                top, key, plan, record, doc["tasks"], main,
                {part: list(entry.blockers) for part, entry in entries.items()},
                {part: (entry.stacked_base, entry.manual_error) for part, entry in entries.items()},
                event_history, record=True,
            )
        for entry in entries.values():
            by_item[entry.item] = entry
    ordered = tuple(by_item[item] for item in ordered_ids(top, by_item))
    elsewhere = {item for item in busy.keys() - local_set
                 if not stops.stopped(top, item) and not stops.parked(top, item)}
    waits = {
        entry.item: set(entry.blockers)
        for entry in ordered
        if entry.item not in unavailable_set and entry.hold is None and entry.plan_wait is None
    }
    active = (busy.keys() & (local_set | elsewhere)) - unavailable_set
    while stalled := {item for item, blockers in waits.items() if blockers - active - waits.keys()}:
        for item in stalled:
            del waits[item]
    return EligibilityPlan(parts=ordered, waiting_elsewhere=any(blockers & elsewhere for blockers in waits.values()))


def wait_details(
    kind: str, *, low_memory: bool = False, high_load: bool = False,
    backlog: bool = False, remote_host: str | None = None, remote_reason: str | None = None,
) -> tuple[str, str]:
    """Shared destination and plain-English wait reason for a machine capacity wait."""
    local_reason = (
        "memory is low" if low_memory else
        "machine load is high" if high_load else
        "the test line is full" if backlog else
        "all test places are in use" if kind == "test" else
        "all worker places are in use"
    )
    if remote_host:
        other = remote_reason or "all worker places are in use"
        reason = local_reason if other == local_reason else f"this laptop: {local_reason}; {remote_host}: {other}"
        return f"this laptop and {remote_host}", reason
    return "this laptop", local_reason


def format_wait(destination: str | None, reason: str | None) -> str:
    """Plain-English queue action text for a destination wait."""
    if destination and reason:
        return f"Wait for {destination} ({reason})."
    if destination:
        return f"Wait for {destination}."
    return "Wait for a free place."


class DiskWaits:
    """Isolated per-repo and runner-wide disk-full timers and runner.json sync."""

    def __init__(self, marker: str, retry_delay: float, max_age: float,
                 tidy: Callable[[Path], Any], notify: Callable[[str, str], Any],
                 ended: Callable[..., Any]) -> None:
        self.marker, self.retry_delay, self.max_age = marker, retry_delay, max_age
        self._tidy, self._notify, self._ended = tidy, notify, ended
        self.runner_since: float | None = None
        self.repo_waits: dict[Path, float] = {}
        self.notified: set[Path] = set()
        self.published_waits: list[list[str]] = []

    def _suppress_enospc(self, call: Callable[[], Any]) -> bool:
        try:
            call()
            return True
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            return False

    def sync(self, runner_info: Item, info_path: Path, resource_waits: dict[tuple[Path, str], tuple[str, float, float]],
             write_json: Callable[[Path, Item], None]) -> None:
        active_repos = set(self.repo_waits) | {top for (top, _), (r, _, _) in resource_waits.items() if r == self.marker}
        if self.runner_since is None:
            self.notified.intersection_update(active_repos)
        waits = [[top.as_posix(), "", LOCAL_DISK_REASON] for top in sorted(self.repo_waits)]
        waits.extend([top.as_posix(), item, LOCAL_DISK_REASON]
                     for (top, item), (reason, _, _) in sorted(resource_waits.items()) if reason == self.marker)
        if waits == self.published_waits and runner_info.get("disk_waits", []) == waits:
            return
        if waits:
            runner_info["disk_waits"] = waits
        else:
            runner_info.pop("disk_waits", None)
        if self._suppress_enospc(lambda: write_json(info_path, runner_info)):
            self.published_waits = waits

    def note(self, top: Path) -> None:
        if top in self.notified:
            return
        self.notified.add(top)
        self._suppress_enospc(lambda: self._tidy(top))
        self._notify("Forge", "The disk is full; Forge waits")

    def stop(self, key: tuple[Path, str] | None, code: int, lines: list[str]) -> None:
        if key is not None and self._suppress_enospc(lambda: self._ended(*key, code, lines)):
            return
        self._notify("Forge", "The disk is still full after 24 hours. Make space and run forge next.")

    def schedule_repo(self, top: Path, now: float, repo_retries: dict[Path, float]) -> None:
        started = self.repo_waits.get(top)
        if started is None:
            started = self.repo_waits[top] = now
            self.note(top)
        deadline = started + self.max_age
        if now >= deadline:
            self.stop(None, 1, [self.marker])
            self.repo_waits.pop(top, None)
            repo_retries.pop(top, None)
        else:
            repo_retries[top] = min(now + self.retry_delay, deadline)

    def prune(self, remembered: set[Path]) -> bool:
        before = len(self.repo_waits)
        self.repo_waits = {top: since for top, since in self.repo_waits.items() if top in remembered}
        return len(self.repo_waits) != before

    def runner_wait(self, top: Path, now: float) -> float | None:
        if self.runner_since is None:
            self.runner_since = now
            self.note(top)
        deadline = self.runner_since + self.max_age
        return None if now >= deadline else now + min(self.retry_delay, deadline - now)

    def schedule_item(
        self, key: tuple[Path, str], lines: list[str], now: float,
        resource_waits: dict[tuple[Path, str], tuple[str, float, float]],
        retries: dict[tuple[Path, str], float],
        *, pin_pattern: re.Pattern[str], poll_initial: float, poll_cap: float,
    ) -> str:
        """Schedule a per-item disk or unpublished-pin retry; return '', 'retry', 'disk_expired', or 'pin_expired'."""
        top, item = key
        output = "\n".join(lines)
        pin = pin_pattern.search(output)
        if self.marker in output:
            reason = self.marker
            previous_reason, started, _ = resource_waits.get(key, ("", now, self.retry_delay))
            if previous_reason != reason:
                started = now
                self.note(top)
            delay = self.retry_delay
        elif pin:
            reason = pin[1]
            previous_reason, started, delay = resource_waits.get(key, ("", now, 0))
            if previous_reason != reason:
                started, delay = now, poll_initial
                self._notify("Forge", f"{item} waits for Forge {reason} to be published")
            else:
                delay = min(delay * 2, poll_cap)
        else:
            return ""
        deadline = started + self.max_age
        if now >= deadline:
            return "disk_expired" if reason == self.marker else "pin_expired"
        resource_waits[key] = (reason, started, delay)
        retries[key] = min(now + delay, deadline)
        return "disk_retry" if reason == self.marker else "retry"


def _disk_waits(root: str) -> tuple[tuple[str, str] | None, dict[str, tuple[str, str]]]:
    """Active local disk waits recorded by the live runner for this repo."""
    from forge import runner

    repo_wait: tuple[str, str] | None = None
    item_waits: dict[str, tuple[str, str]] = {}
    for entry in runner.active().get("disk_waits", []):
        if isinstance(entry, list) and len(entry) >= 2 and entry[0] == root:
            reason = entry[2] if len(entry) > 2 and isinstance(entry[2], str) and entry[2] else LOCAL_DISK_REASON
            if entry[1]:
                item_waits[str(entry[1])] = ("this laptop", reason)
            else:
                repo_wait = ("this laptop", reason)
    return repo_wait, item_waits


def incomplete_task_checkout(top: Path, item: str, branch: str, tree: Path | None, history: Item | None = None) -> bool:
    """Whether a local task checkout has no committed task state on its local or remote branch."""
    if tree is None or not branch.startswith("task/"):
        return False
    rel = repo.state_path(item)
    if history is not None and "ref_states" in history:
        refs = history["ref_states"]
        return f"refs/heads/{branch}" in refs and rel not in refs.get(f"refs/heads/{branch}", {}) and rel not in refs.get(f"refs/remotes/origin/{branch}", {})
    return (task.show(branch, rel, top) is None and task.show(f"origin/{branch}", rel, top) is None
            and repo.run("git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", cwd=top).returncode == 0)


def split_incomplete_starts(
    top: Path, local_items: list[tuple[str, str, Path | None, Item]],
) -> tuple[list[tuple[str, str, Path | None, Item]], list[str]]:
    """Separate partly created task checkouts with uncommitted state from started local items."""
    incomplete = [item for item, branch, tree, _ in local_items if incomplete_task_checkout(top, item, branch, tree)]
    return [entry for entry in local_items if entry[0] not in set(incomplete)], incomplete


def _blob_bytes(top: Path, spec: str) -> bytes | None:
    done = subprocess.run([shutil.which("git") or "git", "cat-file", "blob", spec], cwd=top, capture_output=True)
    return done.stdout if done.returncode == 0 else None


def _expected_roadmap(top: Path, ref: str, carry_ref: str, key: str) -> bytes | None:
    entries = story.json_of(task.show(carry_ref, "plans/roadmap.json", top)).get("items", [])
    entry = next((row for row in entries if isinstance(row, dict) and row.get("key") == key), None)
    data = story.json_of(task.show(ref, "plans/roadmap.json", top))
    items = data.get("items") if isinstance(data.get("items"), list) else []
    if not entry or key in {row.get("key") for row in items if isinstance(row, dict)}:
        return None
    last = max((row["order"] for row in items if isinstance(row, dict) and isinstance(row.get("order"), int)), default=0)
    data["items"] = items + [{**{k: v for k, v in entry.items() if k != "status"}, "order": last + 1}]
    return (json.dumps(data, indent=2) + "\n").encode("utf-8")


def _is_expected_carry_commit(top: Path, commit: str, item: str, carry: tuple[str, list[str]]) -> bool:
    if repo.git("show", "-s", "--format=%s", commit, cwd=top) != f"Bring in the approved plan from {carry[0]}":
        return False
    parents = repo.git("rev-list", "--parents", "-n", "1", commit, cwd=top).split()[1:]
    if len(parents) != 1:
        return False
    changed = [p for p in repo.git("diff-tree", "--no-commit-id", "--name-only", "-r", "-z",
                                   "--no-renames", commit, cwd=top).split("\0") if p]
    expected_files = [p for p in repo.git("ls-tree", "-r", "--name-only", "-z",
                                          carry[0], "--", *carry[1], cwd=top).split("\0") if p]
    roadmap = _expected_roadmap(top, parents[0], carry[0], item.split("/", 1)[0])
    if not changed or not set(changed) <= (set(expected_files) | ({"plans/roadmap.json"} if roadmap is not None else set())):
        return False
    return (all(_blob_bytes(top, f"{commit}:{p}") == _blob_bytes(top, f"{carry[0]}:{p}") for p in expected_files)
            and (roadmap is None or _blob_bytes(top, f"{commit}:plans/roadmap.json") == roadmap))


def _is_start_state(data: bytes | None, branch: str) -> bool:
    parsed = story.json_of(data.decode("utf-8", errors="replace")) if data is not None else {}
    return parsed.get("status") == "started" and parsed.get("branch") == branch


def _valid_start_dirty(top: Path, path: Path, item: str, branch: str, rel: str,
                       carry: tuple[str, list[str]] | None, carry_done: bool, entry: str) -> bool:
    xy, file_rel = entry[:2], entry[3:]
    full = path / file_rel
    if full.is_symlink() or not full.is_file():
        return False
    raw = full.read_bytes()
    staged = _blob_bytes(path, f":{file_rel}") if xy[0] not in (" ", "?") else None
    if file_rel == rel:
        return _is_start_state(raw, branch) and (xy[0] in (" ", "?") or _is_start_state(staged, branch))
    if file_rel == Path(rel).with_suffix(".tmp").as_posix():
        return xy == "??" and (not raw or raw.lstrip().startswith(b"{"))
    if not carry or carry_done:
        return False
    if file_rel == "plans/roadmap.json":
        expected = _expected_roadmap(top, branch, carry[0], item.split("/", 1)[0])
    elif any(file_rel == p.rstrip("/") or file_rel.startswith(p.rstrip("/") + "/") for p in carry[1]):
        expected = _blob_bytes(top, f"{carry[0]}:{file_rel}")
    else:
        return False
    return expected is not None and raw == expected and (xy[0] in (" ", "?") or staged == expected)


def _conflicting_target(top: Path, path: Path, item: str, branch: str, rel: str,
                        carry: tuple[str, list[str]] | None, carry_done: bool) -> str:
    """Detect conflicting files at start/carry destinations even when excluded by Git ignore rules."""
    for target, valid in (
        (rel, lambda raw: _is_start_state(raw, branch)),
        (Path(rel).with_suffix(".tmp").as_posix(), lambda raw: not raw or raw.lstrip().startswith(b"{")),
    ):
        full = path / target
        if full.is_symlink() or full.is_dir() or (full.is_file() and not valid(full.read_bytes())):
            return target
    if not carry or carry_done:
        return ""
    targets = [
        (p, (_blob_bytes(top, f"{branch}:{p}"), _blob_bytes(top, f"{carry[0]}:{p}")))
        for p in repo.git("ls-tree", "-r", "--name-only", "-z", carry[0], "--", *carry[1], cwd=top).split("\0") if p
    ]
    if (roadmap := _expected_roadmap(top, branch, carry[0], item.split("/", 1)[0])) is not None:
        targets.append(("plans/roadmap.json", (_blob_bytes(top, f"{branch}:plans/roadmap.json"), roadmap)))
    for dest_rel, allowed in targets:
        full = path / dest_rel
        if full.is_symlink() or full.is_dir() or (full.is_file() and full.read_bytes() not in allowed):
            return dest_rel
    return ""


def prepare_checkout(
    item: str, branch: str, path: Path, base: str, carry: tuple[str, list[str]] | None = None,
) -> tuple[bool, bool]:
    """Create a fresh worktree, or safely resume a partly created task checkout with no user work."""
    top = repo.root()
    has_branch = repo.run("git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", cwd=top).returncode == 0
    if not branch.startswith("task/") or (not has_branch and not path.exists()):
        repo.git("worktree", "add", "-q", "--no-track", "-b", branch, str(path), base, cwd=top)
        return False, False
    if not has_branch:
        raise repo.Refused(f"Folder {path} already exists. Move or remove it before starting {item}.", "git worktree list")
    rel = repo.state_path(item)
    if (repo.run("git", "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{branch}", cwd=top).returncode == 0
            or task.show(branch, rel, top) is not None):
        raise repo.Refused(f"Branch {branch} already has committed work. Inspect it before starting {item}.",
                           f"git log -n 5 --oneline {branch}")
    commits = repo.git("rev-list", f"{base}..{branch}", cwd=top).splitlines()
    carry_done = bool(carry) and len(commits) == 1 and _is_expected_carry_commit(top, commits[0], item, carry)
    if commits and not carry_done:
        raise repo.Refused(f"Branch {branch} already has commits beyond its base. Save or remove them before starting {item}.",
                           f"git log --oneline {base}..{branch}")
    existing = story.worktrees(top).get(branch)
    if existing is not None:
        if existing.resolve() != path.resolve():
            raise repo.Refused(f"Branch {branch} is already checked out at {existing}. Move or remove it before starting {item}.",
                               f"git -C {repo.quote(str(existing))} status")
        status = repo.run("git", "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", cwd=path)
        status.check_returncode()
        dirty = [entry for entry in status.stdout.split("\0") if entry]
        bad = next((entry[3:] for entry in dirty if not _valid_start_dirty(top, path, item, branch, rel, carry, carry_done, entry)), "")
        bad = bad or _conflicting_target(top, path, item, branch, rel, carry, carry_done)
        if bad:
            raise repo.Refused(f"Checkout {path} already has local changes ({bad}). Save or remove them before starting {item}.",
                               f"git -C {repo.quote(str(path))} status")
        repo.git("reset", "-q", cwd=path)
        (path / rel).with_suffix(".tmp").unlink(missing_ok=True)
        if carry and not carry_done and any(
            entry[3:] == "plans/roadmap.json" and entry[0] != "A" and entry[:2] != "??" for entry in dirty
        ):
            repo.run("git", "checkout", "--", "plans/roadmap.json", cwd=path)
    else:
        if path.exists():
            raise repo.Refused(f"Folder {path} already exists. Move or remove it before starting {item}.", "git worktree list")
        repo.git("worktree", "add", "-q", str(path), branch, cwd=top)
    return True, carry_done


def _started(top: Path, item: str, state: Item, tree: Path | None, pr: Item | None, full_run_failed: bool,
             owner_stops: dict[str, tuple[str, str]], slot_waits: dict[str, tuple[str, str]],
             title: Callable[[str], str], landed: Callable[[str], bool]) -> tuple[str, str]:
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
        return "Waiting", format_wait(*slot_waits[item])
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


def _next_action(lines: list[str]) -> list[str]:
    for line in lines:
        for prefix, action in (("task start", "start"), ("work", "build"), ("close", "check"),
                               ("merge", "merge"), ("land", "check and merge")):
            command = f"Next: forge {prefix} "
            if line.startswith(command):
                items = line.removeprefix(command).split("  #", 1)[0].split()
                if items and all(repo.ITEM.fullmatch(item) for item in items):
                    # Next only groups items into a land command when they are ready to merge.
                    if prefix == "land" and len(items) == 1:
                        action = "build"
                    return [f"Runner's next action: {action} {', '.join(items)}."]
    return []


def runner_advice(report: list[str], queue: list[Item] | None) -> list[str]:
    if not queue:
        return _next_action(report)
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
    return _next_action([line for _, line in sorted(candidates)])
