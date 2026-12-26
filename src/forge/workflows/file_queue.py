"""Shared file-queue ordering and overlap checks across approval, start, next, and dispatch."""
from __future__ import annotations

import heapq
import json
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge.workflows import event_log, plan_records, repo_runtime as repo, task_records

WAIT_REFUSAL = ("{item} is waiting for {blocker} on {path}.", "forge close {blocker}")
REFRESH_REFUSAL = ("Forge could not refresh origin before starting {item}.",
                   "check your connection to origin, then retry forge work {item}")
_EXCLUDED_PREFIXES = (".factory/", "plans/")
_EXCLUDED_FILES = {".test_durations"}
_FIX_SLUG = re.compile(r"[a-z0-9][a-z0-9-]*")
_REF_CACHE_LOCK = threading.Lock()
_REF_CACHE: dict[Path, dict[str, Any]] = {}


def _read_text_or_none(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8") if path.is_file() else None
    except (OSError, UnicodeDecodeError):
        return None


def _file_sig(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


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
    def effective_scope(self) -> tuple[str, ...]:
        return self.actual_paths if self.has_changes else self.declared_scope


@dataclass(frozen=True)
class QueueWait:
    item: str
    blocker: str
    path: str
    message: str
    blocker_started: bool = True


def next_step(wait: QueueWait) -> str:
    if wait.blocker_started:
        return f"forge close {wait.blocker}"
    if "/" in wait.blocker:
        return f"forge task start {wait.blocker}"
    return "forge next"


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


def _ref_diff_paths(
    top: Path,
    main: str,
    ref: str,
    item: str,
    state: dict[str, Any],
    *,
    oid: str | None = None,
    kind: str | None = None,
    extra_bases_out: set[str] | None = None,
) -> tuple[str, ...]:
    """Collect committed changed paths on one ref, sharing the main...oid diff fact."""
    target = oid or ref
    # Share the exact command_fact key used by nextstep._overlaps for the same main...oid diff.
    def _diff_stdout() -> str:
        diff = repo.run(
            "git", "diff", "--name-only", "--no-renames", "-z", f"{main}...{target}", cwd=top
        )
        if diff.returncode != 0:
            diff = repo.run(
                "git", "diff", "--name-only", "--no-renames", "-z", main, target, cwd=top
            )
        return diff.stdout if diff.returncode == 0 else ""

    raw = repo.command_fact(("commits", "overlap files", target), top, _diff_stdout)
    ref_paths = {p for p in _split_z(raw) if not _excluded(p)}
    if not ref_paths:
        return ()
    item_kind = kind or ("task" if "/" in item else "fix")
    for base in _extra_diff_bases(top, main, target, item, state, kind=item_kind):
        if extra_bases_out is not None:
            extra_bases_out.add(base)
        extra = repo.run("git", "diff", "--name-only", "--no-renames", "-z", base, target, cwd=top)
        if extra.returncode == 0:
            ref_paths &= {p for p in _split_z(extra.stdout) if not _excluded(p)}
            if not ref_paths:
                return ()
    return tuple(sorted(_norm(path) for path in ref_paths))


def _extra_diff_bases(
    top: Path,
    main: str,
    ref: str,
    item: str,
    state: dict[str, Any],
    *,
    kind: str = "task",
) -> list[str]:
    """Return stacked and start-commit bases whose intersection excludes inherited/carried changes."""
    bases: list[str] = []
    base = str(state.get("base") or "")
    if (state.get("stacked_on") and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base)
            and repo.run("git", "cat-file", "-e", f"{base}^{{commit}}", cwd=top).returncode == 0
            and repo.run("git", "merge-base", "--is-ancestor", base, ref, cwd=top).returncode == 0
            and repo.run("git", "merge-base", "--is-ancestor", base, main, cwd=top).returncode != 0):
        bases.append(base)
    if kind != "task":
        return list(dict.fromkeys(bases))
    # When a task branch has a separate Start commit adding only the item's state record,
    # intersecting against that commit excludes carried story docs and design files.
    state_rel = repo.state_path(item)
    start_log = repo.run(
        "git", "log", "--full-diff", "--no-renames", "--format=%x00%H%x00", "--name-status", "-z",
        ref, "--", state_rel, cwd=top,
    )
    if start_log.returncode == 0 and start_log.stdout:
        tokens = [tok.lstrip("\r\n") for tok in start_log.stdout.split("\0")]
        tokens = [tok for tok in tokens if tok]
        # git log outputs newest-first; find the oldest commit that added state_rel
        # and inspect all paths changed in that commit, not just state_rel.
        added_commit: tuple[str, list[str]] | None = None
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tok):
                i += 1
                continue
            commit_hash = tok
            i += 1
            pairs: list[tuple[str, str]] = []
            while i + 1 < len(tokens) and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tokens[i]):
                pairs.append((tokens[i], tokens[i + 1]))
                i += 2
            if any(status == "A" and _norm(path) == state_rel for status, path in pairs):
                added_commit = (commit_hash, [path for _, path in pairs])
        if added_commit is not None:
            start_commit, changed_paths = added_commit
            if changed_paths and all(_excluded(p) for p in changed_paths):
                bases.append(start_commit)
    return list(dict.fromkeys(bases))


