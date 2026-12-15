"""`forge board`: the facts behind the live board page (board_server.py) and `--json`: each story's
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

from forge import __version__, approval, board_facts, board_graph, codex, item_time, machine, native, plan_scope, repo, review_skip, story, task

COMMANDS = [{
    "words": "board", "run": "board", "changes_state": False,
    "help": "Open the live board page on this computer",
    "args": [(('--json',), {"action": "store_true", "help": "Print the machine view"}),
             (('--out',), {"metavar": "PATH", "help": "write every item's facts here as JSON instead"})],
    "position": 60,
    "listing": "| `forge board` | Opens the live board page on this computer; stops after 30 minutes with no page open or Ctrl-C (`--out <path>` writes every item's facts as JSON instead) |",
}]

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


def board(args: Any) -> int:
    from forge import known_issues

    top = repo.root()
    with repo.command_cache(snapshot=True):
        repo.forge_dir(top)
        repo.default_branch(top)
        def local_history():
            from forge import backfill, time_records
            _event_history(top)
            for pr in backfill.people(top):
                time_records.view_body(pr.get("body") or "")
            reads[1].result()
            known_issues.inventory(top)
        with ThreadPoolExecutor(max_workers=4) as pool:
            if args.json:
                reads = pool.submit(_machine_prs, top), pool.submit(board_facts.prs, top)
                local = pool.submit(local_history)
            if (args.json or args.out) and repo.fetch_tags(cwd=top, prune=True).returncode:
                print("Could not refresh work from GitHub; showing the local git records.", file=sys.stderr)
            if args.json:
                view = machine_board(top, reads=reads)
                local.result()
                print(json.dumps(view))
                return 0
    if not args.out:
        from forge import board_server
        return board_server.serve(top)
    out = Path(args.out)  # every item, finished ones included: what the live page's other pages read
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(json.dumps(machine_board(top, trim=False)).encode("utf-8"))  # same bytes on Windows
    print(f"Wrote the board to {out}")
    return 0


def repo_root(top: Path) -> str:
    """The main worktree identifies a repo across all of its worktrees."""
    return str(Path(story.worktree_entries(top)[0]["worktree"]).resolve())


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


def _rollup(pr: Item) -> list[Item]:
    try:
        commit = pr["commits"]["nodes"][-1]["commit"]
        if not pr.get("headRefOid") or commit.get("oid") != pr["headRefOid"]:
            return []
        nodes = commit["statusCheckRollup"]["contexts"]["nodes"]
        return [{**n, "startedAt": n.get("createdAt")} if n.get("__typename") == "StatusContext" else n
                for n in nodes if isinstance(n, dict)] if isinstance(nodes, list) else []
    except (KeyError, TypeError, IndexError):
        return []


def _event_history(top: Path) -> tuple[list[Item], dict[str, list[Item]]]:
    def read():
        from forge import event_log
        recorded, by_item = event_log.read(top), {}
        for event in recorded:
            by_item.setdefault(event.get("item"), []).append(event)
        return recorded, by_item
    return repo.command_fact("board events", top, read)


def active_runs(top: Path, item: str, activity: list[Item] | None = None,
                round_number: int | None = None) -> list[Item]:
    if activity is None:
        activity = _event_history(top)[1].get(item, [])
    ended = {e.get("run_id") for e in activity if e.get("event") == "run end"}
    runs = []
    for event in activity:
        if (event.get("event") != "run start" or event.get("id") in ended
                or round_number is not None and event.get("round") is not None
                and event["round"] != round_number):
            continue
        kind = event.get("kind")
        if kind == "forge":  # Close and recovery measure time without reserving the item.
            continue
        if kind in ("work", "worker") and not native.worker_alive(top, item, kind, event.get("round")):
            continue
        if kind in ("test", "read") and not item_time.live_step(item, event, activity, item_time.live_lanes(top)):
            continue
        runs.append(event)
    return runs


@repo.command_cache(snapshot=True)
def machine_board(top: Path, history: Item | None = None, trim: bool = True, cache: Item | None = None,
                  reads: tuple[Any, Any] | None = None, *, summary: bool = False,
                  time_sources: dict[str, tuple[Item, str, str]] | None = None) -> Item:
    """Stories and fixes, with tasks one level down. No invented run times or occurrence ids.
    `trim` leaves out work finished more than seven days ago; the page keeps it. With the live page's
    `cache`, only rows whose inputs changed are derived again, listed in `cache["rebuilt"]`."""
    from forge import backfill, intake, known_issues, nextstep, releases, time_records, workqueue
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
    files = [] if cache is None else [  # Forge's per-item records: locks, turn logs, approvals
        (path.relative_to(forge_files).as_posix(), path.stat().st_mtime_ns)
        for path in forge_files.rglob("*") if path.is_file()]
    docs = {} if cache is None else {name: repo.blob_hash(text) for name, text in history.get("docs", {}).items()}
    local = [] if cache is None else [entry for entry in cache.get("local", [])  # records and plans on disk
                                      if entry[1] not in ("forge.toml", "plans/roadmap.json")]
    starters = {} if cache is None else _starters(top)

    def row(item: str, kind: str, title: str, state: Item, where: Path | str) -> Item:
        own = item.split("/")[0]
        observed = readiness.get(own, {}).get("dependency_events", {}).get(item)
        if cache is None:
            return derive(item, kind, title, state, where, observed)
        # ponytail: substring matches can rebuild extra rows (SHOP-1 in SHOP-10).
        # Include readiness observations because a different story can release this part.
        inputs = json.dumps([
            observed,
            # A story's next step reads the default branch, so a story row also rebuilds when it moves.
            item, kind, title, state, str(where), tips.get(str(where)) if where != landed else None,
            tips.get(landed) if kind == "story" else None, [entry for entry in local if own in entry[0] + entry[1]],
            [(name, blob) for name, blob in docs.items() if own in name],
            completed.get(own), starters.get(repo.state_path(item)), people,
            [(branch, pr) for branch, pr in people_branches.items() if own in branch],
            [(ref, tip) for ref, tip in tips.items() if own in ref],
            [(branch, pr) for branch, pr in by_branch.items() if own in str(branch)],
            sorted(rel for rel in merged if own in rel), [(rel, at) for rel, at in history["dates"].items() if own in rel],
            [(rel, part) for rel, (part, _) in best.items() if own in rel],
            [(name, e) for name, e in by_item.items() if own in str(name)],
            [(name, t) for name, t in timings_by_item.items() if own in str(name)],
            [f for f in files if own in f[0]], [lane for lane in lanes.values() if own in str(lane.get("item"))]], sort_keys=True, default=str)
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
                    and k not in ("events", "timings", "state", "ended_at", "seen", "known", "summary"))},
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
    older = [(rel, state, match["key"], match["task"], state.get("branch") or f"task/{match['key']}-{match['task']}")
             for rel, (state, _) in best.items() if rel in history["expired"]
             and (match := STATE.fullmatch(rel))["task"] and match["key"] in items]
    # An unfinished story's parts merged before the weekly searches still bring their records.
    if needed := {branch for _, _, key, _, branch in older if branch not in by_branch and key not in completed}:
        by_branch.update({branch: pr for branch, pr in board_facts.merged_before_weeks(top, needed).items()
                          if branch not in by_branch})
    for rel, state, key, tid, branch in older:
        if rel in merged or branch in merged_prs or key in completed:
            state = {**state, "status": "merged"}
        older_parts.setdefault(key, []).append(time_records.combined(
            top, f"{key}/{tid}", state, by_branch.get(branch, {}).get("body") or "",
            events=by_item.get(f"{key}/{tid}", []), timings=timings_by_item.get(f"{key}/{tid}", []),
            ended_at=by_branch.get(branch, {}).get("mergedAt") or state.get("finished") or history["dates"].get(rel), snapshot=snapshot))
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
    event_lines = {"run start": "started", "run end": "finished", "review result": "Review "}
    recent = [{"time": e.get("at"), "item": e.get("item"), "line":
               " ".join((e.get("question") or "Worker asked a question").split()) if e.get("event") == "worker question" else
               "Review " + review_skip.label(e) if e.get("event") == "review result" else
               {"work": "Worker", "worker": "Worker", "ci": "Checks", "read": "Plan read",
                "test": "Tests", "review": "Review"}.get(e.get("kind"), "Run") + " " + event_lines[e["event"]]}
              for e in recorded if e.get("kind") != "forge" and e.get("event") in (*event_lines, "worker question")][-20:]
    time_records.save_body_validation(top)
    return {"version": __version__, "repo_root": repo_root(top),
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
            "lanes": machine.view(read_only=True), "machine": machine.load()}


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
        completed = history["stories"][key] if key in history["stories"] else story.completed(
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
                previous = story._record(text)[0].get("notes_seen")
                if not previous or previous in seen:
                    continue
                seen.add(previous)
                pending.append(previous)
    return texts


def _machine_history(top: Path, *, queue: bool = False) -> Item:
    """A fresh bulk read: omit old completions before any per-item command work."""
    landed = story.landed_ref(top)
    cutoff = (_when(repo.now()) or datetime.now(timezone.utc)) - timedelta(days=7)
    newest, first = board_facts.merge_dates(top, landed)
    history: Item = {"landed": landed, **(board_facts.queue_history(top, landed, newest, first, cutoff) if queue else {})}
    copies = _copies(top, landed, history)
    dates = {rel: at.isoformat() for rel, (_, date) in newest.items()
             if STATE.fullmatch(rel) and (at := _when(date)) is not None}
    messages = board_facts.task_outcomes(top, landed, newest)
    landed_states = {rel: state for rel, state, where in copies if where == landed}
    states = {STATE.fullmatch(rel)["key"]: state for rel, state in landed_states.items()
              if STATE.fullmatch(rel)["key"] and not STATE.fullmatch(rel)["task"]}
    history.update(copies=copies, stories=states, dates=dates, messages=messages, states=landed_states)
    for key in states:
        states[key] = story.completed(top, key, landed, history)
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
    trees = story.worktrees(top)
    parsed: dict[str, Item] = {}  # most copies match; a shared state is never changed in place
    landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
    listing = repo.git("for-each-ref", "--format=%(refname) %(tree) %(objectname)",
                       *(f"refs/remotes/origin/{prefix}" for prefix in PREFIXES),
                       *(("refs/heads/story/", "refs/heads/task/") if history is not None else ()),
                       *(f"refs/heads/{branch}" for branch in trees if branch.startswith(PREFIXES)), landed_ref, cwd=top)
    refs = {line.split()[0]: line.split()[1] for line in listing.splitlines()}
    if history is not None:
        history["tips"] = {line.split()[0]: line.split()[2] for line in listing.splitlines()}
    refs[landed] = refs.pop(landed_ref)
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
    state_files = {tree: {rel: blob for rel, blob in sorted(files.items()) if STATE.fullmatch(rel)}
                   for tree, files in snapshots.items()}
    # Bulk Git supplies clean state; changed and untracked state still needs fresh disk reads.
    def changed_files(path: Path) -> set[str]:
        return set(repo.git("diff", "HEAD", "--name-only", "--no-renames", "-z",
                            "--", ".factory", cwd=path).split("\0"))

    work = [(branch, path) for branch, path in trees.items() if branch.startswith(PREFIXES)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        changes = dict(zip((path for _, path in work), pool.map(changed_files, (path for _, path in work))))
    for branch, path in work:
        saved = state_files.get(refs.get(f"refs/heads/{branch}"), {})
        changed = changes[path]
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
                    text = (path / rel).read_text(encoding="utf-8")
                    if text not in parsed:
                        parsed[text] = repo.without_size_stop(story.json_of(text))
                    state = parsed[text]
                found.append((rel, state, path))
    seen_states = set()
    for ref, tree in refs.items():
        if ref == landed or ref.startswith("refs/remotes/"):
            for rel, blob in state_files[tree].items():
                if ref == landed or (rel, blob) not in seen_states:
                    seen_states.add((rel, blob))
                    found.append((rel, blobs[blob], ref))
    if history is not None:
        history["worktrees"] = trees
        history["ref_states"] = {ref: {rel: blobs[blob] for rel, blob in state_files[tree].items()}
                                 for ref, tree in refs.items()}
        history["docs"] = {f"{alias}:{rel}": texts[blob] for ref, tree in refs.items()
                           for alias in (ref, ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"))
                           for rel, blob in snapshots[tree].items() if rel not in state_files[tree]}
        # The doc each plan read saw, for "changed since the read": one git process for all of them.
        seen = list(dict.fromkeys(h for text in dict.fromkeys(history["docs"].values())
                                  for h in map(story._record(text)[0].get,  # pyright: ignore[reportPrivateUsage]
                                               ("read_hash", "notes_seen")) if h))
        history["past notes"] = _blob_texts(top, seen, follow_notes=True)
        for blob, text in history["past notes"].items():
            repo.command_fact(("read blob", blob), top, lambda text=text: text)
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
    return story.show(top, where, rel) or ""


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
    record, body = story._record(notes)  # pyright: ignore[reportPrivateUsage]
    rounds = []
    for number, text in re.findall(r"^## Round (\d+)[ \t]*\n(.*?)(?=^## Round \d|\Z)", body, re.M | re.S):
        findings = []
        for finding in story._findings(text).values():  # pyright: ignore[reportPrivateUsage]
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


def _when(text: Any) -> datetime | None:
    return _parsed_time(str(text))


@functools.lru_cache(maxsize=8192)
def _parsed_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    except ValueError:
        return None


def _took(delta: timedelta) -> str:
    from forge.time_records import plain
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
