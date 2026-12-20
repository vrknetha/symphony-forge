"""Shared board read helpers, status projections, and Git cache below board, nextstep, and workqueue.
Re-exported from `forge.workflows.board`.

Each story's
history and current state in plain English, how long each step took, which steps were slow, and the
three success numbers. `forge next` shows those numbers in one line once the check date is here.

It reads every copy of the state: in local worktrees, on Forge's branches on the remote, and on the
default branch. Steps are only ever added, so the copy with the most dated steps is the newest. gh
adds each pull request's title, summary line, merge date and when its checks passed; close stores
none of those. Without gh the board shows the state and its dates only.
"""
from __future__ import annotations

import copy
import functools
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from threading import RLock
from forge import __version__, repo
from forge.workflows import approval, board_facts, board_graph, item_time, lane_state as machine, native, plan_scope, review_cause, routing, status_facts, time_records
from forge.workflows import plan_records, read_notes
from forge.workflows import codex_records as codex
from forge.workflows import review_records as review

CHECK_DATE = "2026-11-15"  # ponytail: the rebuild's check date, from the spec's success measure
PREFIXES = ("story/", "task/", "fix/", "forge/")  # the branches Forge starts; forge/ is migrate's
STATE = re.compile(r"\.factory/(?:stories/(?P<key>[A-Z][A-Z0-9-]*)/(?:story|tasks/(?P<task>[A-Z0-9][A-Z0-9-]*))"
                   r"|fixes/(?P<fix>[a-z0-9][a-z0-9-]*))\.json")
# ponytail: a merged fix "fixed Forge" when it changed Forge's own files; widen once a miss shows up.
FORGE_FILES = ("forge.toml", ".claude/", ".codex/", ".github/workflows/forge.yml", "src/forge/")
STATUS = {"started": "Waiting to start", "working": "In progress", "reviewing": "Under review",
          "fixing": "Needs fixes", "waiting for checks": "Checks running",
          "ready": "Ready to merge", "hotspot": "Needs your decision", "conflict": "Merge conflict"}

Item = dict[str, Any]


_GIT_CACHE_LOCK = RLock()
_GIT_CACHE: dict[Path, Item] = {}

def repo_root(top: Path) -> str:
    """The main worktree identifies a repo across all of its worktrees."""
    return str(Path(plan_records.worktree_entries(top)[0]["worktree"]).resolve())


def _machine_prs(top: Path) -> list[Item]:
    return board_facts.machine_prs(top)


