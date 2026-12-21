"""Shared file-queue ordering and overlap checks across approval, start, next, and dispatch."""
from __future__ import annotations

import heapq
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge.workflows import event_log, plan_records, repo_runtime as repo, task_records

WAIT_REFUSAL = ("{item} is waiting for {blocker} on {path}.", "forge close {blocker}")
_EXCLUDED_PREFIXES = (".factory/", "plans/")
_EXCLUDED_FILES = {".test_durations"}


@dataclass(frozen=True)
class QueueItem:
    item: str
    kind: str
    branch: str
    state: dict[str, Any]
    tree: Path | None
    refs: tuple[str, ...]
    registered_at: str
    after: tuple[str, ...]
    declared_scope: tuple[str, ...]
    actual_paths: tuple[str, ...]
    building: bool

    @property
    def has_changes(self) -> bool:
        return bool(self.actual_paths)

    @property
    def unknown_scope(self) -> bool:
        return self.kind == "fix" and not self.declared_scope and not self.has_changes

    @property
    def effective_scope(self) -> tuple[str, ...]:
        return self.actual_paths if self.has_changes else self.declared_scope


@dataclass(frozen=True)
class QueueWait:
    item: str
    blocker: str
    path: str
    unknown: bool
    message: str


def format_wait(item: str, blocker: str, path: str) -> str:
    return f"{item} is waiting for {blocker} on {path}."


def _norm(path: str) -> str:
    return path.replace("\\", "/")


def _excluded(path: str) -> bool:
    norm = _norm(path)
    return not norm or norm in _EXCLUDED_FILES or norm.startswith(_EXCLUDED_PREFIXES)


def shared_path(a: str, b: str, *, a_actual: bool = False, b_actual: bool = False) -> str | None:
    """Return the most specific shared path between two entries, or None when disjoint.

    Declared test directories keep the existing non-blocking behavior. When both items
    actually change the same test file, it counts as an overlap.
    """
    left_raw, right_raw = _norm(a), _norm(b)
    if left_raw == right_raw and left_raw in plan_records.COORDINATOR_GUIDES:
        return None
    if a_actual and b_actual:
        return left_raw if left_raw == right_raw else None
    if not plan_records._overlap(left_raw, right_raw):
        return None
    left, right = (re.split(r"[*?[]", entry, maxsplit=1)[0] for entry in (left_raw, right_raw))
    return left_raw if not left else right_raw if not right else max((left, right), key=len)


def overlap_between(left: QueueItem, right: QueueItem) -> tuple[str, ...]:
    found: list[str] = []
    for a in left.effective_scope:
        for b in right.effective_scope:
            if path := shared_path(a, b, a_actual=left.has_changes, b_actual=right.has_changes):
                found.append(path)
    return tuple(dict.fromkeys(found))


def _split_z(text: str) -> list[str]:
    return [entry for entry in text.split("\0") if entry]


def _diff_base(top: Path, main: str, ref: str, item: str, state: dict[str, Any]) -> str:
    """Return the base commit excluding inherited parent changes and carried story files."""
    base = str(state.get("base") or "")
    if (state.get("stacked_on") and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base)
            and repo.run("git", "cat-file", "-e", f"{base}^{{commit}}", cwd=top).returncode == 0
            and repo.run("git", "merge-base", "--is-ancestor", base, ref, cwd=top).returncode == 0
            and repo.run("git", "merge-base", "--is-ancestor", base, main, cwd=top).returncode != 0):
        return base
    # When a branch begins with a separate Start commit adding only the item's state record,
    # diffing from that commit excludes carried story docs, design files, and parent history.
    start_log = repo.run(
        "git", "log", "--reverse", "--diff-filter=A", "--format=%H", ref,
        "--", repo.state_path(item), cwd=top,
    )
    if start_log.returncode == 0 and (start_lines := start_log.stdout.splitlines()):
        start_commit = start_lines[0].strip()
        added = repo.run(
            "git", "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--no-renames",
            start_commit, cwd=top,
        )
        if added.returncode == 0 and all(_excluded(p) for p in _split_z(added.stdout)):
            return start_commit
    found = repo.run("git", "merge-base", main, ref, cwd=top)
    return found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else main


