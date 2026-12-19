"""Shared unfinished-work list across the runner, next-step report, wait mode and board."""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from forge import repo
from forge.workflows import story, task

Item = dict[str, Any]
_PREFIXES = ("story/", "task/", "fix/", "forge/")
_ACTIVE_REMOTE = ("working", "reviewing", "waiting for checks")
_DEFAULT_OWNER_REASON = "Forge needs a decision or a check from you."
_DEFAULT_OWNER_STEP = "Run forge next for the next step."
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
    from forge.workflows import board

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
    from forge.workflows import board, board_facts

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
    from forge.git import transport
    from forge.workflows import board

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


@dataclass
class WorkItem:
    item: str
    kind: str  # "story", "task", "fix"
    branch: str
    tree: Path | None = None
    state: Item = field(default_factory=dict)
    remote_state: Item = field(default_factory=dict)
    pr: Item | None = None
    local_ref: bool = False
    remote_ref: bool = False
    unstarted_row: dict[str, str] | None = None
    stop: Item | None = None
    next_step: str = ""


def read_doc(path: Path, history: Item | None = None, key: str = "") -> str:
    """Read a local plan file without failing the whole repo on unreadable bytes or I/O errors."""
    try:
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise
        if history is not None and key:
            history.setdefault("plan_errors", {})[key] = exc
        return ""
    except UnicodeDecodeError as exc:
        if history is not None and key:
            history.setdefault("plan_errors", {})[key] = exc
        return ""


def read_plan(top: Path, key: str, history: Item | None = None) -> tuple[str, Exception | None]:
    """Read or merge one story plan, isolating per-story conflicts and unreadable files."""
    if history is not None and key in history.get("plan_errors", {}):
        return "", history["plan_errors"][key]
    try:
        return story._plan(top, key, history=history), None
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise
        if history is not None:
            history.setdefault("plan_errors", {})[key] = exc
        return "", exc
    except (repo.Refused, UnicodeDecodeError, subprocess.CalledProcessError) as exc:
        if history is not None:
            history.setdefault("plan_errors", {})[key] = exc
        return "", exc


def plan_blocker(exc: Exception) -> tuple[str, str]:
    """Plain-English queue state and action for an isolated story plan read/merge failure."""
    if isinstance(exc, repo.Refused) and "conflict" in str(exc).lower():
        return "Needs you", "Resolve the conflicting edits to the story plan."
    return "Needs you", "Fix the unreadable story plan."


def story_plans(top: Path, history: Item | None) -> dict[str, tuple[Path | None, Item, str]]:
    """Collect active story plans including local story branches without worktrees."""
    from forge.workflows import nextstep

    plans = nextstep._stories(top, history)
    story_refs = history["ref_states"] if history is not None else nextstep.branch_tips(top)
    for ref in story_refs:
        if ref.startswith("refs/heads/story/") and (key := ref.removeprefix("refs/heads/story/")) not in plans:
            state = story.state_of(top, key, story.plan_ref(top, key, history), history)
            if state.get("status") != "dropped":
                plans[key] = None, state, ""
    return plans


def _branch_items(branch: str) -> list[str]:
    kind, _, name = branch.partition("/")
    if kind == "task":
        names = [f"{name[:i]}/{name[i + 1:]}" for i, char in enumerate(name) if char == "-"]
        return [item for item in names if (match := repo.ITEM.fullmatch(item)) and match["task"]]
    match = repo.ITEM.fullmatch(name)
    if match and (kind == "story" and match["key"] and not match["task"]
                  or kind in ("fix", "forge") and match["fix"]):
        return [name]
    return []


