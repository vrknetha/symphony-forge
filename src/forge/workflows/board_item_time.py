"""Finished item totals for the board's on-demand UTC date range."""
from __future__ import annotations

import copy
import functools
import json
import os
import re
import statistics
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from forge import __version__
from forge.workflows import repo_runtime as repo
from forge.workflows import (
    approval, board_facts, board_graph, board_reads, codex, item_time, item_usage,
    lane_state as machine, native, plan_scope, releases, review_cause,
    status_facts, story, task, time_records,
)
from forge.workflows.board_reads import (
    STATE, STATUS, _checks, _day, _display_names, _event_history, _machine_history,
    _machine_prs, _read, _read_rounds, _rollup, _stage_seconds, _starters, _step,
    _steps, _when, active_runs, repo_root,
)

Item = dict[str, Any]
_IGNORED_FORGE_FILES = re.compile(
    r"(-cache\.json|-cache\.lock|^test-results-.*\.txt|^known-issues-pr-\d+\.json|"
    r"^check-wait-.*\.(?:json|guard)|^github-check-wait-.*\.lock|"
    r"^(?:work-intake|land|test)-.*\.log|prs-week-[\d-]+\.json|viewer-login\.json|"
    r"known-issues\.json|board-snapshot\.json|\.guard|\.tmp|\.new)$"
)
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*")


def _branch_owner(ref: str, story_keys: set[str], fix_slugs: set[str],
                  custom: dict[str, str]) -> str | None:
    if owner := custom.get(ref):
        return owner
    short = ref.removeprefix("refs/heads/").removeprefix("refs/remotes/origin/").removeprefix("origin/")
    if owner := custom.get(short):
        return owner
    if short.startswith("fix/"):
        slug = short[4:]
        return slug if slug in fix_slugs else None
    if short.startswith("story/"):
        key = short[6:]
        return key if key in story_keys else None
    if short.startswith("task/"):
        parts = short[5:].split("-")
        for end in range(len(parts) - 1, 0, -1):
            candidate = "-".join(parts[:end])
            if candidate in story_keys:
                return candidate
    return None


def _forge_file_owners(rel: str, all_owns: set[str]) -> list[str]:
    parts = rel.split("/")
    if parts[0] == "threads" and len(parts) >= 3:
        kind = parts[1]
        if kind == "task" and parts[2] in all_owns:
            return [parts[2]]
        if kind in ("fix", "read", "story"):
            stem = Path(parts[2]).stem
            if stem in all_owns:
                return [stem]
    if parts[0] in ("approvals", "ready") and len(parts) >= 2:
        stem = Path(parts[1]).stem
        if stem in all_owns:
            return [stem]
    if rel.startswith("approval-offered-") and rel.endswith(".txt"):
        key = rel.removeprefix("approval-offered-").removesuffix(".txt")
        if key in all_owns:
            return [key]
    return [token for token in dict.fromkeys(_TOKEN_RE.findall(rel)) if token in all_owns]


def _repo_name(root: str) -> str:
    """Hosted origin repository name when available, otherwise the main worktree folder name."""
    fallback = Path(root).name
    done = repo.run("git", "remote", "get-url", "origin", cwd=Path(root))
    if done.returncode != 0:
        return fallback
    origin = done.stdout.strip()
    if not origin or Path(origin).is_absolute() or re.match(r"^[A-Za-z]:[\\/]", origin):
        return fallback
    if "://" not in origin:
        host, colon, path = origin.partition(":")
        if not colon or not host or "/" in host or "\\" in host:
            return fallback
        origin = f"ssh://{host}/{path}"
    parsed = urlsplit(origin)
    if parsed.scheme not in ("https", "http", "ssh", "git") or not parsed.hostname:
        return fallback
    parts = [part for part in parsed.path.strip("/").removesuffix(".git").split("/") if part]
    return parts[-1] if parts else fallback


def report(top: Path, query: dict[str, list[str]], *,
           load_summary: Any | None = None) -> Item:
    preset = query.get("preset", [""])[0]
    end = board_reads._when(repo.now()).date()
    start = None
    if preset == "custom":
        first, last = query.get("from", [""])[0], query.get("to", [""])[0]
        try:
            start, end = date.fromisoformat(first), date.fromisoformat(last)
        except ValueError:
            return {"error": "Enter both dates in YYYY-MM-DD format."}
        if (first, last) != (start.isoformat(), end.isoformat()) or start > end:
            return {"error": "Enter dates in YYYY-MM-DD format with the earlier date first."}
    elif preset in ("last-7-days", "last-30-days"):
        start = end - timedelta(days=6 if preset == "last-7-days" else 29)
    elif preset != "this-release":
        return {"error": "Choose a date range."}

    if load_summary is not None:
        view, sources, history = load_summary()
    else:
        history = board_reads._machine_history(top)
        sources = {}
        view = machine_board(top, history, trim=False, summary=True, time_sources=sources)
    incomplete = False
    if not start and view["releases"]:
        tagged = board_reads._when(releases.latest_date(top, view["releases"]))
        if tagged:
            start = tagged.date()
        else:
            incomplete = True

    def lookup(*args: str) -> dict[str, Item]:
        nonlocal incomplete
        rows = board_facts._listing(top, "merged", *args, fields="headRefName,mergedAt,body")
        if rows is None or len(rows) >= 1000:
            incomplete = True
        return {row["headRefName"]: row for row in rows or [] if isinstance(row.get("headRefName"), str)}

    prs = lookup("--search", f"merged:{start or '*'}..{end}")
    parents = view["items"]
    completed = {}
    merged_at_by_key: dict[str, Any] = {}
    for parent in parents:
        for row in [parent, *parent["children"]]:
            key = row["id"]
            _, branch, _ = sources[key]
            merged_at = (prs.get(branch, {}).get("mergedAt") if row["kind"] != "story" else None) or row.get("merged_at")
            merged_at_by_key[key] = merged_at
            if at := board_reads._when(merged_at):
                completed[key] = at
    if start is None:
        start = min((at.date() for at in completed.values()), default=end)
    selected = {key for key, at in completed.items() if start <= at.date() <= end}
    events = board_reads._event_history(top)[1]
    timings: dict[str, list[Item]] = {}
    for timing in time_records.read(top, "timings"):
        timings.setdefault(timing.get("item"), []).append(timing)

    def account(row: Item) -> Item:
        nonlocal incomplete
        key = row["id"]
        state, branch, body = sources[key]
        if row["kind"] != "story":
            state = {**state, "status": "merged"}
            # A selected story owns all its parts, even outside the requested dates.
            if key not in selected and branch not in prs and not body:
                prs.update(lookup("--head", branch))
            if repo.state_path(key) in history["states"] and not (prs.get(branch, {}).get("body") or body):
                incomplete = True
        pr = prs.get(branch, {})
        return time_records.combined(top, key, state, pr.get("body") or body,
            events=events.get(key, []), timings=timings.get(key, []),
            ended_at=pr.get("mergedAt") or merged_at_by_key.get(key))

    items = []
    counts = dict.fromkeys(("story", "task", "fix"), 0)
    seconds = dict.fromkeys(item_time.CAUSES, 0)
    missing = 0
    for parent in parents:
        for row in [parent] if parent["id"] in selected else parent["children"]:
            if row["id"] not in selected:
                continue
            data = account(row)
            elapsed = data["item_time"]
            if row["kind"] == "story":
                notes = board_reads._read(top, history["landed"], f"plans/{row['id']}.read.md", history)
                reads = board_facts.read_history(notes, history["past notes"])
                elapsed = item_time.story_account([data, *map(account, row["children"])], reads,
                                                  end=completed[row["id"]])
            counts[row["kind"]] += 1
            if elapsed["total_seconds"] is None:
                missing += 1
            else:
                for cause, value in elapsed["seconds"].items():
                    seconds[cause] += value
            items.append({**{field: row[field] for field in ("id", "kind", "title")},
                          "merged_at": merged_at_by_key.get(row["id"]), "item_time": elapsed})
    items.sort(key=lambda row: row["id"])
    items.sort(key=lambda row: completed[row["id"]], reverse=True)
    return {"from": str(start), "to": str(end), "seconds": seconds, "total_seconds": sum(seconds.values()),
            "counts": counts, "items": items, "incomplete": incomplete, "missing_elapsed_count": missing}