def _own_changed_paths(top: Path, main: str, item: str, refs: Sequence[str], tree: Path | None,
                       state: dict[str, Any]) -> tuple[str, ...]:
    """Collect an item's own changed paths across refs and worktree, excluding records and plans."""
    paths: set[str] = set()
    for ref in refs:
        base = _diff_base(top, main, ref, item, state)
        diff = repo.run("git", "diff", "--name-only", "--no-renames", "-z", base, ref, cwd=top)
        if diff.returncode == 0:
            paths.update(_split_z(diff.stdout))
    if tree is not None and tree.is_dir():
        for cmd in (
            ("git", "diff", "--cached", "--name-only", "--no-renames", "-z"),
            ("git", "diff", "--name-only", "--no-renames", "-z"),
            ("git", "ls-files", "--others", "--exclude-standard", "-z"),
        ):
            result = repo.run(*cmd, cwd=tree)
            if result.returncode == 0:
                paths.update(_split_z(result.stdout))
    return tuple(sorted(_norm(path) for path in paths if not _excluded(path)))


def refresh_refs(top: Path) -> None:
    """Fetch published refs before dispatch so remote-only branches are visible."""
    if repo.run("git", "remote", "get-url", "origin", cwd=top).returncode == 0:
        repo.run("git", "fetch", "-q", "origin", cwd=top)


def _registered_at(state: dict[str, Any], story_record: dict[str, Any] | None, kind: str) -> str:
    if kind == "task" and story_record:
        return str((story_record.get("approval") or {}).get("at") or "")
    steps = state.get("steps") or []
    for step in steps:
        if isinstance(step, dict) and step.get("step") == "start" and step.get("at"):
            return str(step["at"])
    return str(state.get("created_at") or "")


def _read_state_from_refs(top: Path, item: str, refs: Sequence[str], tree: Path | None) -> dict[str, Any]:
    if tree is not None and tree.is_dir():
        if state := repo.read_state(item, tree):
            return state
    rel = repo.state_path(item)
    for ref in refs:
        if raw := task_records.show(ref, rel, top):
            try:
                data = json.loads(raw)
                if isinstance(data, dict):
                    return data
            except ValueError:
                continue
    return {}


def _story_doc_and_state(top: Path, key: str, refs: Sequence[str],
                         tree: Path | None) -> tuple[str, dict[str, Any]]:
    doc_rel, state_rel = f"plans/{key}.md", repo.state_path(key)
    doc = ""
    raw_state = ""
    if tree is not None and tree.is_dir():
        plan_file = tree / doc_rel
        if plan_file.is_file():
            doc = plan_file.read_text(encoding="utf-8")
        story_file = tree / state_rel
        if story_file.is_file():
            raw_state = story_file.read_text(encoding="utf-8")
    if not doc:
        for ref in refs:
            if found := task_records.show(ref, doc_rel, top):
                doc = found
                break
    if not raw_state:
        for ref in refs:
            if found := task_records.show(ref, state_rel, top):
                raw_state = found
                break
    if not doc or not raw_state:
        try:
            source = plan_records.plan_ref(top, key)
        except Exception:
            source = ""
        if source:
            doc = doc or (task_records.show(source, doc_rel, top) or "")
            raw_state = raw_state or (task_records.show(source, state_rel, top) or "")
    try:
        parsed = json.loads(raw_state) if raw_state else {}
    except ValueError:
        parsed = {}
    return doc, parsed if isinstance(parsed, dict) else {}


