"""Shared unfinished-work list across the runner, next-step report, wait mode and board."""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.git.item_records import branch_item as _branch_item
from forge.state.item_records import rows as _rows, sections as _sections
from forge.workflows import status_facts
from forge.workflows import plan_records as story

Item = dict[str, Any]
_PREFIXES = ("story/", "task/", "fix/", "forge/")
STATE_PATHS = (".factory/stories", ".factory/fixes")
STATE = re.compile(r"\.factory/(?:stories/(?P<key>[A-Z][A-Z0-9-]*)/(?:story|tasks/(?P<task>[A-Z0-9][A-Z0-9-]*))"
                   r"|fixes/(?P<fix>[a-z0-9][a-z0-9-]*))\.json")
_when = status_facts.parsed_when
active_runs = status_facts.active_runs
_ACTIVE_REMOTE = ("working", "reviewing", "waiting for checks")
_DEFAULT_OWNER_REASON = "Forge needs a decision or a check from you."
_DEFAULT_OWNER_STEP = "Run forge next for the next step."

_GIT_CACHE_LOCK = RLock()
_GIT_CACHE: dict[Path, Item] = {}


def merge_dates(top: Path, landed: str) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]]]:
    """Keep the newest addition for the queue's age and the first for release membership."""
    log = repo.git("log", "--first-parent", "--diff-filter=A", "--no-renames",
                   "--format=%x00%H %cI%x00", "--name-only", landed, "--", *STATE_PATHS,
                   cwd=top).split("\0")[1:]
    newest, first = {}, {}
    for header, paths in zip(log[::2], log[1::2]):
        commit, date = header.split()
        for path in paths.splitlines():
            if path.endswith(".json"):
                newest.setdefault(path, (commit, date))
                first[path] = (commit, date)
    return newest, first