def _checks(pr: Item | None, required: list[str], *, legacy_train: bool = False) -> tuple[str, list[Item], list[Item]]:
    if not pr:
        return "unknown", [], []
    try:
        commit = pr["commits"]["nodes"][-1]["commit"]
        if not pr.get("headRefOid") or commit.get("oid") != pr["headRefOid"]:
            return "unknown", [], []
        contexts = commit["statusCheckRollup"]["contexts"]
        nodes = contexts["nodes"]
        if not isinstance(nodes, list):
            return "unknown", [], []
    except (KeyError, TypeError, IndexError):
        return "unknown", [], []
    statuses, events, names, failures = [], [], [], []
    workflows = set()
    for check in nodes:
        if not isinstance(check, dict):
            continue
        name = check.get("name") or check.get("context") or "Check"
        suite = check.get("checkSuite") or {}
        workflow = (suite.get("workflowRun") or {}).get("workflow") or {}
        # Train drafts deliberately fail the Forge review guard while their tests run.
        if legacy_train and (
                check.get("context") == "forge-pr-check"
                or (name == "Review pull request" and (workflow.get("name") or "").casefold() == "forge")):
            continue
        workflow_id = workflow.get("id")
        if (workflow_id and suite.get("status") == "COMPLETED" and suite.get("conclusion")
                and workflow_id not in workflows):
            workflows.add(workflow_id)
            result = {"SUCCESS": "passed", "FAILURE": "failed", "TIMED_OUT": "timed out",
                      "CANCELLED": "cancelled", "ACTION_REQUIRED": "needs action",
                      "STARTUP_FAILURE": "failed to start", "NEUTRAL": "neutral",
                      "SKIPPED": "skipped", "STALE": "stale"}.get(
                          suite["conclusion"], suite["conclusion"].lower().replace("_", " "))
            events.append({"id": f"workflow:{workflow_id}:{pr['headRefOid']}",
                           "kind": "run_finished", "title": f"{workflow['name']} {result}",
                           "conclusion": suite["conclusion"]})
        names.append(name)
        value = (check.get("conclusion") if check.get("status") == "COMPLETED" else None) or check.get("state")
        failed = (value in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "STALE")
                  or value in ("NEUTRAL", "SKIPPED") and
                  any(name == want or name.startswith(want + " (") for want in required))
        statuses.append("fail" if failed else "pass" if value in ("SUCCESS", "NEUTRAL", "SKIPPED")
                        else "running" if value in ("PENDING", "EXPECTED") or check.get("status") in
                        ("QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED") else "unknown")
        if failed:
            failures.append({"job": name, "cause": "timeout" if value == "TIMED_OUT" or
                             value == "CANCELLED" and check.get("timeout") is True else "failed"})
            identity = (f"check-run:{check['databaseId']}:{check['completedAt']}"
                        if check.get("databaseId") is not None and check.get("completedAt")
                        else f"status:{check['id']}" if check.get("__typename") == "StatusContext" and check.get("id") else None)
            if identity and not workflow:
                events.append({"id": identity, "kind": "checks_failed", "title": f"{name} failed"})
    missing = any(not any(n == want or n.startswith(want + " (") for n in names) for want in required)
    status = ("fail" if "fail" in statuses else "running" if "running" in statuses else
              "unknown" if not statuses or "unknown" in statuses or missing or
              contexts.get("pageInfo", {}).get("hasNextPage") else "pass")
    return status, events, failures


_rollup = status_facts.rollup
_event_history = status_facts.event_history
active_runs = status_facts.active_runs


def numbers_line(top: Path, checks: list[str], history: Item | None, facts: Item | None) -> str:
    """The three success numbers, from the queue's existing Git and GitHub reads."""
    if history is None:  # The handoff hook has no queue snapshot.
        history = _machine_history(top, queue=True)
    github = facts["github"] if facts is not None else board_facts.prs(top)
    prs = _numbers_prs(top, github, facts)
    by_branch: dict[str, Item] = {}
    for pr in prs or []:  # newest first; a merged one wins
        if pr.get("headRefName") not in by_branch or pr.get("state") == "MERGED":
            by_branch[str(pr.get("headRefName"))] = pr
    found: dict[str, Item] = {}
    parts: dict[str, list[Item]] = {}
    for rel, state in history["best"].items():
        match = STATE.fullmatch(rel)
        if match["task"]:
            pr = by_branch.get(state.get("branch") or f"task/{match['key']}-{match['task']}")
            parts.setdefault(match["key"], []).append({"start": _step(state, "start"), "touches": state.get("touches", 0),
                                                       "green": _green_at(pr, checks)})
        elif match["key"]:
            found[match["key"]] = state
    roadmap = {item["key"]: item for item in repo.roadmap(top) if item.get("status") != "superseded"}
    stories = []
    for key in [*roadmap, *sorted((set(found) | set(parts)) - set(roadmap))]:
        state = found.get(key, {})
        completed = history["stories"][key] if key in history["stories"] else plan_records.completed(
            top, key, history["landed"], history)
        if state.get("status") != "done" and completed.get("status") == "done":
            state = completed
        if roadmap.get(key, {}).get("status") == "done":
            state = {**state, **roadmap[key]}
        mine = parts.get(key, [])
        stories.append({"parts": mine, "approved": bool(_when((state.get("approval") or {}).get("at"))),
                        "touches": state.get("touches", 0) + sum(part["touches"] for part in mine)})
    return "How the factory is doing: " + "; ".join(_numbers(stories, prs)) + "."


# --- reading the state and GitHub ------------------------------------------------------------


def _blob_texts(top: Path, specs: list[str], *, follow_notes: bool = False) -> dict[str, str]:
    """Read objects and their older notes through the command's shared Git reader."""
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