def _task_declared_and_after(doc: str, key: str, part: str, main: str, top: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    rows = task_records.rows(task_records.sections(doc))
    row = rows.get(part) or {}
    scope = tuple(task_records.cell_list(row.get("Scope", "")))
    from forge.workflows import plan_scope

    after = tuple(dep for dep in plan_scope.after_parts(top, key, row, rows)
                  if not task_records._merged(main, dep, top))
    return scope, after


def _landed_states(top: Path, main: str) -> set[str]:
    """Return every state record path already on the default branch in one cached git call."""
    def read() -> set[str]:
        listed = repo.run(
            "git", "ls-tree", "-r", "--name-only", main, "--", ".factory/stories", ".factory/fixes",
            cwd=top,
        )
        return set(listed.stdout.splitlines()) if listed.returncode == 0 else set()

    return repo.command_fact(("file_queue landed states", main), top, read)


def collect_items(top: Path, main: str, *, include_refs: bool = True) -> list[QueueItem]:
    """Collect active, unmerged tasks and fixes from worktrees and local/remote refs."""
    landed = _landed_states(top, main)
    landed_task_branches = {
        f"task/{match[1]}-{match[2]}"
        for rel in landed
        if (match := re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", rel))
    }
    trees = plan_records.worktrees(top)
    grouped: dict[str, dict[str, Any]] = {}
    for branch, tree in trees.items():
        if branch.startswith(("task/", "fix/", "forge/")):
            item = task_records.branch_item(branch, tree)
            if item is not None:
                name, state = item
                if repo.state_path(name) in landed:
                    continue
                entry = grouped.setdefault(name, {"branch": branch, "refs": [], "tree": tree, "state": state})
                entry["tree"] = tree
                entry["refs"].append(f"refs/heads/{branch}")
    if include_refs:
        raw_refs = repo.run(
            "git", "for-each-ref", "--format=%(refname)",
            "refs/heads/task/", "refs/remotes/origin/task/",
            "refs/heads/fix/", "refs/remotes/origin/fix/",
            "refs/heads/forge/", "refs/remotes/origin/forge/",
            cwd=top,
        )
        for ref in raw_refs.stdout.splitlines():
            if ref.startswith("refs/heads/"):
                branch = ref.removeprefix("refs/heads/")
            elif ref.startswith("refs/remotes/origin/"):
                branch = ref.removeprefix("refs/remotes/origin/")
            else:
                continue
            kind = branch.split("/", 1)[0]
            if kind == "task":
                if branch in landed_task_branches and branch not in trees:
                    continue
                # Match exact task state files because both KEY and TASK may contain hyphens.
                listed = repo.run("git", "ls-tree", "-r", "--name-only", ref, "--", ".factory/stories", cwd=top)
                for rel in listed.stdout.splitlines():
                    match = re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", rel)
                    if match and f"task/{match[1]}-{match[2]}" == branch:
                        name = f"{match[1]}/{match[2]}"
                        if rel in landed:
                            continue
                        entry = grouped.setdefault(name, {"branch": branch, "refs": [], "tree": trees.get(branch)})
                        if ref not in entry["refs"]:
                            entry["refs"].append(ref)
            else:
                name = branch.split("/", 1)[1]
                if repo.state_path(name) in landed:
                    continue
                entry = grouped.setdefault(name, {"branch": branch, "refs": [], "tree": trees.get(branch)})
                if ref not in entry["refs"]:
                    entry["refs"].append(ref)

    items: list[QueueItem] = []
    for name, info in grouped.items():
        refs = tuple(dict.fromkeys(info["refs"]))
        tree = info["tree"]
        if repo.state_path(name) in landed:
            continue
        state = _read_state_from_refs(top, name, refs, tree)
        if state.get("status") in ("merged", "done", "dropped"):
            continue
        kind = "task" if "/" in name else "fix"
        if kind == "task":
            key, part = name.split("/", 1)
            if plan_records._dropped(key, top, None):
                continue
            doc, story_record = _story_doc_and_state(top, key, refs, tree)
            if not doc:
                declared, after = (), ()
            else:
                declared, after = _task_declared_and_after(doc, key, part, main, top)
            registered = _registered_at(state, story_record, "task")
        else:
            declared = tuple(_norm(path) for path in (state.get("scope") or ()))
            after = ()
            registered = _registered_at(state, None, "fix")
        actual = _own_changed_paths(top, main, name, refs, tree, state)
        building = state.get("status") in ("working", "fixing")
        items.append(QueueItem(
            item=name,
            kind=kind,
            branch=info["branch"],
            state=state,
            tree=tree,
            refs=refs,
            registered_at=registered,
            after=after,
            declared_scope=declared,
            actual_paths=actual,
            building=building,
        ))
    return items


def _priority_key(entry: QueueItem) -> tuple[int, tuple[int, float], str]:
    group = 0 if entry.building else 1 if entry.has_changes else 2
    parsed = event_log.when(entry.registered_at)
    ts = (0, parsed.timestamp()) if parsed is not None else (1, 0.0)
    return (group, ts, entry.item)


def order_items(items: Sequence[QueueItem]) -> list[QueueItem]:
    """Order by building, then has changes, then registered time and key, respecting After."""
    by_name = {entry.item: entry for entry in items}
    indegree = {entry.item: 0 for entry in items}
    dependents: dict[str, list[str]] = {entry.item: [] for entry in items}
    for entry in items:
        for dep in entry.after:
            if dep in by_name and dep != entry.item:
                indegree[entry.item] += 1
                dependents[dep].append(entry.item)

    heap: list[tuple[tuple[int, tuple[int, float], str], str]] = [
        (_priority_key(entry), entry.item) for entry in items if indegree[entry.item] == 0
    ]
    heapq.heapify(heap)
    ordered: list[QueueItem] = []
    seen: set[str] = set()
    while heap:
        _, name = heapq.heappop(heap)
        if name in seen:
            continue
        seen.add(name)
        ordered.append(by_name[name])
        for child in dependents[name]:
            indegree[child] -= 1
            if indegree[child] == 0:
                heapq.heappush(heap, (_priority_key(by_name[child]), child))
    if len(ordered) < len(items):
        rest = sorted((entry for entry in items if entry.item not in seen), key=_priority_key)
        ordered.extend(rest)
    return ordered


def _wait_against(target: QueueItem, earlier: Sequence[QueueItem]) -> QueueWait | None:
    for other in earlier:
        if other.item == target.item:
            continue
        if other.unknown_scope or target.unknown_scope:
            return QueueWait(
                item=target.item,
                blocker=other.item,
                path="unknown files",
                unknown=True,
                message=format_wait(target.item, other.item, "unknown files"),
            )
        shared = overlap_between(target, other)
        if shared:
            path = shared[0]
            return QueueWait(
                item=target.item,
                blocker=other.item,
                path=path,
                unknown=False,
                message=format_wait(target.item, other.item, path),
            )
    return None


def check_item(
    top: Path,
    target_item: str,
    *,
    target_scope: Sequence[str] | None = None,
    target_after: Sequence[str] = (),
    target_registered_at: str = "",
    target_kind: str | None = None,
    main: str | None = None,
    refresh: bool = False,
    items: Sequence[QueueItem] | None = None,
) -> QueueWait | None:
    """Return a QueueWait when target_item must wait behind higher-priority overlapping work."""
    if refresh:
        refresh_refs(top)
    ref = main or plan_records.landed_ref(top)
    all_items = list(items) if items is not None else collect_items(top, ref)
    existing = next((entry for entry in all_items if entry.item == target_item), None)
    if existing is None:
        kind = target_kind or ("task" if "/" in target_item else "fix")
        target = QueueItem(
            item=target_item,
            kind=kind,
            branch=(f"task/{target_item.replace('/', '-')}" if kind == "task" else f"fix/{target_item}"),
            state={},
            tree=None,
            refs=(),
            registered_at=target_registered_at,
            after=tuple(target_after),
            declared_scope=tuple(_norm(p) for p in (target_scope or ())),
            actual_paths=(),
            building=False,
        )
        all_items.append(target)
    else:
        target = existing
    ordered = order_items(all_items)
    idx = next((i for i, entry in enumerate(ordered) if entry.item == target.item), len(ordered))
    return _wait_against(target, ordered[:idx])


def effective_started_scopes(top: Path, main: str,
                             started: dict[str, list[str]]) -> tuple[dict[str, list[str]], dict[str, bool]]:
    """Replace declared scopes with actual changed paths for started items when available."""
    items = repo.command_fact(("file_queue items", main), top, lambda: collect_items(top, main))
    by_name = {entry.item: entry for entry in items}
    scopes: dict[str, list[str]] = {}
    actual_flags: dict[str, bool] = {}
    for name, declared in started.items():
        entry = by_name.get(name)
        if entry is not None and entry.has_changes:
            scopes[name] = list(entry.actual_paths)
            actual_flags[name] = True
        else:
            scopes[name] = list(declared)
            actual_flags[name] = False
    for entry in items:
        if entry.item in scopes or "/" in entry.item:
            continue
        if entry.has_changes:
            scopes[entry.item] = list(entry.actual_paths)
            actual_flags[entry.item] = True
        elif entry.declared_scope:
            scopes[entry.item] = list(entry.declared_scope)
            actual_flags[entry.item] = False
    return scopes, actual_flags


def record_wait(top: Path, wait: QueueWait) -> str:
    return repo.record_event(
        top, wait.item, "queue wait",
        blocker=wait.blocker, path=wait.path, unknown=wait.unknown,
    )


def check_dispatch(top: Path, item: str, *, refresh: bool = True) -> QueueWait | None:
    """Check whether item may start a build round right now, refreshing remote refs first."""
    return check_item(top, item, refresh=refresh)


def check_fix_start(top: Path, name: str) -> QueueWait | None:
    wait = check_item(top, name, refresh=False)
    if wait is not None:
        record_wait(top, wait)
    return wait


def check_story_approval(top: Path, key: str, doc: str) -> list[QueueWait]:
    """Evaluate every task of a newly approved story against the queue, recording any waits."""
    waits: list[QueueWait] = []
    main = plan_records.landed_ref(top)
    items = collect_items(top, main)
    rows = task_records.rows(task_records.sections(doc))
    story_state = repo.read_state(key, top) or {}
    approved_at = str((story_state.get("approval") or {}).get("at") or "")
    from forge.workflows import plan_scope

    for part, row in rows.items():
        name = f"{key}/{part}"
        scope = task_records.cell_list(row.get("Scope", ""))
        after = [dep for dep in plan_scope.after_parts(top, key, row, rows)
                 if not task_records._merged(main, dep, top)]
        wait = check_item(
            top, name,
            target_scope=scope,
            target_after=after,
            target_registered_at=approved_at,
            target_kind="task",
            main=main,
            items=items,
        )
        if wait is not None:
            record_wait(top, wait)
            waits.append(wait)
    return waits