@repo.command_cache(snapshot=True)
def machine_board(top: Path, history: Item | None = None, trim: bool = True, cache: Item | None = None,
                  reads: tuple[Any, Any] | None = None, *, summary: bool = False,
                  time_sources: dict[str, tuple[Item, str, str]] | None = None,
                  row_authors: dict[str, tuple[str | None, str | None]] | None = None) -> Item:
    """Stories and fixes, with tasks one level down. No invented run times or occurrence ids.
    `trim` leaves out work finished more than seven days ago; the page keeps it. With the live page's
    `cache`, only rows whose inputs changed are derived again, listed in `cache["rebuilt"]`."""
    from forge import workqueue
    from forge.workflows import backfill, escapes, intake, known_issues, nextstep, releases, time_records
    snapshot = _when(repo.now())
    lanes = item_time.live_lanes(top)
    repo.forge_dir(top)
    repo.default_branch(top)
    trees = story.worktrees(top)
    configuration = functools.cache(lambda path: nextstep._report_config(path, {}))
    # Fetch independent GitHub views while local Git supplies the state snapshot.
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks_read, github_read = reads or (pool.submit(_machine_prs, top), pool.submit(board_facts.prs, top))
        viewer_read = pool.submit(board_facts._cached, top, "viewer-login", lambda _: task.github_login(top), stale=True)
        dates_read = (pool.submit(releases.dates, top) if any(
            releases.VERSION.fullmatch(tag) for tag in repo.git("tag", "--list", cwd=top).splitlines()) else None)
        authors_read = pool.submit(_starters, top)
        history = history if history is not None else _machine_history(top)
        prs, github = checks_read.result(), github_read.result()
        viewer = viewer_read.result()
        if dates_read is not None:
            dates_read.result()
        authors_read.result()
    if not trim:
        history = {**history, "expired": set()}
    landed = history["landed"]
    best: dict[str, tuple[Item, Path | str]] = {}
    step_counts = history["step_counts"]
    merged = set()
    for rel, state, where in history["copies"]:
        if where == landed:
            merged.add(rel)
        if (rel not in best or step_counts[id(state)] > step_counts[id(best[rel][0])] or
                step_counts[id(state)] == step_counts[id(best[rel][0])] and where == trees.get(state.get("branch"))):
            best[rel] = state, where
    by_branch = {p.get("headRefName"): p for p in prs}
    # Older open PRs keep their number, but deliberately have unknown checks.
    people_prs = board_facts.prs(top, people=True)
    past_people = backfill.people(top)
    by_branch = {**{pr["headRefName"]: pr for pr in past_people}, **by_branch}
    people_branches = {}
    for pr in [*past_people, *(people_prs or {}).get("open", []), *board_facts.merged_prs(people_prs)]:
        if isinstance(branch := pr.get("headRefName"), str):
            previous = people_branches.get(branch, {})
            people_branches[branch] = {**pr, **{
                field: pr.get(field) or previous.get(field) for field in ("author", "mergedBy")}}
    names = {("email", email): name for email, name in _display_names(top).items()}
    for pr in sorted([*people_branches.values(), *past_people],
                     key=lambda pr: pr.get("mergedAt") or "", reverse=True):
        for actor in (pr.get("author"), pr.get("mergedBy")):
            if actor and actor.get("name"):
                board_facts.person(actor, names=names)
        actors = time_records.view_body(pr.get("body") or "")
        for field in ("started_by", "approved_by"):
            board_facts.person(actors, field=field, names=names)
    for pr in github.get("open", []) if github is not None else board_facts.cached_open_prs(top):
        if isinstance(pr.get("headRefName"), str):
            by_branch[pr["headRefName"]] = {**by_branch.get(pr["headRefName"], {}), **pr}
    finished_prs = board_facts.merged_prs(github)
    remembered = {branch for branch, pr in people_branches.items() if pr.get("author") or pr.get("mergedBy")}
    merged_prs = {pr["headRefName"] for pr in finished_prs}
    # The upgrade's six-week history is visible immediately, including older finished rows.
    history = {**history, "expired": history["expired"] - {
        rel for rel, (state, _) in best.items()
        if state.get("branch") in remembered | merged_prs}}
    by_branch.update({p["headRefName"]: p for p in finished_prs})
    merged_details = {p["headRefName"]: p for p in finished_prs}
    # Rows and counts must read the same published drop or restore, even with a stale worktree.
    for rel, (state, where) in list(best.items()):
        if fix := STATE.fullmatch(rel)["fix"]:
            if rel not in merged and state.get("branch") not in merged_prs:
                state = nextstep.at_ref(top, fix, state, by_branch.get(state.get("branch")))
            best[rel] = state, where
    story_states = intake.board_story_states(top, history)
    best.update(story_states)
    dropped = {STATE.fullmatch(rel)["key"] for rel, (state, _) in story_states.items() if state.get("status") == "dropped"}
    promoted = {state["from_fix"] for state, _ in best.values() if state.get("from_fix")}
    best = {rel: pair for rel, pair in best.items()
            if pair[0].get("status") != "dropped" and STATE.fullmatch(rel)["fix"] not in promoted
            and STATE.fullmatch(rel)["key"] not in dropped}
    readiness: dict[str, Item] = {}
    person_waits: dict[str, list[Item]] = {}  # each part's and fix's waits on a person, for Needs you
    roadmap = {s["key"]: s for s in repo.roadmap(top) if s.get("status") != "superseded" and s["key"] not in dropped}
    completed = {key: state for key, state in history["stories"].items() if state.get("status") == "done"}
    completed.update({key: state for key, state in roadmap.items() if state.get("status") == "done"})
    completed.update({STATE.fullmatch(rel)["key"]: state for rel, (state, _) in best.items()
                      if rel.endswith("/story.json") and state.get("status") == "done"})
    # An unfinished story's parts merged before the weekly searches still bring their PR bodies,
    # even when an older cache entry kept the part visible without its body.
    missing_bodies = {
        branch for rel, (state, _) in best.items()
        if (match := STATE.fullmatch(rel))["task"] and match["key"] not in completed
        and (rel in history["expired"] or state.get("branch") in remembered)
        and not isinstance(by_branch.get(
            branch := state.get("branch") or f"task/{match['key']}-{match['task']}", {}).get("body"), str)
    }
    if missing_bodies:
        by_branch.update({branch: {**by_branch.get(branch, {}), **pr}
                          for branch, pr in board_facts.merged_before_weeks(top, missing_bodies).items()
                          if isinstance(pr.get("body"), str)})
    recorded, by_item = _event_history(top)
    story_event_dates: dict[str, list[Any]] = {}
    for event in recorded:
        key, separator, _ = str(event.get("item", "")).partition("/")
        if separator:
            story_event_dates.setdefault(key, []).append(event.get("at"))
    timings = time_records.read(top, "timings")

    refs = [line.split("\0") for line in repo.git(
        "for-each-ref", "--format=%(refname:short)%00%(committerdate:iso-strict)%00%(objectname)"
        "%00%(objecttype)%00%(taggerdate:iso-strict)%00%(refname)",
        "refs/heads", "refs/remotes/origin", "refs/tags", cwd=top).splitlines()]
    tag_refs = [(ref.removeprefix("refs/tags/"), kind, at) for _, _, _, kind, at, ref in refs
                if ref.startswith("refs/tags/")]
    refs = [(name, date, tip) for name, date, tip, _, _, ref in refs if not ref.startswith("refs/tags/")]
    branch_dates = {name: date for name, date, _ in refs}
    tips = {name: tip for name, _, tip in refs}
    timing_dates: dict[str, list[str]] = {}
    timings_by_item: dict[Any, list[Item]] = {}
    for timing in timings:
        timings_by_item.setdefault(timing.get("item"), []).append(timing)
        start = _when(timing.get("start"))
        if start:
            end = start + timedelta(seconds=timing.get("seconds") or 0)
            timing_dates.setdefault(timing.get("item"), []).append(end.isoformat())

    owners = {}

    @functools.cache
    def story_read(key: str) -> tuple[str, Item]:
        """A story's plan read and task rows: the same for the story and each of its parts."""
        where = landed if key in completed else story.plan_ref(top, key, history)  # finished: the landed plan
        if where == f"story/{key}":
            where = trees.get(where) or where
        notes = _read(top, where, f"plans/{key}.read.md", history)
        plan = story._plan(top, key, landed if key in completed else None, history)
        owners[key] = task.owner(plan)
        assignments = task.rows(task.sections(plan))
        if not story._record(notes)[0]:
            return "none", assignments
        text = _read(top, where, f"plans/{key}.md", history)
        digest = repo.blob_hash(text)
        try:
            story.gate(key, f"plans/{key}.md", notes, digest, text, top)
            return "passed", assignments
        except repo.Refused:
            return "blocked", assignments

    forge_files = repo.forge_dir(top)
    people = "" if cache is None else repo.blob_hash(json.dumps(sorted(map(str, names.items()))))  # in every row
    starters = {} if cache is None else _starters(top)
    local_by_own: dict[str, list[Any]] = {}
    docs_by_own: dict[str, list[tuple[str, str]]] = {}
    people_by_own: dict[str, list[tuple[str, Any]]] = {}
    tips_by_own: dict[str, list[tuple[str, str]]] = {}
    by_branch_own: dict[str, list[tuple[str, Any]]] = {}
    merged_by_own: dict[str, list[str]] = {}
    dates_by_own: dict[str, list[tuple[str, Any]]] = {}
    best_by_own: dict[str, list[tuple[str, Item]]] = {}
    by_item_own: dict[str, list[tuple[Any, Any]]] = {}
    timings_by_own: dict[str, list[tuple[Any, Any]]] = {}
    files_by_own: dict[str, list[tuple[str, int]]] = {}
    lanes_by_own: dict[str, list[Item]] = {}
    if cache is not None:
        story_keys = set(roadmap) | set(history["stories"]) | {
            match["key"] for rel in best if (match := STATE.fullmatch(rel)) and match["key"]}
        fix_slugs = {match["fix"] for rel in best if (match := STATE.fullmatch(rel)) and match["fix"]}
        all_owns = story_keys | fix_slugs
        custom_branches: dict[str, str] = {}
        for rel, (part, _) in best.items():
            if match := STATE.fullmatch(rel):
                owner = match["key"] or match["fix"]
                best_by_own.setdefault(owner, []).append((rel, part))
                if branch := part.get("branch"):
                    custom_branches[str(branch)] = owner
        for entry in cache.get("local", []):
            if entry[1] in ("forge.toml", "plans/roadmap.json"):
                continue
            matched: list[str] = []
            if owner := _branch_owner(entry[0], story_keys, fix_slugs, custom_branches):
                matched.append(owner)
            if match := STATE.fullmatch(entry[1]):
                owner = match["key"] or match["fix"]
                if owner not in matched:
                    matched.append(owner)
            elif entry[1].startswith("plans/") and entry[1].endswith(".md"):
                key = entry[1][6:].removesuffix(".read.md").removesuffix(".md")
                if key in story_keys and key not in matched:
                    matched.append(key)
            for owner in matched:
                local_by_own.setdefault(owner, []).append(entry)
        text_hashes: dict[str, str] = {}
        for name, text in history.get("docs", {}).items():
            ref, sep, rel = name.partition(":")
            if not sep:
                continue
            owner = _branch_owner(ref, story_keys, fix_slugs, custom_branches)
            if rel.startswith("plans/") and rel.endswith(".md"):
                key = rel[6:].removesuffix(".read.md").removesuffix(".md")
                if key in story_keys and (ref == landed or owner == key):
                    digest = text_hashes.get(text)
                    if digest is None:
                        digest = text_hashes[text] = repo.blob_hash(text)
                    docs_by_own.setdefault(key, []).append((name, digest))
            elif owner is not None:
                digest = text_hashes.get(text)
                if digest is None:
                    digest = text_hashes[text] = repo.blob_hash(text)
                docs_by_own.setdefault(owner, []).append((name, digest))
        for branch, pr in people_branches.items():
            if owner := _branch_owner(str(branch), story_keys, fix_slugs, custom_branches):
                people_by_own.setdefault(owner, []).append((branch, pr))
        for ref, tip in tips.items():
            if owner := _branch_owner(ref, story_keys, fix_slugs, custom_branches):
                tips_by_own.setdefault(owner, []).append((ref, tip))
        for branch, pr in by_branch.items():
            if owner := _branch_owner(str(branch), story_keys, fix_slugs, custom_branches):
                by_branch_own.setdefault(owner, []).append((branch, pr))
        for rel in sorted(merged):
            if match := STATE.fullmatch(rel):
                merged_by_own.setdefault(match["key"] or match["fix"], []).append(rel)
        for rel, at in history["dates"].items():
            if match := STATE.fullmatch(rel):
                dates_by_own.setdefault(match["key"] or match["fix"], []).append((rel, at))
        for name, evs in by_item.items():
            by_item_own.setdefault(str(name).split("/")[0], []).append((name, evs))
        for name, ts in timings_by_item.items():
            timings_by_own.setdefault(str(name).split("/")[0], []).append((name, ts))
        for lane in lanes.values():
            if lane_item := lane.get("item"):
                lanes_by_own.setdefault(str(lane_item).split("/")[0], []).append(lane)
        for folder, dirs, names_in_dir in os.walk(forge_files):
            rel_dir = Path(folder).relative_to(forge_files).as_posix()
            in_threads = rel_dir == "threads" or rel_dir.startswith("threads/")
            if rel_dir == "threads":
                dirs[:] = [d for d in dirs if d != "ask"]
            for fname in names_in_dir:
                if in_threads:
                    if not fname.endswith((".lock", ".log")):
                        continue
                elif _IGNORED_FORGE_FILES.search(fname):
                    continue
                path = Path(folder, fname)
                rel_path = fname if rel_dir == "." else f"{rel_dir}/{fname}"
                try:
                    mtime_ns = path.stat().st_mtime_ns
                except OSError:
                    continue
                for owner in _forge_file_owners(rel_path, all_owns):
                    files_by_own.setdefault(owner, []).append((rel_path, mtime_ns))

    @functools.cache
    def owner_digest(own: str) -> str:
        """Hash an owner's shared collections once so multi-task stories stay O(N)."""
        return repo.blob_hash(json.dumps([
            local_by_own.get(own, ()),
            docs_by_own.get(own, ()),
            completed.get(own),
            people_by_own.get(own, ()),
            tips_by_own.get(own, ()),
            by_branch_own.get(own, ()),
            merged_by_own.get(own, ()),
            dates_by_own.get(own, ()),
            best_by_own.get(own, ()),
            by_item_own.get(own, ()),
            timings_by_own.get(own, ()),
            files_by_own.get(own, ()),
            lanes_by_own.get(own, ()),
        ], sort_keys=True, default=str))

    def row(item: str, kind: str, title: str, state: Item, where: Path | str) -> Item:
        own = item.split("/")[0]
        observed = readiness.get(own, {}).get("dependency_events", {}).get(item)
        if cache is None:
            return derive(item, kind, title, state, where, observed)
        # Include readiness observations because a different story can release this part.
        inputs = json.dumps([
            observed,
            # A story's next step reads the default branch, so a story row also rebuilds when it moves.
            item, kind, title, state, str(where), tips.get(str(where)) if where != landed else None,
            tips.get(landed) if kind == "story" else None,
            starters.get(repo.state_path(item)), people, owner_digest(own)], sort_keys=True, default=str)
        kept, inputs = cache["rows"].get(item), repo.blob_hash(inputs)
        if kept and kept[0] == inputs:
            made, ready, waits, owner = copy.deepcopy(kept[1])
            if owner is not None:  # the story's owner, which its unstarted parts read after the rows
                owners.setdefault(own, owner)
            if facts := made.get("accounting_facts"):
                made.update(item_time.account(top, item, *facts[:3], now=snapshot, ended_at=None,
                                              summary=facts[3], dependency_phase=item_time.dependency_phase(item, readiness)))
            if made["idle_since"] and (now := _when(repo.now())) and _when(made["idle_since"]):
                made["idle_seconds"] = max(0, (now - _when(made["idle_since"])).total_seconds())
                made["stalled"] = made["idle_seconds"] > 86400
        else:
            made = derive(item, kind, title, state, where, observed)
            ready, waits = readiness.get(item), person_waits.get(item)
            cache["rebuilt"].append(item)
            running = made["worker"] or made["tests"] or made["activity"]["status"] == "running"
            kept = [made, ready, waits, owners.get(own)]
            cache["rows"][item] = None if running else (inputs, copy.deepcopy(kept))
        if ready is not None:
            readiness[item] = ready
        if waits is not None:
            person_waits[item] = waits
        return made

    def derive(item: str, kind: str, title: str, state: Item, where: Path | str, observed: list[Item] | None) -> Item:
        if kind == "story" and item in completed:
            state = {**state, **completed[item], "status": "done"}
        elif kind == "task" and item.split("/")[0] in completed:
            state = {**state, "status": "merged"}
        if kind != "story" and repo.state_path(item) in merged:
            state = {**state, "status": "merged"}
        branch = state.get("branch") or (f"task/{item.replace('/', '-')}" if kind == "task"
                                         else f"{kind}/{item}")
        if kind != "story" and branch in merged_prs:
            state = {**state, "status": "merged"}
        tree = trees.get(branch)
        pr = by_branch.get(branch)
        state = nextstep.at_ref(top, item, state, pr) if kind != "story" else state
        finished = state.get("status") in ("done", "merged")
        finished_at = (merged_details.get(branch, {}).get("mergedAt") or state.get("finished")
                       or (history["dates"].get(repo.state_path(item)) if finished and kind != "story" else None)
                       or item_time.finished_event(by_item.get(item, [])))
        if time_sources is not None:
            time_sources[item] = state, branch, (pr or {}).get("body") or ""
        read_key = item.split("/")[0] if kind != "fix" else None
        plan_read, assignments = story_read(read_key) if read_key else ("none", {})
        owner = (task.developer(assignments.get(item.split("/")[-1], {})) if kind == "task" else None) or owners.get(read_key)
        if summary and finished:
            if row_authors is not None:
                people_pr = people_branches.get(branch) or pr or {}
                recorded_people = time_records.view_body(people_pr.get("body") or "")
                author = people_pr.get("author") or {}
                starter_name = None
                if author.get("login") and not author.get("name"):
                    starter_name = (board_facts.person(recorded_people, field="started_by")["name"]
                                    or _starters(top).get(repo.state_path(item)))
                starter = board_facts.person(author, starter_name, names=names)
                if not starter["name"]:
                    starter = board_facts.person(recorded_people, field="started_by", names=names)
                    if not starter["name"]:
                        starter = board_facts.person(name=_starters(top).get(repo.state_path(item)))
                row_authors[item] = (starter["name"], starter["login"])
            blocked = nextstep.review.blocking(state.get("review") or {})
            return {"id": item, "kind": kind, "title": title, "stage": state["status"], "children": [],
                    "owner": owner, "developer_login": board_facts.person(owner, names=names)["login"],
                    "merged_at": finished_at, "waits_on": None, "activity": {"status": "idle"},
                    "gates": {"plan_read": {"status": plan_read}, "ci": {"status": "none"},
                              "review": {"status": "blocked" if blocked else "none"}}}
        cfg = configuration(tree or top)
        checks, events, failures = _checks(pr, cfg["checks"])
        plan_text = ""
        if state.get("status") == "done" or (state.get("status") == "merged" and not tree):
            lines = [f"{title} is finished."]
        elif not state and kind == "story":
            lines = [f"{title} needs a story doc.", f'Next: forge story new {item} {json.dumps(title)}']
        else:
            try:
                if kind == "story":
                    plan_text = _read(top, tree or where, f"plans/{item}.md", history)
                if kind == "story" and item in history.get("story advice", {}):
                    lines, readiness[item] = history["story advice"][item]
                else:
                    lines = (nextstep._item(item, title, state, top, tree, by_branch, {}) if kind != "story"
                             else nextstep._story(top, item, tree, plan_text,
                                                  title, trees, merged_prs, by_branch, {}, history,
                                                  readiness.setdefault(item, {}))[0])
            except (repo.Refused, subprocess.CalledProcessError):
                lines = [f"Couldn't check the next step for {title}; check the connection, then run forge next."]
        review = state.get("review") or {}
        dismissed = {d.get("finding") for d in review.get("dismissals", [])
                     if isinstance(d, dict)}
        findings = [{"title": f.get("title") or "Untitled finding", "priority": f.get("priority")} for n, f in
                    enumerate(review.get("findings", []), 1)
                    if isinstance(f, dict) and n not in dismissed]
        worker, activity = None, observed if observed is not None else by_item.get(item, [])
        if (not finished and not (kind == "story" and any(e.get("kind") == "read" for e in activity))
                and native.lock_alive(codex._item_file(
                    top, item, ".lock", "Grill" if kind == "story" else "Build")) is not False):
            family = state.get("worker")
            role = "grill" if kind == "story" else "build" if kind == "task" else "lite"
            if family == "codex" and kind != "story":
                turns = codex._item_file(top, item, ".log", "Build")
                for line in turns.read_text(encoding="utf-8").splitlines() if turns.is_file() else []:
                    try:
                        turn = json.loads(line)
                        if isinstance(turn, dict) and turn.get("kind") in ("Build", "Fix", "Lite"):
                            role = turn["kind"].lower()
                    except ValueError:
                        continue
            try:
                models = ({} if family not in ("codex", "claude") else
                          repo.models(cfg, role, family) if kind == "story" else
                          repo.worker_models(cfg, role, family))
                if kind == "task":
                    key, tid = item.split("/")
                    spec = task.rows(task.sections(_read(top, where, f"plans/{key}.md"))).get(tid) or {}
                    if family in ("codex", "claude") and repo.user_facing(cfg, spec):
                        models = repo.design_models(cfg, family)
                elif (family in ("codex", "claude") and kind == "fix"
                      and state.get("allow_large") == "Prototype before sign-off"
                      and repo.is_prototype(tree or top, cfg)):
                    models = repo.design_models(cfg, family)
                model = models.get("model")
            except repo.Refused:
                model = None
            worker = {"kind": "read" if kind == "story" else "build", "model": model,
                      "started_at": None}
        active = [] if finished else active_runs(top, item, activity, state.get("round") if kind != "story" else None)
        agents = [e for e in active if e.get("kind") in ("work", "worker", "read", "review")
                  and (kind == "story" or "round" not in state or e.get("round") == state["round"])]
        if agents:
            agent = agents[-1]
            worker = {"kind": {"work": "build", "worker": "build"}.get(agent["kind"], agent["kind"]),
                      "tool": agent.get("family"), "model": agent.get("model"),
                      "effort": agent.get("effort"), "round": agent.get("round"),
                      "started_at": agent.get("at"),
                      "step": next((e.get("step") for e in reversed(activity)
                                    if e.get("run_id") == agent["id"] and e.get("step")), None)}
            for key in ("model", "effort"):
                worker[key] = next((e[key] for e in reversed(activity)
                                    if e.get("run_id") == agent["id"] and key in e), worker[key])
        now = snapshot
        elapsed = lambda at: max(0, (now - _when(at)).total_seconds()) if now and _when(at) else None
        if worker:
            worker["elapsed"] = elapsed(worker.get("started_at"))
        dates = ([] if active or worker or finished else
                 [e.get("at") for e in activity] + [s.get("at") for s in _steps(state)]
                 + timing_dates.get(item, [])
                 + [branch_dates.get(branch), branch_dates.get("origin/" + branch)])
        if kind == "story" and not (active or worker or finished):
            dates.extend(story_event_dates.get(item, []))
            prefix = f".factory/stories/{item}/tasks/"
            dates.extend(s.get("at") for rel, (part, _) in best.items() if rel.startswith(prefix)
                         for s in _steps(part))
            dates.extend(at for rel, at in history["dates"].items() if rel.startswith(prefix))
            part_branches = {f"task/{item}-{tid.strip('` ')}" for tid in task.rows(task.sections(plan_text))}
            part_branches.update(part.get("branch") or f"task/{item}-{STATE.fullmatch(rel)['task']}"
                                 for rel, (part, _) in best.items() if rel.startswith(prefix))
            dates.extend(merged_details.get(branch, {}).get("mergedAt") for branch in part_branches)
            dates.extend(at for part, times in timing_dates.items() if str(part).startswith(item + "/")
                         for at in times)
            dates.extend(branch_dates.get(ref) for branch in part_branches
                         for ref in (branch, "origin/" + branch))
        idle_since = (max((at for at in dates if _when(at)), key=_when, default=None)
                      or history["dates"].get(repo.state_path(item))) if not active and not worker and not finished else None
        test_runs = [e for e in active if e.get("kind") == "test"]
        tests = None
        if test_runs:
            current = test_runs[-1]
            tests = {"started_at": current.get("at"), "elapsed": elapsed(current.get("at"))}
            tests.update(next(({k: e[k] for k in ("done", "total") if e.get(k) is not None}
                               for e in reversed(activity) if e.get("run_id") == current["id"]
                               and e.get("event") == "progress"), {}))
        item_timings = timings_by_item.get(item, [])
        round_number = (worker.get("round") if worker and worker.get("round") is not None else
                        state.get("round", (activity or item_timings or [{}])[-1].get("round")))
        stages = []
        for name, step, kinds in (("Build", "worker round", ("work", "worker")),
                                  ("Tests", "test run", ("test",)), ("Review", "review", ("review",)),
                                  ("CI", "CI wait", ("ci",)), ("Merge", "merge", ())):
            records = [r for r in item_timings if round_number is not None
                       and r.get("round") == round_number and r.get("step") == step]
            live = [e for e in active if e.get("round") == round_number and e.get("kind") in kinds]
            outcome = records[-1].get("outcome") if records else None
            status = {"completed": "pass", "clean": "pass", "passed": "pass",
                      "failed": "fail", "blocked": "fail"}.get(outcome, outcome)
            end = (_when(records[-1].get("start")) if records else None)
            if end is not None and records[-1].get("seconds") is not None:
                end += timedelta(seconds=records[-1]["seconds"])
            else:
                end = None
            stages.append({"name": name, "status": status,
                           "started_at": records[0].get("start") if records else None,
                           "ended_at": end.isoformat() if end else None,
                           "seconds": sum(r.get("seconds") or 0 for r in records)
                           if any(r.get("seconds") is not None for r in records) else None})
            if live:
                stages[-1].update(status="running", started_at=live[0].get("at"), ended_at=None)
                stages[-1]["elapsed"] = elapsed(live[0].get("at"))
        # The initial close has no worker turn yet (stored as zero); people count from one.
        if round_number is not None:
            round_number = max(1, round_number)
        if worker and worker.get("round") is not None:
            worker["round"] = max(1, worker["round"])
        stage, receipt = (nextstep._item_readiness(item, state, top, checks, runs=active, pr=pr)
                          if kind != "story" and not finished else (state.get("status"), {}))
        if kind == "story" and not finished:
            stage = readiness.get(item, {}).get("stage", "planning")
        if worker and not finished:
            stage = ("planning" if kind == "story" else
                     "reviewing" if worker["kind"] == "review" else "working")
            if kind != "story":
                lines = nextstep._item(item, title, {**state, "status": stage}, top, tree, by_branch, {})
            else:
                lines = [f"A reader is reading {title}.", "Next: wait for the reader to finish"]
        stage = stage or "unknown"
        pending = (codex.record(top, item).get("question_id")
                   if any(e.get("event") == "worker question" for e in activity) else None)
        latest_review = next((e for e in reversed(activity) if e.get("event") == "review result"), {})
        for event in activity:
            event_kind = event.get("event")
            if event_kind == "run end":
                if event.get("kind") in ("ci", "forge"):
                    continue
                occurrence_kind, message = "run_finished", f"{event.get('kind', 'Run').capitalize()} finished"
            elif event_kind == "worker question" and event.get("id") == pending:
                occurrence_kind, message = "worker_question", event.get("question")
            elif (event_kind == "review result" and event == latest_review
                  and (event.get("outcome") == "failed" or findings)):
                occurrence_kind, message = "review_findings", "Review found problems" if findings else "Review failed"
            else:
                continue
            events.append({"id": event["id"], "kind": occurrence_kind, "title": message})
        if kind != "story" and stage == "ready" and (identity := review.get("id")):
            events.append({"id": identity + ":" + receipt["commit"], "kind": "ready_to_merge",
                           "title": "Ready to merge"})
        doc = (tree / "plans" / f"{item}.md" if kind == "story" and stage != "done" and tree
               and approval.waiting_digest(item, tree) else None)
        ci = {"status": {"pass": "green", "fail": "red", "running": "running"}.get(checks, "none")}
        if checks == "running":
            starts = [c.get("startedAt") for c in _rollup(pr or {}) if _when(c.get("startedAt")) and board_facts.busy(c)]
            ci["elapsed"] = elapsed(min(starts, key=_when)) if starts else None
        if checks == "fail" and any(board_facts.busy(c) for c in _rollup(pr or {})):
            ci["running"] = True  # a failed job beside a running one: the checks are not settled
        elif checks == "unknown" and any(e.get("kind") == "ci" for e in active):
            ci = {"status": "running", "elapsed": elapsed(next(e["at"] for e in active if e.get("kind") == "ci"))}
        status = ({"done": "Finished", "merged": "Finished", "planning": "Planning",
                   "waiting for approval": "Waiting for approval", "approved": "Approved",
                   "checks failed": "Checks failed"}.get(stage) or STATUS.get(stage, "Not started yet"))
        if finished and _when(finished_at):
            status += " on " + _day(_when(finished_at))
        if worker:
            status = {"build": "Worker", "read": "Plan read", "review": "Review"}.get(worker["kind"], "Worker") + " running"
            if worker.get("elapsed") is not None:
                status += " for " + time_records.plain(worker["elapsed"])
        elif tests:
            status = "Tests running"
            if tests.get("elapsed") is not None:
                status += " for " + time_records.plain(tests["elapsed"])
        idle_seconds = elapsed(idle_since)
        developer = board_facts.person(owner, names=names)
        people_pr = people_branches.get(branch) or pr or {}
        recorded_people = time_records.view_body(people_pr.get("body") or "")
        author = people_pr.get("author") or {}
        starter_name = None
        if author.get("login") and not author.get("name"):
            starter_name = (board_facts.person(recorded_people, field="started_by")["name"]
                            or _starters(top).get(repo.state_path(item)))
        starter = board_facts.person(author, starter_name, names=names)
        if not starter["name"]:
            starter = board_facts.person(recorded_people, field="started_by", names=names)
            if not starter["name"]:
                starter = board_facts.person(name=_starters(top).get(repo.state_path(item)))
        approver = board_facts.person(recorded_people, field="approved_by", names=names)
        if not approver["name"] and read_key:
            approver = board_facts.person(approval.author(top, read_key), names=names)
        data = time_records.combined(top, item, state, (pr or {}).get("body") or "",
            events=activity, timings=item_timings, ended_at=finished_at if finished else None, snapshot=snapshot,
            dependency_phase=item_time.dependency_phase(item, readiness))
        usage_fields: Item = {}
        if not summary:
            raw_usage = None if kind == "story" else item_usage.board_item_usage(activity, data.get("usage"))
            summarized_usage = item_usage.summarize(raw_usage)
            usage_fields = {
                "_usage_record": raw_usage,
                "usage": summarized_usage,
                "automation_seconds": summarized_usage["automation_seconds"],
            }
        return {"id": item, "kind": kind, "title": title, "stage": stage, "status": status,
                "started_by": starter["name"], "started_by_login": starter["login"],
                "approved_by": approver["name"], "approved_by_login": approver["login"],
                "developer": developer["name"], "developer_login": developer["login"],
                "owner": owner,
                "outcome": " ".join(str(state.get("outcome") or "").split()) or None if kind == "story" else None,
                "took": [("Checks" if s["name"] == "CI" else s["name"]) + ": "
                         + time_records.plain(_stage_seconds(s)) for s in stages
                         if _stage_seconds(s) is not None],
                "activity": {"status": "running", "action": active[-1].get("kind")} if active else
                            {"status": "running", "action": worker["kind"]} if worker else {"status": "idle"},
                "idle_since": idle_since, "idle_seconds": idle_seconds,
                "waits_on": lines[0] if not finished and not active and not worker and lines else None,
                "needs_person": not finished and bool(person_waits.setdefault(item, nextstep.person_waits(
                    top, item, state, stage, pr, readiness.get(item, {}).get("blocker")))),
                "stalled": bool(idle_seconds is not None and idle_seconds > 86400),
                "gates": {"plan_read": {"status": plan_read},
                          "review": {"status": "running"} if any(e.get("kind") == "review" for e in active) else
                              {"status": "blocked", "count": len(findings)} if nextstep.review.blocking(review) else
                              {"status": "clean" if review else "none"}, "ci": ci},
                "tests": tests,
                "approval": {"doc": doc.resolve().as_posix()} if doc else None,
                "worker": worker, "pr": {"number": (pr or {}).get("number"), "url": (pr or {}).get("url"),
                       "checks": checks, "failures": failures, "checked_at": (pr or {}).get("checks_fetched_at")},
                "findings": {"count": len(findings), "titles": [f["title"] for f in findings], "items": findings,
                             "dismissed": len(dismissed & set(range(1, len(review.get("findings", [])) + 1)))}, "round": round_number,
                "merged_by": board_facts.person(people_pr["mergedBy"], names=names) if people_pr.get("mergedBy") else None,
                "merged_at": finished_at if finished else None,
                "accounting_facts": [data[k] for k in ("state", "events", "timings")] + [data.get("summary")]
                                    if cache is not None and not finished else None,
                **{k: v for k, v in data.items() if k in ("item_time", "accounted", "accounting_start") or
                   ((kind != "story" or data["source"] != "local")
                    and k not in ("events", "timings", "state", "ended_at", "seen", "known", "summary", "usage"))},
                **usage_fields,
                "stages": stages, "occurrences": events, "next": board_facts.machine_next(lines),
                "children": []}

    items, children = {}, {}
    for rel, (state, where) in sorted(best.items(), key=lambda pair: bool(STATE.fullmatch(pair[0])["task"])):
        if rel in history["expired"]:
            continue
        match = STATE.fullmatch(rel)
        if match["fix"]:
            if state.get("kind") != "story-done":
                name = match["fix"]
                items[name] = row(name, "fix", state.get("why") or "A small fix", state, where)
        elif match["task"]:
            key, tid = match["key"], match["task"]
            plan_where = trees.get(f"story/{key}") or best.get(repo.state_path(key), ({}, where))[1]
            text = (_read(top, plan_where, f"plans/{key}.md", history)
                    if key in completed or story.plan_ref(top, key, history) == landed
                    else story._plan(top, key, history=history))
            title, position = board_facts.part_identity(top, key, tid, text, where, history)
            part = row(f"{key}/{tid}", "task", title, state, where)
            if part["stage"] == "merged" and position:
                part["part_position"] = position
            children.setdefault(key, []).append(part)
        else:
            key = match["key"]
            completion = history["stories"].get(key, {})
            if state.get("status") != "done" and completion.get("status") == "done":
                state = completion
            text = _read(top, trees.get(f"story/{key}", where), f"plans/{key}.md", history)
            title = state.get("title") or next((s.removeprefix("# ") for s in text.splitlines()
                                                if s.startswith("# ")), "A story with no title yet")
            items[key] = row(key, "story", title, state, where)
    for key, parts in children.items():
        if key not in items:
            items[key] = row(key, "story", next((s[2:] for s in _read(top, trees.get(f"story/{key}", landed), f"plans/{key}.md", history).splitlines() if s.startswith("# ")), "A story with missing state"), {}, landed)
        items[key]["children"] = parts
        running = next((part for part in parts if part["activity"]["status"] == "running"
                        or part["gates"]["ci"]["status"] == "running"), None)
        if running and items[key]["stage"] != "done":
            items[key].update(activity={"status": "running", "action": running["activity"].get("action", "ci")},
                              idle_since=None, idle_seconds=None, waits_on=None, stalled=False)
    for key, state in roadmap.items():
        if key not in items and repo.state_path(key) not in history["expired"]:
            items[key] = row(key, "story", state.get("title") or "A story with no title yet",
                             completed.get(key, {}), landed)
    for key, item in items.items():
        if item["kind"] != "story" or item["stage"] == "done":
            continue
        for tid, spec in task.rows(task.sections(story._plan(top, key, history=history))).items():
            timed = f"{key}/{tid}" in readiness.get(key, {}).get("dependency_events", {})
            if ((task.developer(spec) or owners.get(key) or timed) and repo.state_path(f"{key}/{tid}") not in history["expired"]
                    and not any(child["id"] == f"{key}/{tid}" for child in item["children"])):
                child = row(f"{key}/{tid}", "task", spec.get("Name") or tid, {}, landed)
                child.update(stage="unstarted", next=board_facts.machine_next(["Next: forge next"]))
                item["children"].append(child)
    older_parts: dict[str, list[Item]] = {}
    older_part_usages: dict[str, list[Item | None]] = {}
    older = [(rel, state, match["key"], match["task"], state.get("branch") or f"task/{match['key']}-{match['task']}")
             for rel, (state, _) in best.items() if rel in history["expired"]
             and (match := STATE.fullmatch(rel))["task"] and match["key"] in items]
    for rel, state, key, tid, branch in older:
        if rel in merged or branch in merged_prs or key in completed:
            state = {**state, "status": "merged"}
        part_events = by_item.get(f"{key}/{tid}", [])
        combined = time_records.combined(
            top, f"{key}/{tid}", state, by_branch.get(branch, {}).get("body") or "",
            events=part_events, timings=timings_by_item.get(f"{key}/{tid}", []),
            ended_at=by_branch.get(branch, {}).get("mergedAt") or state.get("finished") or history["dates"].get(rel), snapshot=snapshot)
        older_parts.setdefault(key, []).append(combined)
        if not summary:
            older_part_usages.setdefault(key, []).append(
                item_usage.board_item_usage(part_events, combined.get("usage")))
    notes_by_story = {key: _read(top, landed if key in completed else story.plan_ref(top, key, history),
                                 f"plans/{key}.read.md", history)
                      for key, current in items.items() if not summary and current["kind"] == "story"}
    past_notes = history["past notes"]  # read with every plan read, in the same one git process
    for key, notes in notes_by_story.items():
        current = items[key]
        current["read_rounds"] = _read_rounds(notes)
        read_rounds = board_facts.read_history(notes, past_notes)
        started = _step(best.get(repo.state_path(key), ({}, landed))[0], "start")
        # Union the story's own history with its parts so overlapping time is counted once.
        own = [current] if current.get("intervals") else []
        current.update(time_records.story([*own, *current["children"], *older_parts.get(key, [])], read_rounds,
                                          unfinished=current["stage"] != "done",
                                          started_at=started.isoformat() if started else None,
                                          finished_at=completed.get(key, {}).get("finished")))
        current["item_time"] = item_time.story_account(
            [current, *current["children"], *older_parts.get(key, [])], read_rounds,
            end=_when(current["merged_at"]) if current["stage"] == "done" else snapshot,
            approval_pending=readiness.get(key, {}).get("stage") == "waiting for approval")
        saved_read_usage = item_usage.parse_read_usage(story._record(notes)[0].get("usage"))
        own_read_usage = item_usage.board_item_usage(
            by_item.get(key, []), saved_read_usage, is_read_snapshot=True)
        story_usage = item_usage.summarize(item_usage.combine_usages(
            own_read_usage,
            *(child.get("_usage_record") for child in current["children"]),
            *older_part_usages.get(key, []),
            incomplete_history=bool(read_rounds and own_read_usage is None),
        ))
        current["usage"] = story_usage
        current["automation_seconds"] = story_usage["automation_seconds"]
    maps = []
    active_parts = {p["id"]: p for parts in children.values() for p in parts if p["stage"] != "unstarted"}
    for rel, (state, where) in best.items():
        match = STATE.fullmatch(rel)
        if not match["key"] or match["task"]:
            continue
        key = match["key"]
        text = (_read(top, trees.get(f"story/{key}", where), f"plans/{key}.md", history)
                if key in completed or story.plan_ref(top, key, history) == landed
                else story._plan(top, key, history=history))
        specs = task.rows(task.sections(text))
        parts = []
        for tid, spec in specs.items():
            tid = tid.strip("` ")
            item = f"{key}/{tid}"
            waits = task.waits_for(item, plan_scope.after_parts(top, key, spec, specs, history))
            current = active_parts.get(item, {})
            task_state = {} if key in completed else nextstep._task(top, key, tid, trees, merged_prs, history)
            waits = list(dict.fromkeys(waits + readiness.get(key, {}).get("waits", {}).get(tid, [])))
            status = ("Merged" if key in completed or task_state.get("status") == "merged" else
                      "Running" if current.get("activity", {}).get("status") == "running"
                      or current.get("worker") or current.get("tests")
                      or current.get("gates", {}).get("ci", {}).get("status") == "running" else
                      "Waiting" if current else readiness.get(key, {}).get("parts", {}).get(tid, "Not started"))
            parts.append({"id": item, "title": spec.get("Name") or "A part with no name yet",
                          "owner": task.developer(spec) or task.owner(text),
                          "status": readiness.get(key, {}).get("stacked", {}).get(tid, status), "waits_for": waits})
        phase = ("done" if key in completed else
                 readiness.get(key, {}).get("stage", "planning"))
        if items.get(key, {}).get("worker"):
            phase = "planning"
        if key in items and not items[key].get("worker") and phase in ("building", "ready to merge"):
            finished_parts = sum(p["status"] == "Merged" for p in parts)
            ready_parts = sum(active_parts.get(p["id"], {}).get("stage") == "ready" for p in parts)
            items[key]["status"] = ("Ready to merge" if phase == "ready to merge" else
                "Approved; no part has started yet" if not children.get(key) and not finished_parts else
                f"In progress: {finished_parts} of {len(parts)} parts finished"
                + (f", {ready_parts} ready to merge" if ready_parts else ""))
            items[key]["stage"] = phase
        maps.append({"id": key, "title": items.get(key, {}).get("title") or state.get("title")
                     or "A story with no title yet", "owner": task.owner(text),
                     "parts": parts, "stage": phase, "planned": bool(parts)})
    mapped = {m["id"] for m in maps}
    maps.extend({"id": s["key"], "title": s.get("title") or "A story with no title yet",
                 "owner": None,
                 "parts": [], "stage": "done" if s["key"] in completed else "needs a spec", "planned": False}
                for s in roadmap.values() if s["key"] not in mapped)
    order = list(roadmap)  # roadmap order; stories off the roadmap keep theirs, after it
    maps.sort(key=lambda entry: order.index(entry["id"]) if entry["id"] in roadmap else len(order))
    part_titles = {part["id"]: part["title"] for entry in maps for part in entry["parts"]}
    for parent in items.values():
        for item in [parent, *parent["children"]]:
            item.pop("accounted", None)
            item.pop("accounting_start", None)
            item.pop("accounting_facts", None)
            item.pop("_usage_record", None)
            if item["waits_on"]:
                item["waits_on"] = re.sub(r"(?<![\w/-])[A-Z][A-Z0-9-]*/[A-Z0-9][A-Z0-9-]*(?![\w/-])",
                    lambda match: part_titles.get(match[0], "A part with no name yet"), item["waits_on"])
    for entry in maps:
        if entry["stage"] == "needs a spec" and not items[entry["id"]].get("worker"):
            items[entry["id"]].update(stage="needs a spec", status="Not started yet")
    team = board_facts.team(top, history, items, maps, best, completed, github, readiness, person_waits, names)
    fixes = [{"id": row["id"], "title": row["title"], "waits_for": [], "running": row["activity"]["status"] == "running"
              or bool(row.get("worker")) or row["gates"]["ci"]["status"] == "running",
              "started_on": next((on for on in [best.get(repo.state_path(row["id"]), ({}, None))[0].get("stacked_on")]
                                  if "/" in str(on)), None)}  # stacked on a story part, not on a fix
             for row in items.values() if row["kind"] == "fix" and row["stage"] not in ("merged", "done")]
    if fixes:
        maps.insert(0, {"id": "fixes", "kind": "fixes", "title": "Fixes", "parts": fixes, "planned": True})
    board_graph.place(maps)
    recent = [{"time": e.get("at"), "item": e.get("item"), "line": review_cause.event_line(e)}
              for e in recorded if e.get("kind") != "forge"
              and e.get("event") in ("run start", "run end", "review result", "worker question")][-20:]
    time_records.save_body_validation(top)
    root = repo_root(top)
    return {"version": __version__, "repo_root": root, "repo_name": _repo_name(root),
            **({} if summary else {"daily_start_to_merge": time_records.daily_median(list(items.values()), viewer=viewer)}),
            **releases.collect(top, history, maps, items, tag_refs),
            "known_issues": known_issues.collect(top, {
                "/".join(filter(None, (match["key"] or match["fix"], match["task"]))): (state, where)
                for rel, state, where in (
                    [(rel, state, where) for rel, (state, where) in best.items() if rel not in merged]
                    + [(rel, state, where) for rel, state, where in history["copies"] if where == landed])
                if (match := STATE.fullmatch(rel))}, landed),
            "viewer": viewer, "signoff": nextstep.signoff(top, configuration(top)),
            "items": list(items.values()),
            "queue": workqueue.rows(top, history, github, prs,
                                    any(entry["reason"] == "failed run" for entry in team["needs_you"])),
            "dependency_maps": maps, "team": team, "events": recent,
            "review_repeats": review_cause.summary(recorded, timings),
            "escapes": escapes.collect(top, history),
            "lanes": machine.view(read_only=True), "machine": machine.load()}