def _machine_history(top: Path, *, queue: bool = False) -> Item:
    """A fresh bulk read: omit old completions before any per-item command work."""
    landed = plan_records.landed_ref(top)
    cutoff = (_when(repo.now()) or datetime.now(timezone.utc)) - timedelta(days=7)
    newest, first, dates, messages = landed_history_facts(top, landed)
    history: Item = {"landed": landed, **(board_facts.queue_history(top, landed, newest, first, cutoff) if queue else {})}
    copies = _copies(top, landed, history)
    landed_states = {rel: state for rel, state, where in copies if where == landed}
    states = {STATE.fullmatch(rel)["key"]: state for rel, state in landed_states.items()
              if STATE.fullmatch(rel)["key"] and not STATE.fullmatch(rel)["task"]}
    history.update(copies=copies, stories=states, dates=dates, messages=messages, states=landed_states)
    for key in states:
        states[key] = plan_records.completed(top, key, landed, history)
    expired = {rel for rel, at in dates.items() if not rel.endswith("/story.json")
               and _when(at) is not None and _when(at) < cutoff}
    best: dict[str, Item] = {}
    step_counts = {}
    for rel, state, _ in copies:
        current = best.setdefault(rel, state)
        # The queue only needs counts to compare distinct versions. The board also ranks worktree ties.
        if queue and current is state:
            continue
        for version in (current, state):
            if id(version) not in step_counts:
                step_counts[id(version)] = len(_steps(version))
        if step_counts[id(state)] > step_counts[id(current)]:
            best[rel] = state
    for rel, state in best.items():
        match = STATE.fullmatch(rel)
        if match["key"] and not match["task"] and states.get(match["key"], {}).get("status") == "done":
            state = states[match["key"]]
        if state.get("status") == "done" and (at := _when(state.get("finished"))) and at < cutoff:
            expired.add(rel)
    for rel in best:
        match = STATE.fullmatch(rel)
        if match["task"] and repo.state_path(match["key"]) in expired:
            expired.add(rel)
    return {**history, "expired": expired, "step_counts": step_counts, "best": best}


def _copies(top: Path, landed: str, history: Item | None = None) -> list[tuple[str, Item, Path | str]]:
    """Every copy of every state file as (path, state, where): local worktrees first (the freshest,
    so they win a tie), then Forge's branches on the remote, then the default branch."""
    found: list[tuple[str, Item, Path | str]] = []
    omitted = history.get("omitted_fixes", set()) if history is not None else set()
    try:
        trees = plan_records.worktrees(top)
        parsed: dict[str, Item] = {}  # most copies match; a shared state is never changed in place
        landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
        head_patterns = (tuple(f"refs/heads/{prefix}" for prefix in PREFIXES) if history is not None
                         else tuple(f"refs/heads/{branch}" for branch in trees if branch.startswith(PREFIXES)))
        listing = repo.git("for-each-ref", "--format=%(refname) %(tree) %(objectname)",
                           *(f"refs/remotes/origin/{prefix}" for prefix in PREFIXES),
                           *head_patterns, landed_ref, cwd=top)
        refs = {line.split()[0]: line.split()[1] for line in listing.splitlines()}
        tips = {line.split()[0]: line.split()[2] for line in listing.splitlines()}
        refs[landed] = refs.pop(landed_ref)
        snap = read_ref_snapshot(top, landed, refs, tips, omitted)
    except Exception:
        invalidate_git_cache(top)
        raise
    blobs, state_files = snap["blobs"], snap["state_files"]
    # Bulk Git supplies clean state; changed and untracked state still needs fresh disk reads.
    work = [(branch, path) for branch, path in trees.items() if branch.startswith(PREFIXES)]
    if work:
        with ThreadPoolExecutor(max_workers=4) as pool:
            changes = dict(zip((path for _, path in work), pool.map(board_facts.worktree_changed_files, (path for _, path in work))))
    else:
        changes = {}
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
                        parsed[text] = repo.without_size_stop(plan_records.json_of(text))
                    state = parsed[text]
                found.append((rel, state, path))
    found.extend(snap["ref_copies"])
    if history is not None:
        history["tips"] = snap["tips"]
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