def published_stop(pr: Item | None) -> Item | None:
    """Read a shared runner stop from an open same-repo Forge pull request."""
    from forge.workflows import runner_questions

    if not pr or pr.get("isCrossRepository") is True or not pr.get("headRefOid"):
        return None
    marker = runner_questions._MARKER.search(pr.get("body") or "")
    if not marker:
        return None
    try:
        record = json.loads(marker[1])
    except ValueError:
        return None
    if (not isinstance(record, dict) or record.get("head") != pr["headRefOid"]
            or not isinstance(record.get("kind"), str)
            or not isinstance(record.get("reason"), str)
            or not isinstance(record.get("next_step"), str)
            or not isinstance(record.get("recipient_login"), (str, type(None)))):
        return None
    q = record.get("question")
    question = None
    if isinstance(q, dict) and isinstance(q.get("text"), str) and isinstance(q.get("accepted"), bool):
        question = {"text": q["text"], "accepted": q["accepted"]}
    return {
        "head": record["head"],
        "kind": record["kind"],
        "reason": record["reason"],
        "next_step": record["next_step"],
        "recipient_login": record.get("recipient_login"),
        "question": question,
    }


def _next_line(step: str) -> str:
    step = step.strip()
    if not step:
        return "Next: forge next"
    return step if step.startswith("Next: ") else f"Next: {step}"


def _refs(top: Path, history: Item | None = None) -> tuple[set[str], set[str]]:
    local: set[str] = set()
    remote: set[str] = set()
    if history is not None and "ref_states" in history:
        for ref in history["ref_states"]:
            if ref.startswith("refs/heads/"):
                local.add(ref.removeprefix("refs/heads/"))
            elif ref.startswith("refs/remotes/origin/"):
                remote.add(ref.removeprefix("refs/remotes/origin/"))
        return local, remote
    patterns = [f"refs/heads/{p}" for p in _PREFIXES] + [f"refs/remotes/origin/{p}" for p in _PREFIXES]
    output = repo.run("git", "for-each-ref", "--format=%(refname)", *patterns, cwd=top).stdout
    for ref in output.splitlines():
        if ref.startswith("refs/heads/"):
            local.add(ref.removeprefix("refs/heads/"))
        elif ref.startswith("refs/remotes/origin/"):
            remote.add(ref.removeprefix("refs/remotes/origin/"))
    return local, remote


def _landed_inventory(top: Path, landed: str, history: Item | None = None) -> tuple[set[str], set[str], set[str], set[str]]:
    if history is not None and "ref_states" in history and landed in history["ref_states"]:
        paths = set(history["ref_states"][landed]) | set(history.get("omitted_fixes", ()))
    else:
        ls = repo.run("git", "ls-tree", "-r", "--name-only", landed, "--", ".factory", cwd=top)
        paths = set(ls.stdout.splitlines()) if ls.returncode == 0 else set()
    stories, tasks, fixes = set(), set(), set()
    for path in paths:
        if match := re.fullmatch(r"\.factory/stories/([^/]+)/story\.json", path):
            stories.add(match[1])
        elif match := re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", path):
            tasks.add(f"{match[1]}/{match[2]}")
        elif match := re.fullmatch(r"\.factory/fixes/([^/]+)\.json", path):
            fixes.add(match[1])
    return paths, stories, tasks, fixes


def _open_prs_by_branch(top: Path, prs: list[Item] | None) -> dict[str, Item]:
    from forge.workflows import board_facts

    rows = board_facts.cached_open_prs(top) if prs is None else prs
    return {
        pr["headRefName"]: pr
        for pr in rows
        if isinstance(pr, dict) and isinstance(pr.get("headRefName"), str)
        and pr["headRefName"].startswith(_PREFIXES)
        and pr.get("isCrossRepository") is not True
        and pr.get("state", "OPEN") == "OPEN"
    }