def _worktree_dirty_paths(tree: Path | None, *, history: dict[str, Any] | None = None) -> tuple[str, ...]:
    if tree is None or not tree.is_dir():
        return ()
    if history is not None and "worktree_status" in history and tree in history["worktree_status"]:
        cached = history["worktree_status"][tree]
        if cached is not None:
            return tuple(sorted(_norm(path) for path in cached if not _excluded(path)))
    result = repo.run(
        "git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=no",
        cwd=tree,
    )
    if result.returncode != 0:
        return ()
    paths: set[str] = set()
    entries = result.stdout.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        paths.add(entry[3:])
        if "R" in status or "C" in status:
            if i < len(entries) and entries[i]:
                paths.add(entries[i])
            i += 1
    return tuple(sorted(_norm(path) for path in paths if not _excluded(path)))


def _own_changed_paths(top: Path, main: str, item: str, refs: Sequence[str], tree: Path | None,
                       state: dict[str, Any]) -> tuple[str, ...]:
    """Collect an item's own changed paths across refs and worktree, excluding records and plans."""
    paths: set[str] = set()
    for ref in refs:
        paths.update(_ref_diff_paths(top, main, ref, item, state))
    paths.update(_worktree_dirty_paths(tree))
    return tuple(sorted(paths))


def refresh_refs(top: Path) -> str | None:
    """Fetch published refs before dispatch; return an error message when origin fails."""
    if repo.run("git", "remote", "get-url", "origin", cwd=top).returncode == 0:
        fetched = repo.run("git", "fetch", "-q", "origin", cwd=top)
        if fetched.returncode != 0:
            return (fetched.stderr or fetched.stdout).strip() or "git fetch origin failed"
    return None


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
        try:
            if state := repo.read_state(item, tree):
                return state
        except repo.Refused as exc:
            from forge.state import item_records
            if not item_records.is_conflict_refusal(exc):
                raise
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