def _numbers_prs(top: Path, github: Item | None, facts: Item | None) -> list[Item] | None:
    # A failed slice can reuse the board's recent inventory. A capped slice still contributes its rows.
    if github is not None and not github.get("available", True):
        github = board_facts.cached_prs(top)
    if github is None:
        return None
    prs = list({(pr.get("number"), pr.get("headRefName")): pr
                for pr in [*github["open"], *board_facts.merged_prs(github)]}.values())
    by_branch = {pr["headRefName"]: pr for pr in board_facts.details(top)
                 if isinstance(pr.get("headRefName"), str)}
    opened = {p["headRefName"]: p for p in (facts["checks"] if facts is not None else _machine_prs(top))}
    return [{**pr, **by_branch.get(pr.get("headRefName"), {}),
             **({"statusCheckRollup": _rollup({**opened.get(pr.get("headRefName"), {}), **pr})}
                if pr.get("state") == "OPEN" else {})} for pr in prs]


def _read(top: Path, where: Path | str, rel: str, history: Item | None = None) -> str:
    if isinstance(where, Path):
        return (where / rel).read_text(encoding="utf-8") if (where / rel).is_file() else ""
    if history is not None:
        return history["docs"].get(f"{where}:{rel}", "")
    return plan_records.show(top, where, rel) or ""


# --- a story, a part and the numbers ------------------------------------------------------------


def _numbers(stories: list[Item], prs: list[Item] | None) -> list[str]:
    """The three success numbers, as plain phrases: task cycle time, human touches per story, and
    the share of the last 25 finished changes that fixed Forge itself."""
    cycles = [part["green"] - part["start"] for s in stories for part in s["parts"]
              if part["start"] and part["green"]]
    touches = [s["touches"] for s in stories if s["approved"]]
    merged = sorted((pr for pr in prs or [] if pr.get("mergedAt")), key=lambda pr: str(pr["mergedAt"]),
                    reverse=True)[:25]
    forge = [pr for pr in merged if str(pr.get("headRefName")).startswith(("fix/", "forge/"))
             and any(str(f.get("path")).startswith(FORGE_FILES) for f in pr.get("files") or [])]
    return [
        (f"a part usually takes {_took(statistics.median(cycles))} from its start to ready" if cycles
         else "the usual time from a part's start to ready isn't measured yet") + " (target: under 2 hours)",
        (f"a story usually needs a person {_times(statistics.median(touches))}" if touches
         else "how often a story needs a person isn't measured yet") + " (target: 3 times or fewer)",
        (f"{len(forge)} of the last {len(merged)} finished changes fixed Forge itself" if merged
         else "the share of finished changes that fixed Forge itself isn't measured yet")
        + " (target: under 10%)",
    ]


def _green_at(pr: Item | None, names: list[str]) -> datetime | None:
    """When the last named check passed on the pull request's head; None unless every one passed."""
    seen = [(str(c.get("name") or c.get("context")), c.get("conclusion") or c.get("state"),
             _when(c.get("completedAt") or c.get("startedAt")))
            for c in (pr or {}).get("statusCheckRollup") or [] if isinstance(c, dict)]
    times: list[datetime] = []
    for want in names:  # a matrix job reports as "tests (ubuntu-latest)"; every one must pass
        mine = [(ok, at) for name, ok, at in seen if name == want or name.startswith(want + " (")]
        if not mine or any(ok != "SUCCESS" for ok, _ in mine):
            return None
        times += [at for _, at in mine if at]
    return max(times, default=None)


def _display_names(top: Path) -> dict[str, str]:
    def read() -> dict[str, str]:
        names = {}
        for author in repo.git("log", "--all", "--date-order", "--format=%aN%x00%aE", cwd=top).splitlines():
            name, _, email = author.partition("\0")
            names.setdefault(email.casefold(), name)
        return names
    return repo.command_fact("display_names", top, read)