def _resolve_branch_item(top: Path, branch: str, tree: Path | None, local: set[str],
                         remote: set[str], pr: Item | None,
                         history: Item | None = None) -> tuple[str, Item, Item] | None:
    """Resolve (item, local_or_remote_state, remote_state) without hiding newer remote state."""
    ref_states = history.get("ref_states") if history is not None else None
    remote_item, remote_state = "", {}
    if branch in remote:
        remote_files = ref_states.get(f"refs/remotes/origin/{branch}") if ref_states is not None else None
        for candidate in _branch_items(branch):
            state = (remote_files.get(repo.state_path(candidate), {}) if remote_files is not None else
                     story.json_of(story.show(top, f"origin/{branch}", repo.state_path(candidate))))
            if state.get("branch") == branch:
                remote_item, remote_state = candidate, state
                break
    if tree is not None:
        entry = task.branch_item(branch, tree)
        if not entry:
            return None
        item, state = entry
        return item, state, (remote_state if remote_item == item else {})
    if branch in local:
        local_files = ref_states.get(f"refs/heads/{branch}") if ref_states is not None else None
        for candidate in _branch_items(branch):
            state = (local_files.get(repo.state_path(candidate), {}) if local_files is not None else
                     story.json_of(story.show(top, branch, repo.state_path(candidate))))
            if state.get("branch") == branch:
                return candidate, state, (remote_state if remote_item == candidate else {})
    if remote_item:
        return remote_item, remote_state, remote_state
    if pr is not None:
        candidates = _branch_items(branch)
        if len(candidates) == 1:
            return candidates[0], {}, {}
    return None


def _runner_data(top: Path) -> Item:
    from forge.workflows import stops

    return stops._read(repo._common_path(top) / "forge" / "runner.json")


def _remote_checkout_stop(item: str, kind: str) -> Item:
    if kind == "story":
        return {
            "kind": "remote",
            "reason": f"Plan {item} is on a remote branch with no local checkout or open pull request.",
            "next_step": f"forge read {item}",
            "recipient_login": None,
            "question": None,
        }
    return {
        "kind": "remote",
        "reason": f"{item} is on a remote branch with no local checkout or open pull request.",
        "next_step": f"forge work {item}",
        "recipient_login": None,
        "question": None,
    }