def task_outcomes(top: Path, landed: str, newest: dict[str, tuple[str, str]]) -> dict[str, str]:
    """Retain only outcome lines; older commits put them before the final Git trailer block."""
    tasks = {path: commit for path, (commit, _) in newest.items() if "/tasks/" in path}
    if not tasks:
        return {}
    outcomes: dict[str, list[str]] = {commit: [] for commit in tasks.values()}
    command = [shutil.which("git") or "git", "log", "--first-parent", "--diff-filter=A",
               "--no-renames", "--grep=^Forge-story-done: ", "--format=%x00%H%n%B",
               landed, "--", STATE_PATHS[0]]
    with subprocess.Popen(command, cwd=top, stdout=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace") as result:
        assert result.stdout is not None
        lines = None
        for line in result.stdout:
            if line.startswith("\0"):
                lines = outcomes.get(line[1:].strip())
            elif lines is not None and line.startswith("Forge-story-done: "):
                lines.append(line)
        if result.wait():
            raise subprocess.CalledProcessError(result.returncode, command)
    return {path: "".join(outcomes[commit]) for path, commit in tasks.items()}


def _parse_status_paths(output: str) -> tuple[str, ...]:
    paths: set[str] = set()
    entries = output.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status = entry[:2]
        paths.add(entry[3:])
        if ("R" in status or "C" in status) and i < len(entries) and entries[i]:
            paths.add(entries[i])
            i += 1
    return tuple(sorted(paths))


def worktree_status_paths(path: Path) -> tuple[str, ...] | None:
    """Return changed and untracked paths in `path`, or None if the worktree vanished mid-scan."""
    try:
        result = repo.run("git", "status", "--porcelain=v1", "-z", "--untracked-files=all", "--ignored=no", cwd=path)
        result.check_returncode()
        return _parse_status_paths(result.stdout)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (subprocess.CalledProcessError, repo.Refused):
        if not (path / ".git").exists():
            return None
        raise


def worktree_changed_files(path: Path) -> set[str] | None:
    """Return `.factory` paths changed in `path`, or None if the worktree vanished mid-scan."""
    found = worktree_status_paths(path)
    return None if found is None else {p for p in found if p == ".factory" or p.startswith(".factory/")}


def _blob_texts(top: Path, specs: list[str], *, follow_notes: bool = False) -> dict[str, str]:
    """Read objects and their older notes through the command's shared Git reader."""
    from forge.workflows import read_notes

    pending, seen, texts = list(dict.fromkeys(specs)), set(specs), {}
    while pending:
        found = repo.blob_texts(top, pending)
        texts.update(found)
        pending = []
        if follow_notes:
            for text in found.values():
                previous = read_notes._record(text)[0].get("notes_seen")
                if not previous or previous in seen:
                    continue
                seen.add(previous)
                pending.append(previous)
    return texts


def invalidate_git_cache(top: Path) -> None:
    """Drop cached Git state snapshots for `top`'s shared repository."""
    common = repo._common_path(top)
    with _GIT_CACHE_LOCK:
        _GIT_CACHE.pop(common, None)


def read_ref_snapshot(top: Path, landed: str, refs: dict[str, str], tips: dict[str, str],
                      omitted: set[str]) -> Item:
    """Reuse bulk ref/tree/blob reads while relevant refs are unchanged; keep only the latest per repo."""
    from forge.workflows import read_notes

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
                if rel not in omitted and (STATE.fullmatch(rel) or rel == "forge.toml"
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
    texts = _blob_texts(top, list(dict.fromkeys(blob for files in snapshots.values() for blob in files.values())))
    blobs = {blob: repo.without_size_stop(story.json_of(text)) for blob, text in texts.items()}
    state_files = {tree_oid: {rel: blob for rel, blob in sorted(files.items()) if STATE.fullmatch(rel)}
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
                              for h in map(read_notes._record(text)[0].get,  # pyright: ignore[reportPrivateUsage] -- shared plan-read frontmatter parser
                                           ("read_hash", "notes_seen")) if h))
    past_notes = _blob_texts(top, seen, follow_notes=True)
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


def _copies(top: Path, landed: str, history: Item | None = None) -> list[tuple[str, Item, Path | str]]:
    """Every copy of every state file as (path, state, where): local worktrees first (the freshest,
    so they win a tie), then Forge's branches on the remote, then the default branch."""
    found: list[tuple[str, Item, Path | str]] = []
    omitted = history.get("omitted_fixes", set()) if history is not None else set()
    try:
        trees = story.worktrees(top)
        parsed: dict[str, Item] = {}  # most copies match; a shared state is never changed in place
        landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
        head_patterns = (tuple(f"refs/heads/{prefix}" for prefix in _PREFIXES) if history is not None
                         else tuple(f"refs/heads/{branch}" for branch in trees if branch.startswith(_PREFIXES)))
        listing = repo.git("for-each-ref", "--format=%(refname) %(tree) %(objectname)",
                           *(f"refs/remotes/origin/{prefix}" for prefix in _PREFIXES),
                           *head_patterns, "refs/forge/withdrawn/", landed_ref, cwd=top)
        entries = [line.split() for line in listing.splitlines()]
        withdrawn = {parts[0] for parts in entries if parts[0].startswith("refs/forge/withdrawn/")}
        branch_entries = [parts for parts in entries if not parts[0].startswith("refs/forge/withdrawn/")]
        refs = {parts[0]: parts[1] for parts in branch_entries}
        tips = {parts[0]: parts[2] for parts in branch_entries}
        refs[landed] = refs.pop(landed_ref)
        snap = read_ref_snapshot(top, landed, refs, tips, omitted)
    except Exception:
        invalidate_git_cache(top)
        raise
    blobs, state_files = snap["blobs"], snap["state_files"]
    # Bulk Git supplies clean state; changed and untracked state still needs fresh disk reads.
    work = [(branch, path) for branch, path in trees.items() if branch.startswith(_PREFIXES)]
    if work:
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = dict(zip((path for _, path in work), pool.map(worktree_status_paths, (path for _, path in work))))
        changes = {
            path: None if found is None else {p for p in found if p == ".factory" or p.startswith(".factory/")}
            for path, found in statuses.items()
        }
    else:
        statuses, changes = {}, {}
    for branch, path in work:
        saved = state_files.get(refs.get(f"refs/heads/{branch}"), {})
        changed = changes[path]
        if changed is None:
            continue
        paths = (f"{prefix}/{name}"
                 for kind in ("stories", "fixes")
                 for folder, _, names in os.walk(path / ".factory" / kind)
                 for prefix in (os.path.relpath(folder, path).replace(os.sep, "/"),)
                 for name in names if name.endswith(".json"))
        for rel in sorted(paths):
            if rel not in omitted and STATE.fullmatch(rel):
                if rel in saved and rel not in changed:
                    state = blobs[saved[rel]]
                else:
                    try: text = (path / rel).read_text(encoding="utf-8")
                    except FileNotFoundError: continue
                    if text not in parsed:
                        parsed[text] = repo.without_size_stop(story.json_of(text))
                    state = parsed[text]
                found.append((rel, state, path))
    found.extend(snap["ref_copies"])
    if history is not None:
        history["tips"] = snap["tips"]
        history["withdrawn"] = withdrawn
        history["worktree_status"] = statuses
        history["worktrees"] = {b: p for b, p in trees.items() if changes.get(p, set()) is not None}
        history["ref_states"] = snap["ref_states"]
        history["docs"] = snap["docs"]
        history["doc_refs"] = snap["doc_refs"]
        history["texts"] = snap["texts"]
        history["state_files"] = snap["state_files"]
        history["ref_trees"] = snap["ref_trees"]
        history["tip_trees"] = snap["tip_trees"]
        history["past notes"] = snap["past_notes"]
        repo.transport.seed_history(top, history)
    return found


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
        newest, first = merge_dates(top, landed)
        dates = {rel: at.isoformat() for rel, (_, date) in newest.items()
                 if STATE.fullmatch(rel) and (at := _when(date)) is not None}
        messages = task_outcomes(top, landed, newest)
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


def review_ref(top: Path, branch: str, pr: dict[str, Any] | None = None, *, fetch: bool = True) -> str:
    """The commit an item's review history and readiness are read at: the pull request's head
    (GitHub's head, else origin's branch), unless the local branch contains it. Read once per
    command, like the commit log: a fetch, merge, switch or checkout forgets it."""
    return repo.command_fact(("commits", "review ref", branch, (pr or {}).get("headRefOid"), fetch), top,
                             lambda: _review_ref(top, branch, pr, fetch=fetch))


def _review_ref(top: Path, branch: str, pr: dict[str, Any] | None, *, fetch: bool = True) -> str:
    local = status_facts._commit(top, f"refs/heads/{branch}")
    head = (pr or {}).get("headRefOid") or status_facts._commit(top, f"refs/remotes/origin/{branch}")
    if fetch and re.fullmatch(r"[0-9a-f]{40}", head) and not status_facts._commit(top, head):  # pushed since the last fetch: fetch just it
        repo.run("git", "fetch", "-q", "origin", head, cwd=top)
    remote = status_facts._commit(top, f"refs/remotes/origin/{branch}") if branch.startswith(("fix/", "task/")) else ""
    # A cached pull request can precede a choice or other state already fetched from its branch.
    if remote and remote != head and (not head or repo.run(
            "git", "merge-base", "--is-ancestor", head, remote, cwd=top).returncode == 0):
        head = remote
    if local and (not head or local == head or repo.run(
            "git", "merge-base", "--is-ancestor", head, local, cwd=top).returncode == 0):
        return local
    return head


def wait_records(top: Path, item: str, body: str = "") -> list[dict[str, Any]]:
    """The item's waits on a person, oldest first, from this machine's log and its pull request's
    record together, each marked `open` while nothing has ended it."""
    from forge.workflows import time_records

    return status_facts.wait_records(top, item, time_records.from_body(body).get("events", ()) if body else ())


def person_waits(top: Path, item: str, state: dict[str, Any], stage: str, pr: dict[str, Any] | None = None,
                 blocker: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """What the item waits on a person for, each {reason, since, detail}."""
    from forge.workflows import time_records

    body = (pr or {}).get("body") or ""
    pr_events = time_records.from_body(body).get("events", ()) if body else ()
    return status_facts.person_waits(top, item, state, stage,
                                     pr_open=bool(pr and pr.get("state", "OPEN") == "OPEN"),
                                     pr_events=pr_events, blocker=blocker)


def _item_readiness(item: str, state: dict[str, Any], top: Path,
                    checks: str = "unknown", runs: list[dict[str, Any]] | None = None,
                    pr: dict[str, Any] | None = None, *, fetch: bool = True
                    ) -> tuple[str | None, dict[str, Any]]:
    """Report current blockers before honoring a matching close receipt."""
    from forge.workflows import review_records as review, time_records

    try:
        receipt = story.json_of(repo.ready_path(item, top).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        receipt = {}
    status, branch = state.get("status"), state.get("branch")
    ref = review_ref(top, branch, pr, fetch=fetch) if branch and status not in ("merged", "done", "hotspot") else ""
    record = time_records.from_body((pr or {}).get("body") or "") if ref else {}
    evidence = {}
    if ref and receipt.get("review") == "clean" and receipt.get("commit") == ref:
        evidence = receipt
    elif ref and (record.get("ready") or {}).get("commit") == ref:
        evidence = {"commit": ref, "review": "clean", "base": record["ready"].get("base"), "shared": True}
    elif ref and checks == "pass" and any(r.get("commit") == ref for r in record.get("clean_reviews", [])):
        evidence = {"commit": ref, "review": "clean", "shared": True}
    elif ref and not receipt and not record and checks == "pass":
        # An older release's pull request: its state file at the head says it was closed clean.
        older = story.json_of(story.show(top, ref, repo.state_path(item)))
        if not older.get("drop") and older.get("review") and not review.blocking(older["review"]) and \
                older.get("status") in ("waiting for checks", "ready"):
            evidence = {"commit": ref, "review": "clean", "shared": True}
    if status not in ("merged", "done", "hotspot"):
        live = [run for run in (runs if runs is not None else active_runs(top, item, round_number=state.get("round")))
                if run.get("kind") in ("work", "worker", "review")
                and ("round" not in state or run.get("round") == state["round"])]
        if live:
            status = "reviewing" if live[-1]["kind"] == "review" else "working"
        elif any(e["open"] and e.get("reason") == "merge conflict"
                 for e in wait_records(top, item, (pr or {}).get("body") or "")):
            status = "conflict"
        elif checks == "fail":
            status = "checks failed"
        elif evidence:
            status = "ready"
        elif status == "ready":
            status = "waiting for checks"
    return status, evidence if status == "ready" else receipt


def _remote_wait_stop(top: Path, item: str, state: dict[str, Any], pr: dict[str, Any] | None, *,
                      remote_checkout: bool = False) -> tuple[str, str, str] | None:
    """Turn the first open person wait on a remote branch or PR into a wait-mode notice."""
    from forge.workflows import ask_tool, refusals, review_records as review, stop_records as owner_choices

    branch = state.get("branch") or (pr or {}).get("headRefName") or ""
    readiness_state = {**state, "branch": branch} if branch and not state.get("branch") else state
    stage, _ = _item_readiness(item, readiness_state, top, runs=[], pr=pr, fetch=False)

    def on_owner(cmd: str) -> str:
        return f"on the owning checkout, run {cmd}" if remote_checkout else cmd

    for wait in person_waits(top, item, readiness_state, stage or "started", pr):
        reason = wait["detail"]
        if wait["reason"] == "review loop":
            stop = readiness_state.get("stop") or {}
            reason = (ask_tool.format_stuck_question(reason, item=item, tool=stop.get("tool") or readiness_state.get("tool") or "",
                                                     can_split=not owner_choices.split_fix(readiness_state))
                      if reason and not stop.get("predicted_files") else reason or review.stop_question(top, item, readiness_state))
            step = on_owner(refusals.CLOSE["stuck" if wait["detail"] else "hotspot"][1].format(
                item=item, choices=owner_choices.review_choices(readiness_state, stuck=bool(wait["detail"]))))
        elif wait["reason"] == "worker question":
            reason = ask_tool.format_worker_question(reason, target=item)
            step = on_owner(refusals.CLOSE["question"][1].format(item=item))
        elif wait["reason"] == "merge":
            url = (pr or {}).get("url") or ""
            merge_mode = ("human" if readiness_state.get("kind") == "adopt" or readiness_state.get("why") == "Let the agent merge this repo's ready pull requests."
                          else repo.config(top)["merge"])
            if merge_mode == "agent":
                reason, step = f"{item} is ready to merge.", on_owner(f"forge merge {item}")
            elif url:
                reason = f"{item} is ready; a human merges its pull request: {url}"
                step = f"merge {url}, then forge next --wait"
            else:
                reason = f"{item} is ready; a human merges its pull request."
                step = "merge its pull request on GitHub, then forge next --wait"
        else:
            reason, step = "Resolve the merge conflict.", on_owner(f"forge close {item}")
        return item, reason, f"Next: {step}"
    return None

def eligibility_history(top: Path) -> Item:
    """Load bulk Git facts for queue eligibility, reusing unchanged ref/tree/blob snapshots."""
    from forge.git import transport

    common = repo._common_path(top)
    try:
        landed = story.landed_ref(top)
        history: Item = {"landed": landed}
        copies = _copies(top, landed, history)
        landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
        landed_oid = history["tips"][landed_ref]
        _, _, dates, messages = landed_history_facts(top, landed, landed_oid)
    except Exception:
        with _GIT_CACHE_LOCK:
            _GIT_CACHE.pop(common, None)
        raise
    landed_states = {rel: state for rel, state, where in copies if where == landed}
    states = {match["key"]: state for rel, state in landed_states.items()
              if (match := STATE.fullmatch(rel)) and match["key"] and not match["task"]}
    history.update(copies=copies, stories=states, dates=dates, messages=messages, states=landed_states)
    for key in states:
        states[key] = story.completed(top, key, landed, history)
    cutoff = (_when(repo.now()) or datetime.now(timezone.utc)) - timedelta(days=7)
    expired = {rel for rel, at in dates.items() if not rel.endswith("/story.json")
               and (when := _when(at)) is not None and when < cutoff}
    for key, state in states.items():
        if state.get("status") == "done" and (at := _when(state.get("finished"))) and at < cutoff:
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
    plans = _stories(top, history)
    story_refs = history["ref_states"] if history is not None else status_facts.branch_tips(top)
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
    from forge.workflows import stop_records as runner_questions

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


def cached_open_prs(top: Path) -> list[Item]:
    """Read the last successful open pull request snapshot without calling GitHub."""
    cache = repo._common_path(top) / "forge" / "prs-cache.json"
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(saved, dict):
        return []
    rows = saved.get("open_snapshot")
    if not isinstance(rows, list):
        data = saved.get("data")
        rows = data.get("open") if isinstance(data, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _open_prs_by_branch(top: Path, prs: list[Item] | None) -> dict[str, Item]:
    rows = cached_open_prs(top) if prs is None else prs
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
        from forge.state import item_records
        try:
            entry = _branch_item(branch, tree)
        except repo.Refused as exc:
            if not item_records.is_conflict_refusal(exc):
                raise
            entry = None
        if entry:
            item, state = entry
            return item, state, (remote_state if remote_item == item else {})
        if branch not in local and not remote_item and pr is None:
            return None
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
    from forge.workflows import stop_records as stops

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
        try:
            record = (repo.read_state(key, trees[branch]) or {}
                      if ref == branch and branch in trees else story.state_of(top, key, ref, history))
        except repo.Refused as exc:
            from forge.state import item_records
            if not item_records.is_conflict_refusal(exc):
                raise
            record = story.state_of(top, key, ref, history)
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
                for tid, row in _rows(_sections(doc)).items():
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
            plan_text = read_plan(top, key, history)[0]
            part_id = item.split("/", 1)[1]
            if (item in landed_tasks or key in retired_stories
                    or story._dropped(key, top, history) or (bool(plan_text) and part_id not in _rows(_sections(plan_text)))):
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
    from forge.workflows import resources

    items, _ = unfinished(top)
    found = []
    for entry in items.values():
        if entry.kind == "story" or entry.unstarted_row is not None:
            continue
        if entry.tree is None and not (entry.local_ref and not entry.remote_ref):
            continue
        if not entry.state:
            continue
        if entry.item.startswith(resources.UPGRADE_PREFIX):
            release = entry.item.removeprefix(resources.UPGRADE_PREFIX).replace("-", ".")
            if resources.upgrade_made(entry.item, entry.state, release):
                continue
        found.append((entry.item, entry.branch, entry.tree, entry.state))
    return found


def runner_current_parts(top: Path) -> tuple[set[str], dict[str, dict[str, str]]]:
    """Approved stories and their unstarted parts for the runner."""
    items, approved = unfinished(top)
    pending = {entry.item: entry.unstarted_row for entry in items.values()
               if entry.unstarted_row is not None}
    return approved, pending


def wait_state(top: Path, *, remote_wait_stop: Any = None) -> tuple[bool, list[tuple[str, str, str]]]:
    """Offline wait-mode view from local refs, runner records and the cached open PR snapshot."""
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
            if row := (remote_wait_stop or _remote_wait_stop)(
                    top, entry.item, {**published, "branch": entry.branch},
                    entry.pr, remote_checkout=True):
                remote_stops.append(row)
                continue
        if (entry.stop and entry.stop.get("kind") == "remote"
                and (published or entry.state).get("status") not in _ACTIVE_REMOTE):
            remote_stops.append((entry.item, entry.stop["reason"], _next_line(entry.stop["next_step"])))
    return bool(items), remote_stops


def visible_stops(top: Path, branches: dict[str, str], prs: list[Item], *,
                  history: Item | None = None, open_stops: Any = None) -> dict[str, Item]:
    """All visible local, published and remote-checkout stops keyed by item, for the board."""
    from forge.workflows import stop_records as runner_questions

    data = _runner_data(top)
    local = data.get("runner_stops", {})
    found: dict[str, Item] = {}
    for item, reason, step in (open_stops or runner_questions.open_list)(top, data):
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
                entry["question"] = runner_questions.display_question(record)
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


def _stories(top: Path, history: dict[str, Any] | None = None) -> dict[str, tuple[Path | None, dict[str, Any], str]]:
    """Each story's worktree (None once it is only on the default branch), state and doc text."""
    found: dict[str, tuple[Path | None, dict[str, Any], str]] = {}
    ref = story.landed_ref(top)
    if history is None:
        listing = repo.git("ls-tree", "-r", "--name-only", ref, "--", ".factory/stories/", cwd=top)
        states = {key: story.completed(top, key, ref) for key in
                  re.findall(r"^\.factory/stories/([A-Z][A-Z0-9-]*)/story\.json$", listing, re.M)}
    else:
        states = {key: state for key, state in history["stories"].items()
                  if repo.state_path(key) not in history["expired"]}
    for key, state in states.items():
        found[key] = (None, state, (history["docs"].get(f"{ref}:plans/{key}.md", "") if history is not None
                                    else story.show(top, ref, f"plans/{key}.md") or ""))
    for key, path in story.stories_here(top).items():
        if history is not None and repo.state_path(key) in history["expired"]:
            continue
        try:
            state = repo.read_state(key, path)
        except repo.Refused as exc:
            from forge.state import item_records
            if not item_records.is_conflict_refusal(exc):
                raise
            state = story.state_of(top, key, f"story/{key}", history) or None
        doc = path / "plans" / f"{key}.md"
        if state is not None and found.get(key, (None, {}, ""))[1].get("status") != "done":
            found[key] = (path, state, read_doc(doc, history, key))
    for branch in [ref.removeprefix("refs/remotes/origin/") for ref in status_facts.branch_tips(top)
                   if ref.startswith("refs/remotes/origin/story/")]:
        key = branch.removeprefix("story/")
        if history is not None and repo.state_path(key) in history["expired"]:
            continue
        if found.get(key, (None, {}, ""))[1].get("status") == "done":
            continue
        ref = story.plan_ref(top, key, history)
        if history is None:
            state = story.json_of(story.show(top, ref, repo.state_path(key)))
        else:  # the board's one read of every ref
            full = f"refs/heads/{ref}" if ref.startswith("story/") else f"refs/remotes/{ref}" if ref.startswith("origin/story/") else ref
            state = history["ref_states"].get(full, {}).get(repo.state_path(key), {})
        if state:
            found[key] = (story.stories_here(top).get(key), state, read_plan(top, key, history)[0])
    return {key: item for key, item in found.items() if item[1].get("status") != "dropped"}