def _starters(top: Path) -> dict[str, str]:
    def read() -> dict[str, str]:
        names = _display_names(top)
        log = repo.git(
            "log", "--all", "--reverse", "--diff-filter=A", "--no-renames", "--grep=^Start ",
            "--format=%x00%aN%x00%aE%x00", "--name-only", "--", ".factory/stories", ".factory/fixes",
            cwd=top).split("\0")[1:]
        found = {}
        for name, email, paths in zip(log[::3], log[1::3], log[2::3]):
            for rel in paths.splitlines():
                if rel.endswith(".json"):
                    found.setdefault(rel, names.get(email.casefold(), name))
        return found
    return repo.command_fact("board starter authors", top, read)


def _read_rounds(notes: str) -> list[Item]:
    """Each round of a plan's cold read, from its notes: the round number, each finding's first
    line with its disposition (cut, defer or keep, and keep's reason), and the date of the latest
    round only, which is the one the notes' frontmatter records."""
    record, body = read_notes._record(notes)  # pyright: ignore[reportPrivateUsage] -- shared private helper in story
    rounds = []
    for number, text in re.findall(r"^## Round (\d+)[ \t]*\n(.*?)(?=^## Round \d|\Z)", body, re.M | re.S):
        findings = []
        for finding in read_notes._findings(text).values():  # pyright: ignore[reportPrivateUsage] -- shared private helper in story
            said = re.search(r"^\s*Disposition:\s*(cut|defer|keep)\b[\s:\-]*(?:because\s+)?(.*)$", finding, re.M | re.I)
            findings.append({"title": finding.split("\n", 1)[0].split(". ", 1)[1].strip(),
                             "disposition": said[1].lower() if said else None,
                             "reason": (said[2].strip() or None) if said else None})
        rounds.append({"round": int(number), "findings": findings,
                       "read_at": record.get("read_at") if number == record.get("round") else None})
    return rounds


# --- plain English ---------------------------------------------------------------------------


def _steps(state: Item) -> list[Item]:
    steps = state.get("steps")
    return [step for step in steps if isinstance(step, dict)] if isinstance(steps, list) else []


def _step(state: Item, name: str) -> datetime | None:
    """When the first step of this name happened."""
    return next((_when(step.get("at")) for step in _steps(state) if step.get("step") == name), None)


_when = status_facts.parsed_when
_parsed_time = status_facts._parsed_time


def _took(delta: timedelta) -> str:
    from forge.workflows.time_records import plain
    return plain(delta.total_seconds())




def _times(n: float) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n:g} times")


def _stage_seconds(stage: Item) -> float | None:
    """A stage's recorded seconds, with a running stage's elapsed time added."""
    seconds = stage.get("seconds")
    if stage.get("status") == "running" and stage.get("elapsed") is not None:
        seconds = (seconds or 0) + stage["elapsed"]
    return seconds


def _day(when: datetime | None) -> str:
    return f"{when.day} {when:%B %Y}" if when else "a date that wasn't recorded"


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
    blobs = {blob: repo.without_size_stop(plan_records.json_of(text)) for blob, text in texts.items()}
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
                 if STATE.fullmatch(rel) and (at := _when(date)) is not None}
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


def _report_config(path: Path, refusals: dict[Path, str]) -> dict[str, Any]:
    try:
        return repo.command_fact(("report config", path.resolve()), path, lambda: routing.routed(path, repo.config(path)))
    except repo.Refused as refusal:
        refusals[path] = str(refusal).splitlines()[0]
        return repo.DEFAULTS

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

def at_ref(top: Path, item: str, state: dict[str, Any], pr: dict[str, Any] | None = None) -> dict[str, Any]:
    """The item's state as board and next read it: the copy at `review_ref`, so its status,
    findings and round match readiness; the local copy when that is the local branch."""
    branch = state.get("branch")
    if not branch or state.get("status") in ("merged", "done"):
        return state
    ref = review_ref(top, branch, pr)
    if not ref or ref == status_facts._commit(top, f"refs/heads/{branch}"):
        return state
    there = repo.without_size_stop(plan_records.json_of(plan_records.show(top, ref, repo.state_path(item))))
    return {**there, "branch": branch} if there else state