def unfinished(top: Path, *, prs: list[Item] | None = None,
               history: Item | None = None) -> tuple[dict[str, WorkItem], set[str]]:
    """Build the deduplicated unfinished-work list and active approved story keys.

    Reads local refs, remote-tracking refs, worktrees, runner records and the open PR snapshot
    without invoking gh, fetching, sending notices or changing state.
    """
    if history is None:
        with repo.command_cache(snapshot=True):
            landed = story.landed_ref(top)
            if repo.run("git", "rev-parse", "-q", "--verify", f"{landed}^{{commit}}", cwd=top).returncode == 0:
                return unfinished(top, prs=prs, history=eligibility_history(top))
    landed = history["landed"] if history is not None else story.landed_ref(top)
    trees = history["worktrees"] if history is not None and "worktrees" in history else story.worktrees(top)
    local_refs, remote_refs = _refs(top, history)
    _, landed_stories, landed_tasks, landed_fixes = _landed_inventory(top, landed, history)
    prs_by_branch = _open_prs_by_branch(top, prs)
    roadmap = {row["key"]: row.get("status") for row in repo.roadmap(top)}
    retired_stories = {k for k, status in roadmap.items() if status in ("dropped", "superseded")}
    data = _runner_data(top)
    runner_stops = data.get("runner_stops", {})
    manual_stops = set(data.get("stopped", []))

    story_keys = (set(story.stories_here(top)) | landed_stories
                  | {b.removeprefix("story/") for b in local_refs | remote_refs | prs_by_branch.keys()
                     if b.startswith("story/")})
    approved_stories: set[str] = set()
    unstarted_parts: dict[str, dict[str, str]] = {}
    items: dict[str, WorkItem] = {}

    for key in sorted(story_keys):
        if key in retired_stories or not story.KEY.fullmatch(key):
            continue
        landed_state = (history.get("stories", {}).get(key, {}) if history is not None
                        else story.state_of(top, key, landed))
        if landed_state.get("status") in ("done", "dropped"):
            continue
        branch = f"story/{key}"
        ref = story.plan_ref(top, key, history)
        record = (repo.read_state(key, trees[branch]) or {}
                  if ref == branch and branch in trees else story.state_of(top, key, ref, history))
        if record.get("status") in ("done", "dropped"):
            continue
        if story.completed(top, key, landed, history).get("status") == "done":
            continue
        approval = record.get("approval") or {}
        is_approved = bool(approval.get("hash") or record.get("status") == "approved")
        if is_approved:
            doc, _ = read_plan(top, key, history)
            if doc:
                approved_stories.add(key)
                for tid, row in task.rows(task.sections(doc)).items():
                    part = f"{key}/{tid}"
                    if part not in landed_tasks and repo.ITEM.fullmatch(part):
                        unstarted_parts[part] = row
        pr = prs_by_branch.get(branch)
        stop = _item_stop(key, runner_stops, manual_stops, pr)
        has_story_ref = branch in trees or branch in local_refs or branch in remote_refs or pr is not None
        if (not is_approved and has_story_ref) or pr is not None or stop is not None:
            if stop is None and branch not in trees and branch not in local_refs and branch in remote_refs and pr is None:
                stop = _remote_checkout_stop(key, "story")
            items[key] = WorkItem(
                item=key, kind="story", branch=branch, tree=trees.get(branch),
                state=record, pr=pr, local_ref=branch in local_refs,
                remote_ref=branch in remote_refs, stop=stop,
                next_step=stop["next_step"] if stop else "",
            )

    promoted: set[str] = set()
    candidate_branches = sorted(
        (b for b in trees.keys() | local_refs | remote_refs | prs_by_branch.keys()
         if b.startswith(("task/", "fix/", "forge/"))),
        key=lambda b: (b not in trees, b not in local_refs, b not in prs_by_branch, b),
    )
    resolved: list[tuple[str, str, Path | None, Item, Item, Item | None]] = []
    for branch in candidate_branches:
        tree = trees.get(branch)
        pr = prs_by_branch.get(branch)
        entry = _resolve_branch_item(top, branch, tree, local_refs, remote_refs, pr, history)
        if not entry:
            continue
        item, state, remote_state = entry
        if state.get("from_fix"):
            promoted.add(state["from_fix"])
        if remote_state.get("from_fix"):
            promoted.add(remote_state["from_fix"])
        resolved.append((item, branch, tree, state, remote_state, pr))

    for item, branch, tree, state, remote_state, pr in resolved:
        if item in items:
            continue
        if state.get("status") == "dropped" or (not tree and remote_state.get("status") == "dropped"):
            continue
        is_task = "/" in item
        if is_task:
            key = item.split("/", 1)[0]
            if (item in landed_tasks or key in retired_stories
                    or task._dropped(key, top, history) or task.part_removed(top, item, history=history)):
                continue
            unstarted_parts.pop(item, None)
        else:
            if item in landed_fixes or item in promoted:
                continue
        stop = _item_stop(item, runner_stops, manual_stops, pr)
        if (stop is None and tree is None and branch not in local_refs and branch in remote_refs
                and pr is None and (remote_state or state).get("status") not in _ACTIVE_REMOTE):
            stop = _remote_checkout_stop(item, "task" if is_task else "fix")
        step = stop["next_step"] if stop else (
            f"forge work {item}" if tree is None and (branch in remote_refs or pr is not None) else ""
        )
        items[item] = WorkItem(
            item=item, kind="task" if is_task else "fix", branch=branch, tree=tree,
            state=state, remote_state=remote_state, pr=pr, local_ref=branch in local_refs,
            remote_ref=branch in remote_refs, stop=stop, next_step=step,
        )

    for part, row in unstarted_parts.items():
        if part in items:
            continue
        key, tid = part.split("/", 1)
        branch = f"task/{key}-{tid}"
        stop = _item_stop(part, runner_stops, manual_stops, None)
        items[part] = WorkItem(
            item=part, kind="task", branch=branch, unstarted_row=row, stop=stop,
            next_step=stop["next_step"] if stop else f"forge task start {part}",
        )
    return items, approved_stories


def _item_stop(item: str, runner_stops: Item, manual_stops: set[str], pr: Item | None) -> Item | None:
    if item in runner_stops:
        return runner_stops[item]
    if item in manual_stops:
        return {"kind": "manual", "reason": "You stopped this item.",
                "next_step": f"Run forge land {item} when ready."}
    return published_stop(pr)