def _story_doc_and_state(
    top: Path,
    key: str,
    refs: Sequence[str],
    tree: Path | None,
    *,
    history: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    doc_rel, state_rel = f"plans/{key}.md", repo.state_path(key)
    doc = ""
    raw_state = ""
    # Prefer the authoritative story ref so a stale copy in a task worktree cannot
    # keep reserving scope for a part removed from the current story plan.
    try:
        source = plan_records.plan_ref(top, key, history=history)
    except Exception:
        source = ""
    if source:
        if source == f"story/{key}":
            local_tree = plan_records.stories_here(top).get(key)
            if local_tree is not None and local_tree.is_dir():
                doc = _read_text_or_none(local_tree / doc_rel) or ""
                raw_state = _read_text_or_none(local_tree / state_rel) or ""
        doc = doc or (task_records.show(source, doc_rel, top) or "")
        raw_state = raw_state or (task_records.show(source, state_rel, top) or "")
    if tree is not None and tree.is_dir():
        if not doc:
            doc = _read_text_or_none(tree / doc_rel) or ""
        if not raw_state:
            raw_state = _read_text_or_none(tree / state_rel) or ""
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


def _landed_states(top: Path, main: str, *, history: dict[str, Any] | None = None) -> set[str]:
    """Return every state record path already on the default branch in one cached git call."""
    if history is not None and history.get("landed") == main and "states" in history:
        return set(history["states"])

    def read() -> set[str]:
        listed = repo.run(
            "git", "ls-tree", "-r", "--name-only", main, "--", ".factory/stories", ".factory/fixes",
            cwd=top,
        )
        return set(listed.stdout.splitlines()) if listed.returncode == 0 else set()

    return repo.command_fact(("file_queue landed states", main), top, read)


def _valid_item_state(kind: str, state: dict[str, Any]) -> bool:
    if not state or state.get("status") in ("merged", "done", "dropped"):
        return False
    if kind == "fix":
        return bool(state.get("kind") == "fix" or state.get("why") or state.get("status"))
    return True


def _withdrawn_parts(top: Path, *, ref_tips: tuple[tuple[str, str], ...] | None = None) -> set[str]:
    """Return task branch names (KEY-TASK) that were explicitly withdrawn locally."""
    if ref_tips is not None:
        return {
            parts[3]
            for ref, _oid in ref_tips
            if ref.startswith("refs/forge/withdrawn/")
            and len(parts := ref.split("/")) >= 5 and parts[3]
        }

    def read() -> set[str]:
        listed = repo.run("git", "for-each-ref", "--format=%(refname)", "refs/forge/withdrawn/", cwd=top)
        if listed.returncode != 0:
            return set()
        return {
            parts[3]
            for ref in listed.stdout.splitlines()
            if len(parts := ref.split("/")) >= 5 and parts[3]
        }

    return repo.command_fact(("file_queue withdrawn parts",), top, read)


def _approved_unstarted_items(
    top: Path,
    main: str,
    existing_names: set[str],
    landed: set[str],
    *,
    ref_tips: tuple[tuple[str, str], ...] | None = None,
    history: dict[str, Any] | None = None,
) -> list[QueueItem]:
    """Collect eligible unstarted parts of currently approved stories."""
    withdrawn = _withdrawn_parts(top, ref_tips=ref_tips)
    stories_local = plan_records.stories_here(top)
    branch_keys: set[str] = set(stories_local)
    if ref_tips is not None:
        for ref, _oid in ref_tips:
            if ref.startswith(("refs/heads/story/", "refs/remotes/origin/story/")):
                branch_keys.add(ref.split("/story/", 1)[1])
    else:
        raw_refs = repo.run(
            "git", "for-each-ref", "--format=%(refname)",
            "refs/heads/story/", "refs/remotes/origin/story/",
            cwd=top,
        )
        if raw_refs.returncode == 0:
            for ref in raw_refs.stdout.splitlines():
                branch_keys.add(ref.split("/story/", 1)[1])
    has_history = history is not None and history.get("landed") == main
    main_only_keys: list[str] = []
    if has_history and "stories" in history:
        for key in history["stories"]:
            if key not in branch_keys and plan_records.KEY.fullmatch(key):
                main_only_keys.append(key)
    else:
        listed = repo.run("git", "ls-tree", "--name-only", main, "--", "plans/", cwd=top)
        if listed.returncode == 0:
            for entry in listed.stdout.splitlines():
                if entry.startswith("plans/") and entry.endswith(".md"):
                    key = entry.removeprefix("plans/").removesuffix(".md")
                    if key not in branch_keys and plan_records.KEY.fullmatch(key):
                        main_only_keys.append(key)
    active_main_states: dict[str, dict[str, Any]] = {}
    finished_keys: set[str] = set()
    main_only_set = set(main_only_keys)
    if has_history and "states" in history:
        for key in sorted(main_only_set | branch_keys):
            if not plan_records.KEY.fullmatch(key):
                continue
            parsed = history["states"].get(repo.state_path(key))
            if not isinstance(parsed, dict):
                continue
            if parsed.get("status") in ("done", "dropped"):
                finished_keys.add(key)
            elif (key in main_only_set
                  and parsed.get("status") not in ("planning", "reading")
                  and (parsed.get("approval") or {}).get("hash")):
                active_main_states[key] = parsed
    else:
        specs = [f"{main}:{repo.state_path(key)}" for key in sorted(main_only_set | branch_keys)
                 if plan_records.KEY.fullmatch(key) and repo.state_path(key) in landed]
        if specs:
            for spec, raw in repo.blob_texts(top, specs).items():
                key = spec.split(":", 1)[1].split("/")[2]
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                if parsed.get("status") in ("done", "dropped"):
                    finished_keys.add(key)
                elif (key in main_only_set
                      and parsed.get("status") not in ("planning", "reading")
                      and (parsed.get("approval") or {}).get("hash")):
                    active_main_states[key] = parsed

    found: list[QueueItem] = []
    for key in sorted(k for k in ((branch_keys - finished_keys) | set(active_main_states))
                      if plan_records.KEY.fullmatch(k)):
        if plan_records._dropped(key, top, history if has_history else None):
            continue
        doc_rel, state_rel = f"plans/{key}.md", repo.state_path(key)
        if key in active_main_states:
            source = main
            story_record = active_main_states[key]
            doc = task_records.show(source, doc_rel, top) or ""
            notes = task_records.show(source, f"plans/{key}.read.md", top) or ""
            raw_state = json.dumps(story_record)
        else:
            source = plan_records.plan_ref(top, key, history=history if has_history else None)
            local_tree = stories_local.get(key) if source == f"story/{key}" else None
            if local_tree is not None and local_tree.is_dir():
                read_doc = _read_text_or_none(local_tree / doc_rel)
                raw_state_opt = _read_text_or_none(local_tree / state_rel)
                read_notes = _read_text_or_none(local_tree / f"plans/{key}.read.md")
                if read_doc is None and raw_state_opt is None:
                    continue
                doc = read_doc or ""
                raw_state = raw_state_opt or ""
                notes = read_notes or ""
                try:
                    parsed = json.loads(raw_state) if raw_state else {}
                except ValueError:
                    parsed = {}
                story_record = parsed if isinstance(parsed, dict) else {}
            else:
                doc = task_records.show(source, doc_rel, top) or ""
                raw_state = task_records.show(source, state_rel, top) or ""
                notes = task_records.show(source, f"plans/{key}.read.md", top) or ""
                try:
                    parsed = json.loads(raw_state) if raw_state else {}
                except ValueError:
                    parsed = {}
                story_record = parsed if isinstance(parsed, dict) else {}
        if not doc or not story_record:
            continue
        if story_record.get("status") in ("done", "dropped", "planning", "reading"):
            continue
        approval = story_record.get("approval") or {}
        approved_hash = approval.get("hash")
        if not approved_hash or approved_hash != task_records.approval_hash(doc):
            continue
        from forge.workflows import read_notes
        try:
            if read_notes.rounds(notes, raw_state):
                read_notes.gate(key, doc_rel, notes, repo.blob_hash(doc), doc, top)
        except repo.Refused:
            continue
        registered = str(approval.get("at") or "")
        rows = task_records.rows(task_records.sections(doc))
        for part, row in rows.items():
            name = f"{key}/{part}"
            if (not repo.ITEM.fullmatch(name) or name in existing_names
                    or repo.state_path(name) in landed or f"{key}-{part}" in withdrawn):
                continue
            declared, after = _task_declared_and_after(doc, key, part, main, top)
            found.append(QueueItem(
                item=name,
                kind="task",
                branch=f"task/{key}-{part}",
                state={},
                tree=None,
                refs=(),
                registered_at=registered,
                after=after,
                declared_scope=declared,
                actual_paths=(),
                building=False,
            ))
    return found


def _read_ref_tips(
    top: Path,
    main: str,
    *,
    history: dict[str, Any] | None = None,
) -> tuple[tuple[str, str], ...]:
    if history is not None and history.get("landed") == main and "tips" in history:
        pairs = list(history["tips"].items())
        if "withdrawn" in history:
            for ref in sorted(history["withdrawn"]):
                pairs.append((ref, ""))
        else:
            for part in sorted(_withdrawn_parts(top)):
                pairs.append((f"refs/forge/withdrawn/{part}/tip", ""))
        return tuple(pairs)
    main_ref = f"refs/remotes/{main}" if main.startswith("origin/") else f"refs/heads/{main}"
    listed = repo.run(
        "git", "for-each-ref", "--format=%(refname) %(objectname)",
        main_ref,
        "refs/heads/task/", "refs/remotes/origin/task/",
        "refs/heads/fix/", "refs/remotes/origin/fix/",
        "refs/heads/forge/", "refs/remotes/origin/forge/",
        "refs/heads/story/", "refs/remotes/origin/story/",
        "refs/forge/withdrawn/",
        cwd=top,
    )
    if listed.returncode != 0:
        return ()
    pairs: list[tuple[str, str]] = []
    for line in listed.stdout.splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2:
            pairs.append((parts[0], parts[1]))
    return tuple(pairs)


def _local_story_sig(stories_local: dict[str, Path]) -> tuple[Any, ...]:
    sig: list[Any] = []
    for key in sorted(stories_local):
        local_tree = stories_local[key]
        sig.append((
            key,
            str(local_tree),
            _file_sig(local_tree / f"plans/{key}.md"),
            _file_sig(local_tree / f"plans/{key}.read.md"),
            _file_sig(local_tree / repo.state_path(key)),
        ))
    return tuple(sig)


def _build_ref_snapshot(
    top: Path,
    main: str,
    ref_tips: tuple[tuple[str, str], ...],
    *,
    include_refs: bool,
    history: dict[str, Any] | None = None,
) -> dict[str, Any]:
    has_history = history is not None and history.get("landed") == main
    landed = _landed_states(top, main, history=history if has_history else None)
    ref_states = history.get("ref_states") if has_history else None
    oid_by_ref = dict(ref_tips)
    landed_task_branches = {
        f"task/{match[1]}-{match[2]}"
        for rel in landed
        if (match := re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", rel))
    }
    grouped: dict[str, dict[str, Any]] = {}
    if include_refs:
        for ref, _oid in ref_tips:
            if ref.startswith(("refs/heads/task/", "refs/heads/fix/", "refs/heads/forge/")):
                branch = ref.removeprefix("refs/heads/")
            elif ref.startswith(("refs/remotes/origin/task/", "refs/remotes/origin/fix/", "refs/remotes/origin/forge/")):
                branch = ref.removeprefix("refs/remotes/origin/")
            else:
                continue
            kind = branch.split("/", 1)[0]
            if kind == "task":
                if branch in landed_task_branches:
                    continue
                # Match exact task state files because both KEY and TASK may contain hyphens.
                if ref_states is not None and ref in ref_states:
                    rel_paths = ref_states[ref]
                else:
                    listed = repo.run("git", "ls-tree", "-r", "--name-only", ref, "--", ".factory/stories", cwd=top)
                    rel_paths = listed.stdout.splitlines()
                for rel in rel_paths:
                    match = re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", rel)
                    if match and f"task/{match[1]}-{match[2]}" == branch:
                        name = f"{match[1]}/{match[2]}"
                        if rel in landed:
                            continue
                        entry = grouped.setdefault(name, {"branch": branch, "refs": []})
                        if ref not in entry["refs"]:
                            entry["refs"].append(ref)
            else:
                name = branch.split("/", 1)[1]
                if not _FIX_SLUG.fullmatch(name) or repo.state_path(name) in landed:
                    continue
                entry = grouped.setdefault(name, {"branch": branch, "refs": []})
                if ref not in entry["refs"]:
                    entry["refs"].append(ref)

    ref_items: dict[str, dict[str, Any]] = {}
    for name, info in grouped.items():
        refs = tuple(dict.fromkeys(info["refs"]))
        if repo.state_path(name) in landed:
            continue
        state = _read_state_from_refs(top, name, refs, None)
        kind = "task" if "/" in name else "fix"
        if not _valid_item_state(kind, state):
            continue
        if kind == "task":
            key, part = name.split("/", 1)
            if plan_records._dropped(key, top, history if has_history else None):
                continue
            doc, story_record = _story_doc_and_state(
                top, key, refs, None, history=history if has_history else None,
            )
            if not doc:
                declared, after = (), ()
            else:
                if part not in task_records.rows(task_records.sections(doc)):
                    continue
                declared, after = _task_declared_and_after(doc, key, part, main, top)
            registered = _registered_at(state, story_record, "task")
        else:
            declared = tuple(_norm(path) for path in (state.get("scope") or ()))
            after = ()
            registered = _registered_at(state, None, "fix")
        ref_paths: set[str] = set()
        seen_oids: set[str] = set()
        seen_bases: set[str] = set()
        for ref in refs:
            oid = oid_by_ref.get(ref) or ref
            if oid in seen_oids or oid in seen_bases:
                continue
            seen_oids.add(oid)
            ref_paths.update(_ref_diff_paths(
                top, main, ref, name, state,
                oid=oid_by_ref.get(ref), kind=kind, extra_bases_out=seen_bases,
            ))
        ref_items[name] = {
            "branch": info["branch"],
            "refs": refs,
            "kind": kind,
            "state": state,
            "registered_at": registered,
            "after": after,
            "declared_scope": declared,
            "ref_paths": tuple(sorted(ref_paths)),
        }
    unstarted = (
        _approved_unstarted_items(
            top, main, set(ref_items), landed,
            ref_tips=ref_tips, history=history if has_history else None,
        )
        if include_refs else []
    )
    return {
        "landed": landed,
        "ref_items": ref_items,
        "unstarted": unstarted,
    }


def collect_items(top: Path, main: str, *, include_refs: bool = True) -> list[QueueItem]:
    """Collect active, unmerged tasks and fixes from worktrees, local/remote refs, and approved stories."""
    history = repo.transport.history_snapshot(top)
    has_history = history is not None and history.get("landed") == main
    ref_tips = _read_ref_tips(top, main, history=history if has_history else None) if include_refs else ()
    stories_local = plan_records.stories_here(top) if include_refs else {}
    common = repo._common_path(top)
    cache_key = (main, include_refs, ref_tips, _local_story_sig(stories_local))
    snapshot: dict[str, Any] | None = None
    if include_refs:
        with _REF_CACHE_LOCK:
            cached = _REF_CACHE.get(common)
            if cached is not None and cached.get("key") == cache_key:
                snapshot = cached["data"]
    if snapshot is None:
        snapshot = _build_ref_snapshot(
            top, main, ref_tips,
            include_refs=include_refs, history=history if has_history else None,
        )
        if include_refs:
            with _REF_CACHE_LOCK:
                _REF_CACHE[common] = {"key": cache_key, "data": snapshot}

    landed: set[str] = snapshot["landed"]
    ref_items: dict[str, dict[str, Any]] = snapshot["ref_items"]
    trees = plan_records.worktrees(top)
    local_by_name: dict[str, tuple[str, Path, dict[str, Any]]] = {}
    for branch, tree in trees.items():
        if branch.startswith(("task/", "fix/", "forge/")):
            try:
                item = task_records.branch_item(branch, tree)
            except repo.Refused as exc:
                from forge.state import item_records
                if not item_records.is_conflict_refusal(exc):
                    raise
                continue
            if item is not None:
                name, state = item
                if "/" not in name and not _FIX_SLUG.fullmatch(name):
                    continue
                if repo.state_path(name) in landed:
                    continue
                local_by_name[name] = (branch, tree, state)

    items: list[QueueItem] = []
    seen_names: set[str] = set()
    for name in dict.fromkeys([*local_by_name, *ref_items]):
        if repo.state_path(name) in landed:
            continue
        base = ref_items.get(name)
        local = local_by_name.get(name)
        tree = local[1] if local is not None else None
        if local is not None:
            branch = local[0]
            refs = tuple(dict.fromkeys([f"refs/heads/{branch}", *(base["refs"] if base is not None else ())]))
            state = local[2]
        else:
            assert base is not None
            branch = base["branch"]
            refs = base["refs"]
            state = base["state"]
        kind = "task" if "/" in name else "fix"
        if not _valid_item_state(kind, state):
            continue
        if kind == "task":
            key, part = name.split("/", 1)
            if base is not None:
                declared, after, registered = base["declared_scope"], base["after"], base["registered_at"]
            else:
                if plan_records._dropped(key, top, history if has_history else None):
                    continue
                doc, story_record = _story_doc_and_state(
                    top, key, refs, tree, history=history if has_history else None,
                )
                if not doc:
                    declared, after = (), ()
                else:
                    if part not in task_records.rows(task_records.sections(doc)):
                        continue
                    declared, after = _task_declared_and_after(doc, key, part, main, top)
                registered = _registered_at(state, story_record, "task")
        else:
            declared = tuple(_norm(path) for path in (state.get("scope") or ()))
            after = ()
            registered = _registered_at(state, None, "fix")
        dirty = _worktree_dirty_paths(tree, history=history if has_history else None)
        ref_paths = base["ref_paths"] if base is not None else ()
        actual = tuple(sorted({*ref_paths, *dirty}))
        building = state.get("status") in ("working", "fixing")
        seen_names.add(name)
        items.append(QueueItem(
            item=name,
            kind=kind,
            branch=branch,
            state=state,
            tree=tree,
            refs=refs,
            registered_at=registered,
            after=after,
            declared_scope=declared,
            actual_paths=actual,
            building=building,
        ))
    if include_refs:
        for entry in snapshot["unstarted"]:
            if entry.item not in seen_names:
                items.append(entry)
    return items


def _saved_rank(top: Path) -> dict[str, int]:
    from forge.workflows import lane_state

    return {key: index for index, key in enumerate(lane_state._saved(top))}


def _priority_key(
    entry: QueueItem,
    saved_rank: dict[str, int] | None = None,
) -> tuple[int, tuple[int, int], tuple[int, float], str]:
    group = 0 if entry.building else 1 if entry.has_changes else 2
    rank = (0, saved_rank[entry.item]) if saved_rank and entry.item in saved_rank else (1, 0)
    parsed = event_log.when(entry.registered_at)
    ts = (0, parsed.timestamp()) if parsed is not None else (1, 0.0)
    return (group, rank, ts, entry.item)


def order_items(
    items: Sequence[QueueItem],
    *,
    saved_rank: dict[str, int] | None = None,
) -> list[QueueItem]:
    """Order by building, has changes, saved queue move order, then registered time and key, respecting After."""
    by_name = {entry.item: entry for entry in items}
    indegree = {entry.item: 0 for entry in items}
    dependents: dict[str, list[str]] = {entry.item: [] for entry in items}
    for entry in items:
        for dep in entry.after:
            if dep in by_name and dep != entry.item:
                indegree[entry.item] += 1
                dependents[dep].append(entry.item)

    heap: list[tuple[tuple[int, tuple[int, int], tuple[int, float], str], str]] = [
        (_priority_key(entry, saved_rank), entry.item) for entry in items if indegree[entry.item] == 0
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
                heapq.heappush(heap, (_priority_key(by_name[child], saved_rank), child))
    if len(ordered) < len(items):
        rest = sorted((entry for entry in items if entry.item not in seen),
                      key=lambda entry: _priority_key(entry, saved_rank))
        ordered.extend(rest)
    return ordered


def _valid_stacked_parent(top: Path, main: str, target: QueueItem,
                          earlier: Sequence[QueueItem]) -> str | None:
    """Return target's validated saved same-story stacked parent, or None."""
    if target.kind != "task":
        return None
    parent = str(target.state.get("stacked_on") or "")
    if not parent or parent.partition("/")[0] != target.item.partition("/")[0] or parent not in target.after:
        return None
    base = str(target.state.get("base") or "")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base):
        return None
    if repo.run("git", "cat-file", "-e", f"{base}^{{commit}}", cwd=top).returncode != 0:
        return None
    if repo.run("git", "merge-base", "--is-ancestor", base, main, cwd=top).returncode == 0:
        return None
    target_commits = list(target.refs)
    if target.tree is not None and target.tree.is_dir():
        target_commits.append("HEAD")
    in_target = any(
        repo.run(
            "git", "merge-base", "--is-ancestor", base, ref,
            cwd=(target.tree if ref == "HEAD" and target.tree is not None else top),
        ).returncode == 0
        for ref in target_commits
    )
    if not in_target:
        return None
    parent_entry = next((entry for entry in earlier if entry.item == parent), None)
    if parent_entry is None:
        return None
    if parent_entry.refs and not any(
        repo.run("git", "merge-base", "--is-ancestor", base, pref, cwd=top).returncode == 0
        for pref in parent_entry.refs
    ):
        return None
    return parent


def _wait_against(target: QueueItem, earlier: Sequence[QueueItem], *,
                  stacked_parent: str | None = None) -> QueueWait | None:
    for other in earlier:
        if other.item == target.item or (stacked_parent and other.item == stacked_parent):
            continue
        shared = overlap_between(target, other)
        if shared:
            path = shared[0]
            return QueueWait(
                item=target.item,
                blocker=other.item,
                path=path,
                message=format_wait(target.item, other.item, path),
                blocker_started=bool(other.tree or other.refs or other.state),
            )
    return None


def _raise_refresh_failure(item: str, error: str) -> None:
    raise repo.Refused(
        f"Forge could not refresh origin before starting {item}: {error}",
        f"check your connection to origin, then retry forge work {item}",
        entry=REFRESH_REFUSAL,
    )


def _is_main_red_repair(item: QueueItem) -> bool:
    from forge.workflows import mainred

    return item.kind == "fix" and str(item.state.get("why") or "").startswith(mainred.WHY)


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
    stacked_parent: str | None = None,
) -> QueueWait | None:
    """Return a QueueWait when target_item must wait behind higher-priority overlapping work."""
    if refresh:
        if err := refresh_refs(top):
            _raise_refresh_failure(target_item, err)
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
    if _is_main_red_repair(target):
        return None
    ordered = order_items(all_items, saved_rank=_saved_rank(top))
    idx = next((i for i, entry in enumerate(ordered) if entry.item == target.item), len(ordered))
    earlier = ordered[:idx]
    allowed_parent = (stacked_parent if stacked_parent is not None
                      else _valid_stacked_parent(top, ref, target, earlier))
    return _wait_against(target, earlier, stacked_parent=allowed_parent)


def record_wait(top: Path, wait: QueueWait) -> str:
    return repo.record_event(
        top, wait.item, "queue wait",
        blocker=wait.blocker, path=wait.path,
    )


def check_dispatch(top: Path, item: str, *, refresh: bool = True) -> QueueWait | None:
    """Check whether item may start a build round right now, refreshing remote refs first."""
    if refresh:
        if err := refresh_refs(top):
            _raise_refresh_failure(item, err)
    return check_item(top, item, refresh=False)


def check_fix_start(top: Path, name: str) -> QueueWait | None:
    wait = check_item(top, name, refresh=False)
    if wait is not None:
        record_wait(top, wait)
    return wait


def check_story_approval(top: Path, key: str, doc: str) -> list[QueueWait]:
    """Evaluate every task of a newly approved story against the queue, recording any waits."""
    waits: list[QueueWait] = []
    main = plan_records.landed_ref(top)
    landed = _landed_states(top, main)
    existing_items = collect_items(top, main)
    rows = task_records.rows(task_records.sections(doc))
    story_state = repo.read_state(key, top) or {}
    approved_at = str((story_state.get("approval") or {}).get("at") or "")
    from forge.workflows import plan_scope

    # Keep any started sibling items intact; replace or add all unstarted rows from the approved plan
    # so sibling rows participate together in the shared ordering.
    by_name = {entry.item: entry for entry in existing_items}
    pending_names: list[str] = []
    for part, row in rows.items():
        name = f"{key}/{part}"
        if repo.state_path(name) in landed:
            continue
        existing = by_name.get(name)
        if existing is not None and (existing.refs or existing.tree is not None):
            continue
        scope = tuple(_norm(p) for p in task_records.cell_list(row.get("Scope", "")))
        after = tuple(dep for dep in plan_scope.after_parts(top, key, row, rows)
                      if not task_records._merged(main, dep, top))
        by_name[name] = QueueItem(
            item=name,
            kind="task",
            branch=f"task/{key}-{part}",
            state={},
            tree=None,
            refs=(),
            registered_at=approved_at,
            after=after,
            declared_scope=scope,
            actual_paths=(),
            building=False,
        )
        pending_names.append(name)

    items = list(by_name.values())
    for name in pending_names:
        wait = check_item(top, name, main=main, items=items)
        if wait is not None:
            record_wait(top, wait)
            waits.append(wait)
    return waits