def remote_state(top: Path, item: str, branch: str, pr: dict[str, Any] | None = None,
                 history: dict[str, Any] | None = None) -> dict[str, Any]:
    """An item started on another machine (its branch is on the remote, as the board reads it, with
    or without a pull request) and no worktree here: its state at the pull request's head."""
    if not pr and history is not None:  # the board's own bulk read of the branches; a local-only one counts too
        refs = history["ref_states"]
        return repo.without_size_stop((refs.get(f"refs/remotes/origin/{branch}") or refs.get(f"refs/heads/{branch}")
                or {}).get(repo.state_path(item)) or {})
    ref = review_ref(top, branch, pr)
    return repo.without_size_stop(plan_records.json_of(plan_records.show(top, ref, repo.state_path(item)))) if ref else {}

def _task(top: Path, key: str, task: str, trees: dict[str, Path], merged_prs: set[str],
          history: dict[str, Any] | None = None, prs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """A task's state: merged on the default branch or GitHub, else from its worktree."""
    item = f"{key}/{task}"
    if history is not None:
        landed = history["states"].get(repo.state_path(item))
    else:
        text = plan_records.show(top, plan_records.landed_ref(top), repo.state_path(item))
        landed = plan_records.json_of(text) if text is not None else None
    if landed is not None:
        return {**landed, "status": "merged"}
    branch = f"task/{key}-{task}"
    path = trees.get(branch)
    state = ((repo.read_state(item, path) if path else remote_state(top, item, branch, (prs or {}).get(branch), history))
             or {})
    return {**state, "status": "merged"} if branch in merged_prs else state

def _item_readiness(item: str, state: dict[str, Any], top: Path,
                    checks: str = "unknown", runs: list[dict[str, Any]] | None = None,
                    pr: dict[str, Any] | None = None, *, fetch: bool = True
                    ) -> tuple[str | None, dict[str, Any]]:
    """Report current blockers before honoring a matching close receipt."""
    try:
        receipt = plan_records.json_of(repo.ready_path(item, top).read_text(encoding="utf-8"))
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
        older = plan_records.json_of(plan_records.show(top, ref, repo.state_path(item)))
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

def wait_records(top: Path, item: str, body: str = "") -> list[dict[str, Any]]:
    """The item's waits on a person, oldest first, from this machine's log and its pull request's
    record together, each marked `open` while nothing has ended it."""
    return status_facts.wait_records(top, item, time_records.from_body(body).get("events", ()) if body else ())

def person_waits(top: Path, item: str, state: dict[str, Any], stage: str, pr: dict[str, Any] | None = None,
                 blocker: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """What the item waits on a person for, each {reason, since, detail}."""
    body = (pr or {}).get("body") or ""
    pr_events = time_records.from_body(body).get("events", ()) if body else ()
    return status_facts.person_waits(top, item, state, stage,
                                     pr_open=bool(pr and pr.get("state", "OPEN") == "OPEN"),
                                     pr_events=pr_events, blocker=blocker)

def _native_round(top: Path, item: str, label: str, kind: str) -> list[str]:
    """A handed-out round waits for its session's result, rather than another launch."""
    pending = codex._json(codex._item_file(top, item, ".json", kind)).get("pending") or {}
    entry = pending.get("entry") or {}
    if not entry.get("native") or not any(run["id"] == entry["id"] for run in machine.entries()):
        return []
    return [f"The session holds a round for {label}; wait for its subagent to finish.",
            f"Next: forge handback {item} --round {pending['result']['round']} "
            '--subagent <id> --text "<message>"']


def stopped_worker(top: Path, item: str, state: Item, runs: list[Item]) -> str | None:
    """The next command when a saved build round has no running worker."""
    lock = codex._item_file(top, item, ".lock", "Build")
    if native.lock_alive(lock) is not False or any(run.get("kind") in ("work", "worker") for run in runs):
        return None
    activity = _event_history(top)[1].get(item, [])
    ended = {event.get("run_id") for event in activity if event.get("event") == "run end"}
    interrupted = any(event.get("event") == "run start" and event.get("kind") in ("work", "worker")
                      and event.get("id") not in ended and event.get("round") == state.get("round")
                      for event in activity)
    return "forge work {item}" if codex._json(lock.with_suffix(".json")).get("native_round") or interrupted else "forge close {item}"