def runner_local_started(top: Path) -> list[tuple[str, str, Path | None, Item]]:
    """Started local task/fix items (with a worktree or local-only branch) for the runner."""
    from forge.workflows import upgrade

    items, _ = unfinished(top)
    found = []
    for entry in items.values():
        if entry.kind == "story" or entry.unstarted_row is not None:
            continue
        if entry.tree is None and not (entry.local_ref and not entry.remote_ref):
            continue
        if not entry.state:
            continue
        if entry.item.startswith(upgrade.PREFIX):
            release = entry.item.removeprefix(upgrade.PREFIX).replace("-", ".")
            if upgrade.made(entry.item, entry.state, release):
                continue
        found.append((entry.item, entry.branch, entry.tree, entry.state))
    return found


def runner_current_parts(top: Path) -> tuple[set[str], dict[str, dict[str, str]]]:
    """Approved stories and their unstarted parts for the runner."""
    items, approved = unfinished(top)
    pending = {entry.item: entry.unstarted_row for entry in items.values()
               if entry.unstarted_row is not None}
    return approved, pending


def wait_state(top: Path) -> tuple[bool, list[tuple[str, str, str]]]:
    """Offline wait-mode view from local refs, runner records and the cached open PR snapshot."""
    from forge.workflows import stops

    items, _ = unfinished(top)
    remote_stops: list[tuple[str, str, str]] = []
    for entry in items.values():
        if entry.pr is not None and (shared := published_stop(entry.pr)) is not None:
            question = shared.get("question")
            reason = question["text"] if question else shared["reason"]
            remote_stops.append((entry.item, reason, _next_line(shared["next_step"])))
            continue
        if entry.tree is not None or entry.unstarted_row is not None or entry.kind == "story":
            continue
        # Use remote-tracking state for teammate stops so a stale local branch never hides a newer stop.
        published = entry.remote_state if entry.remote_state else (entry.state if entry.pr is not None else {})
        if published or entry.pr is not None:
            if row := stops._remote_wait_stop(top, entry.item, {**published, "branch": entry.branch},
                                              entry.pr, remote_checkout=True):
                remote_stops.append(row)
                continue
        if (entry.stop and entry.stop.get("kind") == "remote"
                and (published or entry.state).get("status") not in _ACTIVE_REMOTE):
            remote_stops.append((entry.item, entry.stop["reason"], _next_line(entry.stop["next_step"])))
    return bool(items), remote_stops


def visible_stops(top: Path, branches: dict[str, str], prs: list[Item], *,
                  history: Item | None = None) -> dict[str, Item]:
    """All visible local, published and remote-checkout stops keyed by item, for the board."""
    from forge.workflows import runner_questions, stops

    data = _runner_data(top)
    local = data.get("runner_stops", {})
    found: dict[str, Item] = {}
    for item, reason, step in stops.open_list(top, data):
        if reason.startswith(f"{item} is ready; a human merges"):
            continue
        record = local.get(item)
        if record:
            concrete_reason = reason if record.get("reason") in ("", _DEFAULT_OWNER_REASON) else record["reason"]
            concrete_step = (step.removeprefix("Next: ")
                             if record.get("next_step") in ("", _DEFAULT_OWNER_STEP) else record["next_step"])
            entry = {
                "kind": record.get("kind", "owner"),
                "reason": concrete_reason,
                "next_step": concrete_step,
                "recipient_login": record.get("recipient_login"),
            }
            if record.get("question") and item not in data["stopped"]:
                entry["question"] = runner_questions.display(record)
            found[item] = entry
        else:
            found[item] = {
                "kind": "manual" if item in data["stopped"] else "owner",
                "reason": reason,
                "next_step": step.removeprefix("Next: "),
                "recipient_login": None,
            }
    for pr in prs:
        item = branches.get(pr.get("headRefName", ""))
        if not item or item in local or item in found:
            continue
        if shared := published_stop(pr):
            found[item] = shared
    items, _ = unfinished(top, prs=prs, history=history)
    for item, entry in items.items():
        if item in found or not entry.stop:
            continue
        if entry.stop.get("kind") == "remote" or (entry.pr is not None and published_stop(entry.pr)):
            found[item] = entry.stop
    return found
