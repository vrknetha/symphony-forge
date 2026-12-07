"""`forge next` and the session-start context hook: where things stand, and the exact next commands.

It reads each story from its own worktree (or from the default branch once it landed), each task
from its worktree (merged once its state is on the default branch) and each fix from its worktree.
A spec's success check is read from the default branch as landed, and listed first. With nothing
in progress, it sends each new idea through forge start.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from forge import (agychat, approval, board, board_facts, close, codex, contextsize, gaps, githooks, ideas, machine, migration_warnings,
                   intake, journey, land, native, owner_choices, read_notes, records, release_notes, repo, review, routing, spotted, stops, story, score, task, time_records, upgrade)
from forge.read_notes import read_loop as _read_loop
from forge.task import _merged, _started, can_start, developer, github_login, owner, sections, start_base, unbuilt_fix, waits_for
from forge.task import rows as task_rows

COMMANDS = [
    {
        "words": "next", "run": "next_step", "changes_state": False,
        "help": "Say where things stand and give the exact next command",
        "args": [(("--wait",), {"action": "store_true", "help": "Wait for new stops, merges, and failures"}), (("--offline",), {"action": "store_true", "help": "Show local runner status and saved owner stops"})], "position": 50,
        "listing": "| `forge next [--wait \\| --offline]` | Shows current GitHub status, waits for new stops, merges, and failures, or shows local runner status and saved owner stops |",
    },
    {
        "words": "hook context", "run": "context_hook", "changes_state": False,
        "help": "Session start: print forge next and the story state",
        "args": [], "position": 240,
        "listing": "| `forge hook context` | Session start: prints `forge next` and the story's state |",
    },
    {
        "words": "hook handoff", "run": "handoff_hook", "changes_state": False,
        "help": "Before compaction: save forge next beside the agent's decisions and lessons",
        "args": [], "position": 245,
        "listing": "| `forge hook handoff` | Saves current state before context compaction |",
    },
]

GROUP_HELP = {
    "hook": "Internal: the one entry point that git hooks, host hooks and CI call",
}

# A task's or fix's status, as WORK and CLOSE write it: what it means and what to run next.
STATUS = {
    "started": ("{label} is started; its worker hasn't run yet.", "forge land {item}"),
    "working": ("A worker is building {label}.", "wait for it to finish, then forge close {item}"),
    "reviewing": ("{label} is being reviewed.", "wait for the review, then forge close {item}"),
    "fixing": ("Close stopped on {label}: {reason}.", "forge work {item}"),
    "waiting for checks": ("{label} is waiting for its checks.", "forge close {item}"),
    "checks failed": ("{label}'s checks failed.", "forge work {item}"),
    "conflict": ("{label} has a merge conflict.", "forge work {item}"),
    "ready": ("{label} is ready to merge.",
              "merge its pull request, then forge next"),
}

MUST_ANSWER_TOPICS = ("Sign-off person", "Demo workflow", "Users and roles",
                      "Existing systems", "Sign-in", "Personal data", "Production host")
ANSWER_TOPICS = (*MUST_ANSWER_TOPICS, "Data import", "Email or SMS", "Domain",
                 "Backups and uptime", "Log retention")
ANSWER_LINE = re.compile(r"^- [^:]+: (.+) \(([^(),]+), (\d{4}-\d{2}-\d{2})\)$")
LATER_LINE = re.compile(r"^- [^:]+: later, when (\S.*)$")


def parse_answers(top: Path) -> dict[str, list[tuple[str, str] | None]]:
    """Read topic entries from this checkout's answers section; None marks a malformed entry."""
    page = top / "docs/product/BRIEF.md"
    text = page.read_text(encoding="utf-8") if page.is_file() else ""
    found: dict[str, list[tuple[str, str] | None]] = {}
    in_answers = False
    for line in text.splitlines():
        line = line.rstrip()
        if line == "## Answers":
            in_answers = True
            continue
        if line.startswith("#") and re.match(r"^#{1,6} ", line):
            in_answers = False
        if not in_answers:
            continue
        topic = next((name for name in ANSWER_TOPICS
                      if line == f"- {name}" or line.startswith((f"- {name}:", f"- {name} "))), None)
        if topic is None:
            continue
        if line[2:].partition(":")[0] != topic:
            found.setdefault(topic, []).append(None)
            continue
        answer = ANSWER_LINE.fullmatch(line)
        later = LATER_LINE.fullmatch(line)
        if later:
            found.setdefault(topic, []).append(("later", ""))
        elif answer and answer[1].strip() and answer[2].strip():
            try:
                date.fromisoformat(answer[3])
            except ValueError:
                found.setdefault(topic, []).append(None)
            else:
                found.setdefault(topic, []).append((answer[1], answer[2]))
        else:
            found.setdefault(topic, []).append(None)
    return found


def open_must_answer_topics(top: Path) -> list[str]:
    """Topics that cannot be treated as one settled answer before client sign-off."""
    answers = parse_answers(top)
    return [topic for topic in MUST_ANSWER_TOPICS
            if len(answers.get(topic, [])) != 1 or answers[topic][0] is None
            or answers[topic][0][0] in ("ask the client", "later")]


def signoff(top: Path, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """The sign-off status line and the open items, each with the phrase that fixes it; after
    sign-off, the Before production list. Empty outside a prototype and once nothing is open."""
    from forge import open_decisions

    empty: dict[str, Any] = {"line": "", "open": []}
    if not repo.is_prototype(top, cfg):  # signed off: the gaps that remain before production
        # Only a client prototype reads git for them; other repos add no call.
        return gaps.listing(top) if cfg and cfg.get("repo") == "client" and cfg.get("stage") == "prototype" else empty
    if not journey.has_client_input(top):
        return empty
    answers = parse_answers(top)
    topics = open_must_answer_topics(top)
    personal = answers.get("Personal data", [])  # a placeholder cannot settle a regulated-data question
    if len(personal) == 1 and personal[0] and personal[0][0].strip().lower() == "not known yet":
        topics = [topic for topic in MUST_ANSWER_TOPICS if topic in (*topics, "Personal data")]
    names = [*topics, *(item["question"].rstrip("?. ") for item in open_decisions.items(top) if not item["missing"])]
    if not names:
        return empty
    # ponytail: the demo-step count joins this line once FORGE-ONEPLAN-1 records demo steps.
    who = answers.get("Sign-off person", [])
    signer = who[0][0].split(",")[0].strip() if "Sign-off person" not in topics and who and who[0] else ""
    parts = [f"{len(names)} open question{'s' * (len(names) != 1)}", *([f"signer {signer}"] if signer else [])]
    return {"line": f"Sign-off: {', '.join(parts)}",
            "open": [{"item": name, "say": f"The client answered {name}: <answer>"} for name in names]}


@repo.command_cache(snapshot=True)
def next_step(args: Any) -> int:
    top = repo.root()
    if getattr(args, "wait", False):
        return stops.wait_for_stop(top)
    from forge import doctor, fullrun

    if (top / "forge.toml").is_file():
        try:
            repo.config(top)
        except repo.Refused as refusal:
            if refusal.entry == repo.REFUSALS["added_work_min_gain"]:
                raise
    removed = doctor.tidy_finished(top)
    shown, version = release_notes.once(top)
    notice = native.coordinator_warnings(top) + upgrade.release_notice(top) + fullrun.notices(top) + shown
    # Populate shared facts before concurrent readers can race on their first lookup.
    repo.forge_dir(top)
    repo.default_branch(top)
    story.worktrees(top)
    # Other network reads run while the migration warning check refreshes Git refs.
    with ThreadPoolExecutor(max_workers=6) as pool:
        open_fields = "headRefName,headRefOid,body,url,isDraft"
        open_read = pool.submit(board_facts._listing, top, "open", fields=open_fields)
        github_read = pool.submit(board_facts.prs, top, fresh=True,
                                  merged_fields="headRefName",
                                  open_fields=open_fields, open_read=open_read)
        def checks():
            if open_read.result() == []:
                return []  # A complete empty inventory has no open PR checks to read.
            return board._machine_prs(top)
        pending = {"alerts": pool.submit(_failed_schedules, top),
                   "checks": pool.submit(checks), "github": github_read}
        activity = pool.submit(board._event_history, top)
        warning_read = pool.submit(migration_warnings.warnings, top)
        warnings = warning_read.result()
        history = board._machine_history(top)
        activity.result()
        facts = {name: future.result() for name, future in pending.items()}
    lines = warnings + stops.full_report(top, _report(top, history, schedules=True, numbers=True, facts=facts))
    lines += intake.missing_plan_lines(top, history) + machine.removed_part_lines(top, history)
    step = ([journey.step_line(top, _report_config(top, {}), history, idle=_idle(top)[0] in lines)]
            if (top / "forge.toml").is_file() else [])
    print("\n".join(owner_choices.first(top, step + notice + lines, (facts["github"] or {}).get("open", []))))
    if removed:
        print(f"Removed {removed} finished folders.")
    if version:
        release_notes.mark(top, version)
    return 0


def startable(top: Path) -> list[str]:
    """Parts offered by the same report as the context hook."""
    return [line.split()[4] for line in _report(top)
            if line.startswith("Next: forge task start ")]


@agychat.context
def context_hook(args: Any, payload: dict[str, Any]) -> int:
    if native.coordinator_hook(payload):
        return 0
    top = repo.root()
    if line := stops.startup_line(top, payload):
        print(line)
    # Short and offline: no GitHub or per-worktree settings. The step line stays in forge next.
    print("\n".join(_hotspots(top, {}, 3) + ideas.session_lines(top)
                     + [contextsize.handoff_hint(top) or "Run forge next for the full picture."]))
    _, heading, notes = (story.show(top, story.landed_ref(top), "docs/handover.md") or "").partition("## Decisions and lessons\n")
    if heading:
        print(heading + notes.split("\n## ", 1)[0].rstrip())
    return 0


def handoff_hook(args: Any) -> int:
    top = repo.root()
    path = repo.forge_dir(top) / "handoff.md"
    lines = _report(top)
    step = ([journey.step_line(top, _report_config(top, {}), idle=_idle(top)[0] in lines)]
            if (top / "forge.toml").is_file() else [])
    current = "\n".join(step + lines)
    temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                       prefix="handoff-", suffix=".tmp", delete=False)
    try:
        with temp:
            old = path.read_text(encoding="utf-8") if path.is_file() else ""
            heading = "## Decisions and lessons\n"
            notes = old[old.index(heading):] if heading in old else heading
            temp.write(f"# Forge handoff\n\n## Current state ({repo.now()[:10]})\n\n"
                       f"{current}\n\n{notes}")
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return 0


def _report(top: Path, history: dict[str, Any] | None = None,
            schedules: bool = False, numbers: bool = False,
            facts: dict[str, Any] | None = None,
            story_lines_by_key: dict[str, list[str]] | None = None) -> list[str]:
    """The lines `forge next` prints."""
    lines: list[str] = []
    fixes: list[tuple[dict[str, Any], list[str]]] = []
    parts: list[tuple[str, dict[str, Any]]] = []
    refusals: dict[Path, str] = {}
    # Only forge next asks GitHub for scheduled runs; hooks stay offline. An open fix for a
    # failed run shows its own lines under it.
    alerts = (facts["alerts"] if facts is not None else _failed_schedules(top)) if schedules else {}
    pinned: list[str] = []

    def claim(state: dict[str, Any]) -> list[str] | None:  # by the workflow file the fix's why names
        key = next((key for key in alerts if key in str(state.get("why") or "")), None)
        return alerts.pop(key) if key else None
    trees = story.worktrees(top)
    for branch, path in trees.items():
        if branch.startswith(board.PREFIXES):
            _report_config(path, refusals)
    # Bulk Git history is independent of the machine view's minute-long GitHub cache.
    github = (facts["github"] if facts is not None else board_facts.prs(top)) if history is not None else None
    if github is None and history is not None:  # the board's one try failed: unknown, no live call per item
        merged_prs, opened = set(), []
    elif github is None:
        merged_prs = {pr["headRefName"] for pr in _prs(top, "merged", "headRefName")} if trees else set()
        opened = _prs(top, "open", "headRefName,headRefOid,body,url,isDraft")
    else:
        merged_prs = {pr["headRefName"] for pr in board_facts.merged_prs(github)} if trees else set()
        opened = [pr for pr in github["open"] if isinstance(pr.get("headRefName"), str)]
    prs = {pr["headRefName"]: pr for pr in opened if isinstance(pr.get("url"), str)}
    if trees:
        prs.update({pr["headRefName"]: {**pr, **prs.get(pr["headRefName"], {})}
                    for pr in (facts["checks"] if facts is not None else board._machine_prs(top))
                    if isinstance(pr.get("headRefName"), str)})
    stories = _stories(top, history)
    if history is not None and any(
            rel in history["expired"] and (match := board.STATE.fullmatch(rel))["task"]
            and match["key"] in stories and stories[match["key"]][1].get("status") != "done"
            and (branch := state.get("branch") or f"task/{match['key']}-{match['task']}") not in merged_prs
            and branch not in prs
            for rel, state in history["states"].items()):
        merged_prs.update(board_facts.merged_before_weeks(top))
    story_lines, unassigned_starts = [], []
    promoted = {state["from_fix"] for _, state, _ in history["copies"] if state.get("from_fix")} if history else set()
    for key, (path, state, text) in sorted(stories.items()):
        if state.get("status") == "done":
            promoted.update(part["from_fix"] for name in task.rows(task.sections(text))
                            if re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", name)
                            and (part := _task(top, key, name, trees, merged_prs, history, prs)).get("from_fix"))
            continue
        title = state.get("title") or key
        readiness: dict[str, Any] = {}
        found, tasks = _story(top, key, path, text, title, trees, merged_prs, prs, refusals, history, readiness)
        if story_lines_by_key is not None:
            story_lines_by_key[key] = found
        parts.extend((f"{key}/{state['branch'].removeprefix(f'task/{key}-')}", state)
                     for state in tasks if state.get("branch"))
        if history is not None:
            history.setdefault("story advice", {})[key] = found, readiness
        promoted.update(state["from_fix"] for state in tasks if state.get("from_fix"))
        assignments = {f"{key}/{tid}": developer(row) or owner(text)
                       for tid, row in task.rows(task.sections(text)).items()}
        ready = {line: assignments.get(match[1]) for line in found
                 if (match := re.match(r"Next: forge task start (\S+)(?:\s|$)", line))}
        login = github_login(top) if any(ready.values()) else None
        mine = bool(login and any(assigned and assigned.casefold() == login.casefold()
                                 for assigned in ready.values()))
        if mine:
            unassigned_starts += [line for line, assigned in ready.items() if not assigned]
            found = [line for line in found if line not in ready or ready[line]]
        story_lines.append((not mine, found))
    for _, found in sorted(story_lines, key=lambda entry: entry[0]):
        lines += found
    lines += unassigned_starts
    for branch, path in sorted(trees.items()):
        kind, _, name = branch.partition("/")  # forge/<name> is migrate's fix
        state = (repo.read_state(name, path) if kind in ("fix", "forge")
                 and re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) else None)
        if state is not None:
            state = at_ref(top, name, state, prs.get(branch))
            if state.get("status") == "dropped" or name in promoted:
                continue
            if history is not None and repo.state_path(name) in history["expired"]:
                continue
            if branch in merged_prs:
                state = {**state, "status": "merged"}
            found = _item(name, f"The fix {name}", state, top, path, prs, refusals)
            fixes.append((state, found))
            if alert := branch not in merged_prs and claim(state):
                pinned += alert[:-1] + found
            else:
                lines += found
    pushed = [ref.removeprefix("refs/remotes/origin/") for ref in branch_tips(top)
              if ref.startswith(("refs/remotes/origin/fix/", "refs/remotes/origin/forge/"))]
    landed = story.landed_ref(top)
    for branch in sorted(set(prs) | set(pushed)):  # a fix started elsewhere, with no worktree here
        kind, _, name = branch.partition("/")
        if (branch in trees or branch in merged_prs or kind not in ("fix", "forge")
                or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
                or history is not None and repo.state_path(name) in history["expired"]
                or (repo.state_path(name) in history["states"] if history is not None  # merged
                    else story.show(top, landed, repo.state_path(name)) is not None)):
            continue
        if state := remote_state(top, name, branch, prs.get(branch), history):
            if state.get("status") == "dropped" or name in promoted:
                continue
            found = _item(name, f"The fix {name}", state, top, None, prs, refusals)
            fixes.append((state, found))
            if alert := claim(state):
                pinned += alert[:-1] + found
            else:
                lines += found
    lines += owner_choices.documents(top, trees)
    quiet = not lines and not pinned
    lines = _refresh(top, trees) + (lines or ([] if pinned else _idle(top))) + intake.offer_lines(top)
    if (top / "forge.toml").is_file():
        cfg = _report_config(top, refusals)
        if cfg["repo"] == "client":
            from forge import open_decisions

            lines += open_decisions.due_lines(top)
        shown = signoff(top, cfg)
        if shown["line"]:  # the checklist waits until nothing else is in progress
            notice = [shown["line"], *(f'- {row["item"]}. Say: "{row["say"]}"' for row in shown["open"]
                                       if quiet or shown["line"].startswith(gaps.HEADING))]
            lines = notice + lines if len(trees) > 1 else lines + notice
    if _needs_demo_address(top):
        lines += ["Next: connect the repo on our deploy platform, pick a subdomain, and record its "
                  "address in docs/product/BRIEF.md under ## Demo as - Address: <url>."]
    # Appended statistics never enter machine_next's first line or command.
    if (history is None or numbers) and repo.now()[:10] >= board.CHECK_DATE:
        lines.append(board.numbers_line(top, _report_config(top, refusals)["checks"]))
    lines += [f"{path}: {reason}" for path, reason in refusals.items()]
    build = []
    if ((top / "forge.toml").is_file() and cfg["repo"] == "client"
            and not any(line.startswith("Next: git worktree remove ") for line in lines)
            and not repo.is_prototype(top, cfg) and not records.constitution(top)):
        ongoing = next((found for state, found in fixes
                        if found and state.get("status") not in ("merged", "done")
                        and re.search(r"\b(?:constitution|prototype plan)\b",
                                      f"{state.get('why', '')} {state.get('done_when', '')}", re.I)), [])
        build = ["Before its next story, this app needs its approved constitution.",
                 *(ongoing or ["Next: " + story.REFUSALS["constitution"][1]])]
        lines = [line for line in lines if line not in ongoing]
        pinned = [line for line in pinned if line not in ongoing]
        # A live app without a sign-off keeps its existing advice order.
        if not ongoing and repo.is_prototype(top, {**cfg, "stage": "prototype"}):
            lines += build
            build = []
    item_states = dict(parts)
    item_states.update((f"The fix {state['branch'].partition('/')[2]}", state)
                       for state, _ in fixes if state.get("branch"))
    report = (build + _due(top, history) + pinned + [line for alert in alerts.values() for line in alert]
            + _overlaps(top, list(item_states.items()), prs, (history or {}).get("states", {}))
            + lines + ideas.next_lines(top, history))
    ready = [(index, report[index - 1].split(" is ready to merge", 1)[0].removeprefix("The fix "), line)
             for index, line in enumerate(report) if line.startswith(("Next: forge merge ", "Next: merge "))
             and index and " is ready to merge" in report[index - 1]]
    ready = [(index, item, line) for index, item, line in ready
             if at_ref(top, item, state := item_states.get(item, item_states.get(f"The fix {item}", {})),
                       prs.get(state.get("branch", ""))).get("status") in land.IN_CLOSE]
    if (len(ready) >= 2 and (pin := _report_config(top, refusals).get("version"))
            and not repo._older(pin.removeprefix("v"), "1.2.43")):
        commands = {line for _, _, line in ready}
        report = [line for line in report if line not in commands]
        report.insert(ready[0][0], "Next: forge land " + " ".join(item for _, item, _ in ready))
    from forge import runner

    return report + machine.capacity_lines() + runner.next_action(report) + _hotspots(top, trees)


def _overlaps(top: Path, items: list[tuple[str, dict[str, Any]]],
              prs: dict[str, dict[str, Any]], landed: dict[str, Any]) -> list[str]:
    changed, lines = [], []
    for label, state in items:
        if (state.get("status") in ("merged", "done", "dropped")
                or repo.state_path(label.removeprefix("The fix ")) in landed):
            continue
        branch = state["branch"]
        ref = review_ref(top, branch, prs.get(branch))
        if not ref or repo.command_fact(("commits", "overlap ancestor", ref), top, lambda: repo.run(
                "git", "merge-base", "--is-ancestor", ref, story.landed_ref(top), cwd=top).returncode == 0):
            continue
        paths = repo.command_fact(("commits", "overlap files", ref), top, lambda: repo.run(
            "git", "diff", "--name-only", "--no-renames", "-z", f"{story.landed_ref(top)}...{ref}", cwd=top).stdout)
        files = {path for path in paths.split("\0") if path and path != ".test_durations"
                 and not path.startswith((".factory/", "plans/"))}
        for other, prior in changed:
            if shared := sorted(files & prior):
                lines.append(f"{other} and {label} change the same files: "
                             f"{', '.join(shared[:3])}. Please merge one first.")
        changed.append((label, files))
    return lines


def _failed_schedules(top: Path) -> dict[str, list[str]]:
    """By workflow file: each failed scheduled or manual full run, with one fix to start or continue."""
    clean, alerts = board_facts.clean, {}
    for run in board_facts.failed_schedules(top):
        key = f"({clean(run['file'])})"
        run = {**run, "workflow": f"{run['workflow']} {key}"}
        workflow, branch = clean(run["workflow"]), clean(run["branch"])
        kind = "manual" if run.get("event") == "workflow_dispatch" else "scheduled"
        why = f"The {kind} {workflow} run fails on {branch}"
        jobs = "; ".join(clean(job) for job in run["jobs"]) or "its failed jobs"
        done = f"{jobs} of the {kind} {workflow} workflow pass again on the next {kind} run on {branch}"
        mark = "Needs you: " if run["full_run"] else ""
        alerts[key] = [f"{mark}The latest {kind} {run['workflow']} run on {run['branch']} failed in: "
                       f"{'; '.join(run['jobs']) or 'unknown jobs'}.",
                       *([f"Failing tests: {', '.join(run['tests'])}."] if run["tests"] else []),
                       f'Next: forge fix start "{why}" --done "{done}" --kind mechanical']
    return alerts


def _hotspots(top: Path, trees: dict[str, Path], cap: int | None = None) -> list[str]:
    """Hotspots on the default branch, unless their fix already has a worktree. With a cap, the
    session context names that many and points to forge next for the rest."""
    ref = story.landed_ref(top)
    try:
        items = spotted.read(top, ref)
        old = spotted.before_signoff(top, ref, offline=cap is not None) if items else set()
        items = [entry for entry in items if entry["key"] not in old]
    except spotted.Unreadable as problem:
        return [f"{spotted.PATH} on the default branch can't be read, so no hotspots are "
                f"listed: {problem}."]
    if not items:
        return []
    files = set(repo.git("ls-tree", "-r", "-z", "--name-only", ref, cwd=top).split("\0"))
    whys = {(repo.read_state(branch.partition("/")[2], path) or {}).get("why")
            for branch, path in trees.items()
            if re.fullmatch(r"(?:fix|forge)/[a-z0-9][a-z0-9-]*", branch)}
    lines: list[list[str]] = []
    for hotspot in spotted.hotspots(items, files):
        path, count = hotspot["path"], hotspot["count"]
        why, done = spotted.fix_text(path, hotspot["texts"])
        if path not in files or why in whys:
            continue
        reason = (f"{count} noted problems are open there." if hotspot["reason"] == "open"
                  else f"{count} changes had the same kind of serious review finding there.")
        suffix = Path(path).suffix.lower()
        kind = ("ui" if suffix in {".html", ".css", ".scss", ".jsx", ".tsx", ".vue", ".svelte"}
                or suffix in {".ts", ".js"} and set(Path(path).parts) & {
                    "web", "frontend", "components", "screens", "pages"}
                else "backend" if suffix in {".py", ".ts", ".js", ".go", ".rs", ".java", ".rb",
                                             ".sql", ".prisma"} else "mechanical")
        lines.append([f"{path} keeps breaking: {reason}",
                      f'Next: forge fix start "{why}" --done "{done}" --kind {kind}'])
    if cap is None:
        return [line for block in lines for line in block]
    more = f"{len(lines) - cap} more files keep breaking. Run forge next for the list."
    return [block[0] for block in lines[:cap]] + ([more] if len(lines) > cap else [])


def _needs_demo_address(top: Path) -> bool:
    """Read the fetched default branch, not a demo address still being edited here."""
    from forge import design

    if not (top / "forge.toml").is_file():
        return False
    ref = story.landed_ref(top)
    if story.show(top, ref, "Dockerfile") is None:
        return False
    if not repo.is_prototype(top, repo.default_config(top), (ref,)):
        return False
    brief = story.show(top, ref, "docs/product/BRIEF.md") or ""
    demo = re.search(r"^## Demo\s*$([\s\S]*?)(?=^## |\Z)", brief, re.M)
    return ((not demo or not re.search(r"^- Address: https?://\S+\s*$", demo[1], re.M))
            and design.has_app_code(top, ref))


def _report_config(path: Path, refusals: dict[Path, str]) -> dict[str, Any]:
    try:
        return repo.command_fact(("report config", path.resolve()), path, lambda: routing.routed(path, repo.config(path)))
    except repo.Refused as refusal:
        refusals[path] = str(refusal).splitlines()[0]
        return repo.DEFAULTS


def _due(top: Path, history: dict[str, Any] | None = None) -> list[str]:
    """A success check for each spec whose check date has come and whose stories are all done."""
    ref = story.landed_ref(top)
    items = story.json_of(story.show(top, ref, records.ROADMAP)).get("items")
    keys: dict[str, list[str]] = {}
    for item in items if isinstance(items, list) else []:
        if (isinstance(item, dict) and isinstance(item.get("spec"), str)
                and re.fullmatch(r"[A-Z][A-Z0-9-]*", str(item.get("key")))
                and item.get("status") != "superseded"):  # a replaced story never finishes
            keys.setdefault(item["spec"], []).append(item["key"])
    specs = board._blob_texts(top, [f"{ref}:{rel}" for rel in keys])
    lines: list[str] = []
    for rel, spec_keys in sorted(keys.items()):
        if not all((history["stories"].get(key, {}) if history is not None else
                    story.completed(top, key, ref)).get("status") == "done"
                   for key in spec_keys):
            continue
        found = records.due_check(specs.get(f"{ref}:{rel}", ""), repo.now()[:10])
        if found:
            slug = Path(rel).stem
            lines += [f"Every story from the {found[0] or slug} spec is done and its check date has "
                      f"passed; measure {found[1]}.",
                      f'Next: forge fix start "Record the {slug} success result" --done "The {slug} '
                      'spec records its result" --kind mechanical',
                      f'Next: forge spec measure {slug} --result "<measured result>"']
    return lines


LOCKFILES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock", "uv.lock",
             "poetry.lock", "Cargo.lock", "go.sum"}
REFRESH = "refresh-dependencies"


def _refresh(top: Path, trees: dict[str, Path]) -> list[str]:
    """A refresh fix once the default branch's lockfiles and Dockerfiles are a week old by git log.
    fix start numbers a name already used, so a later refresh is refresh-dependencies-2, -3."""
    if any(re.fullmatch(rf"fix/{REFRESH}(-\d+)?", branch) for branch in trees):
        return []
    ref = story.landed_ref(top)
    names = repo.command_fact(("default file names", ref), top,
                             lambda: repo.git("ls-tree", "-r", "-z", "--name-only", ref, cwd=top)).split("\0")
    locks = [name for name in names if Path(name).name in LOCKFILES]
    if not locks:
        return []
    docker = [name for name in names if Path(name).name == "Dockerfile"
              or Path(name).name.startswith("Dockerfile.") or name.endswith(".Dockerfile")]
    # ponytail: a refresh that changed no lockfile is offered again; a week later that is fine
    last = repo.git("log", "-1", "--format=%cI", ref, "--", *locks, *docker, cwd=top)
    if datetime.fromisoformat(repo.now()) - datetime.fromisoformat(last) <= timedelta(days=7):
        return []
    return ["The dependencies and base images haven't been refreshed in over a week; refresh them.",
            'Next: forge fix start "Dependencies and base images are over a week old, so new '
            'security advisories fail the image scan" --done "Lockfiles and base images are updated '
            f'within their allowed ranges, the image builds and the test command passes" --kind mechanical --slug {REFRESH}']


def _idle(top: Path) -> list[str]:
    """Nothing in progress: let intake choose the next idea's lane."""
    return ["No story or fix is in progress.", 'Next: forge start "<idea>"']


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
        state, doc = repo.read_state(key, path), path / "plans" / f"{key}.md"
        if state is not None and found.get(key, (None, {}, ""))[1].get("status") != "done":
            found[key] = (path, state, doc.read_text(encoding="utf-8") if doc.is_file() else "")
    for branch in [ref.removeprefix("refs/remotes/origin/") for ref in branch_tips(top)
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
            found[key] = (story.stories_here(top).get(key), state, story._plan(top, key, history=history))
    return {key: item for key, item in found.items() if item[1].get("status") != "dropped"}


def _blocker(top: Path, key: str, ref: str, problem: str, readiness: dict[str, Any] | None) -> None:
    """A problem forge next reports that blocks the story's plan, for the board's Needs you, with
    the date of the plan's last change on the ref read."""
    if readiness is not None:
        since = repo.run("git", "log", "-1", "--format=%cI", ref, "--", f"plans/{key}.md", cwd=top).stdout.strip()
        readiness["blocker"] = {"problem": problem, "since": since or None}


def _story(top: Path, key: str, path: Path | None, text: str,
           title: str, trees: dict[str, Path], merged_prs: set[str], prs: dict[str, dict[str, Any]],
           refusals: dict[Path, str], history: dict[str, Any] | None = None,
           readiness: dict[str, Any] | None = None
           ) -> tuple[list[str], list[dict[str, Any]]]:
    """A story's lines, and its tasks' states."""
    ref = story.plan_ref(top, key, history)
    if ref != story.landed_ref(top):
        text = story._plan(top, key, history=history)
    states = {name: _task(top, key, name, trees, merged_prs, history, prs)
              for name in task_rows(sections(text)) if re.fullmatch(r"[A-Z0-9][A-Z0-9-]*", name)}
    if readiness is not None:
        readiness.update(stage="planning", parts={}, waits={}, stacked={})
    if history is None:
        notes, saved = story.show(top, ref, f"plans/{key}.read.md") or "", story.show(top, ref, repo.state_path(key))
    else:  # the board's one read of every ref
        notes = history["docs"].get(f"{ref}:plans/{key}.read.md", "")
        full = f"refs/heads/{ref}" if ref.startswith("story/") else f"refs/remotes/{ref}" if ref.startswith("origin/story/") else ref
        saved = json.dumps(history["ref_states"].get(full, {}).get(repo.state_path(key), {}))
    required = story.rounds(notes, saved)
    if path and ref == f"story/{key}" and (path / "plans" / f"{key}.md").is_file():
        notes = story._text(path / "plans" / f"{key}.read.md")  # pyright: ignore[reportPrivateUsage]
        required = story.rounds(notes, story._text(path / repo.state_path(key)))  # pyright: ignore[reportPrivateUsage]
    held = _native_round(top, key, title, "Grill")
    if held or any(run.get("kind") == "read" for run in board.active_runs(top, key)):
        record, _ = story._record(notes)
        began = journey.started(top, key, {}, "read")
        wait = journey.wait_line(top, key, record, began, {}, "unknown", "read")
        lines = held or [f"A reader is reading {title}.", "Next: wait for the reader to finish"]
        return lines[:1] + ([wait] if wait else []) + lines[1:], list(states.values())
    doc_hash = repo.blob_hash(text)
    try:
        doc = story.parse(text, top, history=history, key=key)
    except ValueError as exc:
        lines = [f"The story doc of {title} is malformed: {exc}.", f"Next: edit plans/{key}.md, then run forge next"]
        _blocker(top, key, ref, lines[0], readiness)
        return lines, list(states.values())
    digest = approval.waiting_digest(key, path) if path else None
    if readiness is not None:
        readiness["parts"] = {task["id"]: "Not started" for task in doc["tasks"]}
    if digest:
        return _approval(top, key, path, title, digest, refusals, text, readiness), list(states.values())
    if readiness is not None:
        readiness["stage"] = "building"
    merged = {task for task, state in states.items() if state.get("status") == "merged"}
    cleanup = [line for task in doc["tasks"]
               if (tree := trees.get(f"task/{key}-{task['id']}")) and task["id"] in merged
               and (history is None or repo.state_path(f"{key}/{task['id']}") not in history["expired"])
               for line in _item(f"{key}/{task['id']}", f"{key}/{task['id']}",
                                 states[task["id"]], top, tree, prs, refusals)]
    behind = story.plan_behind(top, key, story.landed_ref(top), history) if ref != story.landed_ref(top) else ""
    if states and len(merged) == len(states) and not behind:
        if f"fix/{key.lower()}-done" in trees:  # its outcome fix is open; the fix's lines say so
            return cleanup, list(states.values())
        return cleanup + [f"Every part of {title} is merged; record its outcome.",
                f'Next: git fetch origin, then forge story done {key} "<outcome sentence>"'], list(states.values())
    lines: list[str] = cleanup
    part_statuses: dict[str, str] = {}
    for task in doc["tasks"]:
        if states[task["id"]] and task["id"] not in merged:
            item = f"{key}/{task['id']}"
            state = states[task["id"]]
            found = _item(item, item, state, top,
                          trees.get(f"task/{key}-{task['id']}"), prs, refusals, part_statuses)
            if (base := state.get("stacked_on")) and "/" in base:
                base_key, base_name = base.split("/")
                base_state = _task(top, base_key, base_name, trees, merged_prs, history, prs)
                pr = prs.get(state["branch"], {})
                head = review_ref(top, state["branch"], pr)
                built = part_statuses.get(item) == "ready" or (
                    part_statuses.get(item) == "waiting for checks"
                    and (state.get("review") or {}).get("status") == "clean"
                    and state["review"].get("changed") == review.fingerprint(
                        head, item, top, state, githooks.fix_base(top, state, story.landed_ref(top), head)))
                if base_state.get("status") == "merged":
                    # A squash commit need not become an ancestor after a clean
                    # close. The successful receipt records the base it checked.
                    _, receipt = _item_readiness(item, state, top, pr=pr)
                    closed_base = receipt.get("base")
                    if built and (not closed_base or story.show(top, closed_base, repo.state_path(base)) is None):
                        found = [f"{item} needs close after {base} merged.", f"Next: forge close {item}"]
                else:
                    base_text = text if base_key == key else story._plan(top, base_key, history=history)
                    base_title = task_rows(sections(base_text)).get(base_name, {}).get("Name") or base_name
                    if readiness is not None:
                        readiness["stacked"][task["id"]] = (f"Waiting for {base_title} to merge" if built
                                                           else f"Building on {base_title}")
                    if built:
                        base_lines = (_item(base, base, base_state, top, trees.get(f"task/{base_key}-{base_name}"),
                                            prs, refusals) if base_name in task_rows(sections(base_text)) else [])
                        found = [f"{item} is built and waits for {base} to merge.",
                                 *[line for line in base_lines if line.startswith("Next: ")]]
                    else:
                        found = [f"{item} is building on {base}.", *found]
            lines += found
    if behind:
        _blocker(top, key, ref, behind, readiness)
        if readiness is not None:
            readiness["stage"] = "planning"
        return lines + [behind], list(states.values())
    main = story.landed_ref(top)
    busy = _started(main, top, history)
    waits = {row["id"]: waits_for(f"{key}/{row['id']}", [dep for dep in row["after"]
             if not _merged(main, dep if "/" in dep else f"{key}/{dep}", top)], row["scope"], busy)
             for row in doc["tasks"] if not states[row["id"]]}
    admission = {row["id"]: repo.command_fact(
        ("can start", f"{key}/{row['id']}", tuple(row["after"]), tuple(row["scope"]), main), top,
        lambda: can_start(f"{key}/{row['id']}", row["after"], row["scope"], busy, main, top))
        for row in doc["tasks"] if row["id"] in waits}
    stacked = {name: base for name, (base, error) in admission.items() if base and not error}
    ready = [name for name, (_, error) in admission.items() if not error]
    waiting = [line for _, error in admission.values() if error for line in str(error).splitlines()
               if not line.startswith("Next: forge task start ")]
    assignments = {row["id"]: developer(row) or owner(text) for row in doc["tasks"]}
    if any(assignments[name] for name in ready) and (login := github_login(top)):
        ready = [name for name in ready
                 if not assignments[name] or assignments[name].casefold() == login.casefold()]
        ready.sort(key=lambda name: not assignments[name])
    reread = _next_round(key, notes, doc_hash, title, required, text, path or top)
    if readiness is not None:
        readiness["waits"] = waits
    if reread:  # a doc changed after approval gets a round before its next task starts
        if readiness is not None:
            readiness["stage"] = "planning"
        return lines + reread, list(states.values())
    if readiness is not None:
        readiness["parts"].update({name: "Can start now" if not admission[name][1] else "Waiting"
                                   for name, deps in waits.items()})
        remaining = [f"{key}/{name}" for name in states if name not in merged]
        if remaining and all(part_statuses.get(item) == "ready" for item in remaining):
            readiness["stage"] = "ready to merge"
    if ready:
        rows = {task["id"]: task for task in doc["tasks"]}
        builds = {}
        for name in ready:
            # A task takes forge.toml from the branch forge task start branches it from.
            base = stacked.get(name) or start_base(main, key, rows[name], history, top)
            settings = (story.show(top, base, "forge.toml") if history is None
                        else history["docs"].get(f"{base}:forge.toml"))
            try:
                cfg = (routing.routed(top, repo._config_text(settings, top), base) if settings  # pyright: ignore[reportPrivateUsage]
                       else _report_config(top, refusals))
            except repo.Refused:  # unreadable there: what forge next reads here
                cfg = _report_config(top, refusals)
            # The worker beside each task, as a shell comment so the line still pastes as a command.
            design = repo.user_facing(cfg, rows[name])
            sources = repo.setting_sources(cfg, "build", design)
            builds[name] = repo.worker(cfg, "build", design)[0].title() + " builds it" + (
                f" ({sources})" if sources else "")
            if name in stacked:
                builds[name] += f" on top of {waits[name][0]}"
        lines += [f"{len(ready)} part{'s' if len(ready) != 1 else ''} of {title} can start now"
                  f"{'; start them together.' if len(ready) > 1 else '.'}",
                  *(f"Next: forge task start {key}/{task}  # {builds[task]}"
                    for task in ready)]
    lines += waiting
    return lines or [f"{title} is approved; its other parts wait for earlier parts to merge.",
                     "Next: git fetch origin, then forge next"], list(states.values())


def _approval(top: Path, key: str, path: Path, title: str, digest: str,
              refusals: dict[Path, str], text: str, readiness: dict[str, Any] | None = None) -> list[str]:
    """Planning, read or waiting for approval: what's missing, or how to ask for approval."""
    notes = story._text(path / "plans" / f"{key}.read.md")  # pyright: ignore[reportPrivateUsage]
    reread = _next_round(key, notes, repo.git("hash-object", "--", f"plans/{key}.md", cwd=path), title,
                         story.rounds(notes), text, path)
    if reread:
        return reread
    try:
        story.check_read(key, path)
    except repo.Refused as refusal:
        problem, _, step = str(refusal).partition("\nNext: ")
        return [f"Planning {title}: {problem}", f"Next: {step}"]
    if repo.is_prototype(path, _report_config(path, refusals)):
        return [f"{title} can't be approved until the client's sign-off is recorded.",
                f"Next: {approval.REFUSALS['no_signoff'][1]}"]
    why = story._text(approval.last_refusal(top)).strip().rstrip(".")  # pyright: ignore[reportPrivateUsage]
    shown = f"plans/{key}.md" + (" from its title down to ## For the builders"
                                 if story.BUILDERS.search(text) else "")
    if readiness is not None:
        readiness["stage"] = "waiting for approval"
    waiting = f"{title} is waiting for approval" + (f" (the last answer was not recorded: {why})." if why else ".")
    if agychat.here():
        return [waiting, "Next: Open the same repo in Claude Code or Codex. Run forge next there to approve the plan."]
    return [waiting,
            f"Next: in Claude Code, show {shown} in Plan Mode and exit Plan Mode with it as the plan",
            *approval.codex_guidance(shown, key, digest)]


def _next_round(key: str, text: str, doc_hash: str, title: str, required: bool, doc: str, top: Path) -> list[str]:
    """The next round of a read in rounds (`required`) whose latest round had findings or whose doc
    changed above `## For the builders`: `text` is the notes, `doc_hash` and `doc` the doc's git
    hash and text."""
    notes = f"plans/{key}.read.md"
    record, findings = story._record(text)  # pyright: ignore[reportPrivateUsage]
    done, number = int(record.get("round") or 1), story.undisposed(findings)
    if not required:
        return []
    if not record.get("round"):
        return [f"Planning {title}: {notes} has no round of cold read.", f"Next: forge read {key}"]
    config = repo.config(top) if (top / "forge.toml").is_file() else repo.DEFAULTS
    limit = config["cold_read_rounds"]
    if story.stopped(record, findings, limit):
        return _read_loop(key, doc, text)
    if doc_hash == record.get("read_hash") and read_notes.at_limit(record, findings, limit):
        return [f"The cold read of {title} reached its round limit.", f"Next: forge read {key}"]
    if not story.passed(record, findings):
        why = f"round {done} of its cold read had findings"
        wait = [f"Cold read round {done} of {limit}: {len(story._latest(record, findings))} notes to answer."]
    elif story.changed_since_read(record.get("read_hash"), doc_hash, doc):
        why = f"plans/{key}.md changed after round {done} of its cold read"
        wait = []
    else:
        return []
    return [f"Planning {title}: {why}, so round {done + 1} is next.", *wait,
            f"Next: {f'give finding {number} in {notes} a disposition, then ' if number else ''}"
            f"forge read {key}"]


def _task(top: Path, key: str, task: str, trees: dict[str, Path], merged_prs: set[str],
          history: dict[str, Any] | None = None, prs: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """A task's state: merged on the default branch or GitHub, else from its worktree."""
    item = f"{key}/{task}"
    if history is not None:
        landed = history["states"].get(repo.state_path(item))
    else:
        text = story.show(top, story.landed_ref(top), repo.state_path(item))
        landed = story.json_of(text) if text is not None else None
    if landed is not None:
        return {**landed, "status": "merged"}
    branch = f"task/{key}-{task}"
    path = trees.get(branch)
    state = ((repo.read_state(item, path) if path else remote_state(top, item, branch, (prs or {}).get(branch), history))
             or {})
    return {**state, "status": "merged"} if branch in merged_prs else state


def _item_readiness(item: str, state: dict[str, Any], top: Path,
                    checks: str = "unknown", runs: list[dict[str, Any]] | None = None,
                    pr: dict[str, Any] | None = None
                    ) -> tuple[str | None, dict[str, Any]]:
    """Report current blockers before honoring a matching close receipt."""
    try:
        receipt = story.json_of(repo.ready_path(item, top).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        receipt = {}
    status, branch = state.get("status"), state.get("branch")
    ref = review_ref(top, branch, pr) if branch and status not in ("merged", "done", "hotspot") else ""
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
        live = [run for run in (runs if runs is not None else board.active_runs(top, item, round_number=state.get("round")))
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


def remote_state(top: Path, item: str, branch: str, pr: dict[str, Any] | None = None,
                 history: dict[str, Any] | None = None) -> dict[str, Any]:
    """An item started on another machine (its branch is on the remote, as the board reads it, with
    or without a pull request) and no worktree here: its state at the pull request's head."""
    if not pr and history is not None:  # the board's own bulk read of the branches; a local-only one counts too
        refs = history["ref_states"]
        return repo.without_size_stop((refs.get(f"refs/remotes/origin/{branch}") or refs.get(f"refs/heads/{branch}")
                or {}).get(repo.state_path(item)) or {})
    ref = review_ref(top, branch, pr)
    return repo.without_size_stop(story.json_of(story.show(top, ref, repo.state_path(item)))) if ref else {}


def branch_tips(top: Path) -> dict[str, str]:
    return repo.command_fact(("commits", "ref tips"), top, lambda: dict(
        line.split("\0", 1) for line in repo.git(
            "for-each-ref", "--format=%(refname)%00%(objectname)",
            "refs/heads", "refs/remotes", cwd=top).splitlines()))


def _commit(top: Path, ref: str) -> str:
    tips = branch_tips(top)
    if ref.startswith(("refs/heads/", "refs/remotes/")):
        return tips.get(ref, "")
    if ref in tips.values():
        return ref
    return repo.command_fact(("commits", "resolve", ref), top, lambda: repo.run(
        "git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", cwd=top).stdout.strip())


def review_ref(top: Path, branch: str, pr: dict[str, Any] | None = None) -> str:
    """The commit an item's review history and readiness are read at: the pull request's head
    (GitHub's head, else origin's branch), unless the local branch contains it. Read once per
    command, like the commit log: a fetch, merge, switch or checkout forgets it."""
    return repo.command_fact(("commits", "review ref", branch, (pr or {}).get("headRefOid")), top,
                             lambda: _review_ref(top, branch, pr))


def _review_ref(top: Path, branch: str, pr: dict[str, Any] | None) -> str:
    local = _commit(top, f"refs/heads/{branch}")
    head = (pr or {}).get("headRefOid") or _commit(top, f"refs/remotes/origin/{branch}")
    if re.fullmatch(r"[0-9a-f]{40}", head) and not _commit(top, head):  # pushed since the last fetch: fetch just it
        repo.run("git", "fetch", "-q", "origin", head, cwd=top)
    remote = _commit(top, f"refs/remotes/origin/{branch}") if branch.startswith(("fix/", "task/")) else ""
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
    if not ref or ref == _commit(top, f"refs/heads/{branch}"):
        return state
    there = repo.without_size_stop(story.json_of(story.show(top, ref, repo.state_path(item))))
    return {**there, "branch": branch} if there else state


def wait_records(top: Path, item: str, body: str = "") -> list[dict[str, Any]]:
    """The item's waits on a person, oldest first, from this machine's log and its pull request's
    record together, each marked `open` while nothing has ended it. Earlier workers answered
    questions without recording an end: a question with a later worker round, or one this
    machine asked whose record it has since cleared, counts as answered."""
    local = board._event_history(top)[1].get(item, [])  # the log is read once per command
    events = {e.get("id"): e for e in [*time_records.from_body(body).get("events", []), *local]
              if e.get("item") == item}
    ended = {e.get("wait_id") for e in events.values() if e.get("event") == "owner wait end"}
    rounds = [at for e in events.values() if e.get("event") == "run start" and e.get("kind") in ("work", "worker")
              and (at := time_records.when(e.get("at")))]
    asked_here = {e.get("id") for e in local}
    cleared = (any(e.get("event") == "worker question" and e.get("id") in asked_here for e in events.values())
               and codex.record(top, item).get("question", "") is None)

    def answered(e: dict[str, Any]) -> bool:
        at = time_records.when(e.get("at"))
        return e.get("event") == "worker question" and (
            bool(at and any(start > at for start in rounds)) or cleared and e.get("id") in asked_here)
    return sorted(({**e, "open": e.get("id") not in ended and not answered(e)} for e in events.values()
                   if e.get("event") in ("owner wait start", "worker question")), key=lambda e: str(e.get("at")))


def person_waits(top: Path, item: str, state: dict[str, Any], stage: str, pr: dict[str, Any] | None = None,
                 blocker: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """What the item waits on a person for, each {reason, since, detail}: a plan waiting for
    approval, a stop no one has answered (unless close will record its default), a worker
    question, a merge conflict close stopped on, a ready pull request a human merges, or a story
    plan blocked by a problem forge next reports (`blocker`, from its story readiness). The one
    decision behind the board's Needs you; `bool()` of it is whether the item needs a person."""
    if blocker:
        return [{"reason": "blocked plan", "since": blocker["since"], "detail": blocker["problem"]},
                *person_waits(top, item, state, stage, pr)]
    if stage == "waiting for approval":
        notes = story.show(top, story.plan_ref(top, item), f"plans/{item}.read.md") or ""
        return [{"reason": "approval", "since": story._record(notes)[0].get("read_at"),
                 "detail": None}]
    recorded, waits = wait_records(top, item, (pr or {}).get("body") or ""), []
    opened = [e for e in recorded if e["open"]]

    def since(reason: str) -> str | None:
        return next((e.get("at") for e in reversed(opened) if e.get("reason") == reason), None)
    stop = state.get("stop") or {}
    ended = {e.get("id") for e in recorded if not e["open"]}
    # A choice recorded on another machine ends the stop's wait in the pull request's record. A
    # stop the repo's default will answer still waits until that choice is committed.
    if stop and not stop.get("choice") and stop.get("wait_id") not in ended:
        waits.append({"reason": "review loop",  # a review loop or stuck worker's choice
                      "since": stop.get("at") or since("stuck" if "question" in stop else "review loop"),
                      "detail": stop.get("question")})
    # The newest open question wins over an older one this machine still remembers.
    asked = [e for e in opened if e.get("event") == "worker question"]
    if asked:
        waits.append({"reason": "worker question", "since": asked[-1].get("at"), "detail": asked[-1].get("question")})
    if conflict := since("merge conflict"):
        waits.append({"reason": "conflict", "since": conflict, "detail": None})
    # An older open pull request, ready before merge waits were recorded, still waits on its human
    # merge. This checkout's forge.toml, so the board needs no fetch.
    if stage == "ready" and (since("merge") or pr and pr.get("state", "OPEN") == "OPEN"
                             and repo.config(top)["merge"] == "human"
                             and not any(e.get("reason") == "merge" for e in recorded)):
        waits.append({"reason": "merge", "since": since("merge"), "detail": None})
    return waits


def _native_round(top: Path, item: str, label: str, kind: str) -> list[str]:
    """A handed-out round waits for its session's result, rather than another launch."""
    pending = codex._json(codex._item_file(top, item, ".json", kind)).get("pending") or {}
    entry = pending.get("entry") or {}
    if not entry.get("native") or not any(run["id"] == entry["id"] for run in machine.entries()):
        return []
    return [f"The session holds a round for {label}; wait for its subagent to finish.",
            f"Next: forge handback {item} --round {pending['result']['round']} "
            '--subagent <id> --text "<message>"']


def _item(item: str, label: str, state: dict[str, Any], top: Path,
          path: Path | None, prs: dict[str, dict[str, Any]] | None,
          refusals: dict[Path, str], statuses: dict[str, str] | None = None) -> list[str]:
    if held := _native_round(top, item, label, "Build"):
        wait = journey.wait_line(top, item, state, journey.started(top, item, state, "build"),
                                 {}, "unknown", "build")
        return held[:1] + ([wait] if wait else []) + held[1:]
    pr = (prs or {}).get(state.get("branch", "")) or {}
    state = at_ref(top, item, state, pr)
    if state.get("status") == "dropped":
        return []
    checks = board._checks(pr, _report_config(path or top, refusals)["checks"])[0] if pr else "unknown"
    status, receipt = _item_readiness(item, state, top, checks, pr=pr)
    status = status or "started"
    if statuses is not None:
        statuses[item] = "hotspot" if state.get("stop") and not state["stop"].get("choice") else status
    if state.get("stop") and not state["stop"].get("choice"):
        stop = state["stop"]
        if "question" in stop:
            return [f"Forge stopped {label}. Ask the human:", stop["question"],
                    f'Next: cd {repo.quote(str(path or top))} && forge fix allow-large "<reason>"' if stop.get("predicted_files")
                    else "Next: " + close.REFUSALS["stuck"][1].format(item=item)]
        return [f"Close stopped {label}: its review reached the round limit with open findings.",
                review.stop_question(path or top, item, state),
                "Next: " + close.REFUSALS["hotspot"][1].format(item=item, **stop)]
    if question := owner_choices.worker_question(top, item, pr):
        return [f"The worker on {label} asked a question. Ask the human:", question,
                "Next: " + close.REFUSALS["question"][1].format(item=item)]
    if not path and status not in ("ready", "merged", "done", "conflict"):  # its checkout is on another machine
        if pr or _commit(top, f"refs/remotes/origin/{state.get('branch', '')}"):
            return [f"{label} has no checkout on this machine.", f"Next: forge work {item}"]
        starter = board._starters(top).get(repo.state_path(item)) or "the person who started it"
        return [f"{label} was started by {starter} and runs on their machine."]
    if receipt.get("tidied") is True:
        return []
    if status == "ready" and (not path or receipt.get("shared")) and repo.merge_setting(top) == "agent" and (
            not path or repo.git("rev-parse", "HEAD", cwd=path) == receipt["commit"]):
        return [f"{label} is ready to merge.", f"Next: forge merge {item}"]
    if status == "ready" and path and receipt.get("shared"):
        if repo.merge_setting(top) == "agent":
            return [f"{label} is ready to merge, but this worktree is behind its pull request.",
                    f"Next: git -C {repo.quote(str(path))} pull, then forge close {item}"]
        if repo.git("rev-parse", "HEAD", cwd=path) == receipt["commit"]:
            return [f"{label} was closed clean on another machine; close it here to check it again.",
                    f"Next: forge close {item}"]
    if status == "merged" and path:
        if repo.merge_setting(top) == "agent" and receipt.get("review") == "clean":
            return [f"{label} is merged; Forge needs to finish tidying up.",
                    f"Next: forge merge {item}"]
        return [f"{label} is merged; clean up its worktree.",
                f"Next: git worktree remove {repo.quote(str(path))}"]
    sentence, step = STATUS.get(status, ("{label} is {status}.", "forge close {item}"))
    # forge work holds the item's lock, recording its own process, until its round ends.
    lock = codex._item_file(top, item, ".lock", "Build")
    runs = board.active_runs(top, item, round_number=state.get("round"))
    if (status == "working" and native.lock_alive(lock) is False
            and not any(run.get("kind") in ("work", "worker") for run in runs)):
        native_round = codex._json(lock.with_suffix(".json")).get("native_round")
        activity = board._event_history(top)[1].get(item, [])
        ended = {event.get("run_id") for event in activity if event.get("event") == "run end"}
        interrupted = any(event.get("event") == "run start" and event.get("kind") in ("work", "worker")
                          and event.get("id") not in ended and event.get("round") == state.get("round")
                          for event in activity)
        sentence, step = "{label}'s worker has stopped.", ("forge work {item}" if native_round or interrupted
                                                          else "forge close {item}")
    if (status not in ("merged", "done") and any(run.get("kind") == "test" for run in runs)
            and not any(run.get("kind") in ("work", "worker", "review") for run in runs)
            and native.lock_alive(lock) is False):
        sentence, step = "Tests are running for {label}.", "wait for them to finish, then forge next"
    switch = (state.get("why"), state.get("done_when")) == (close.WHY, close.DONE)
    if status == "started" and path and state.get("kind") == "fix" and not unbuilt_fix(item, state, path):
        sentence, step = "{label} has a work commit.", "forge close {item}"
    if (status == "ready" and state.get("kind") != "migrate" and not switch
            and repo.merge_setting(top) == "agent"):
        sentence, step = "{label} is ready to merge.", "forge merge {item}"
    if status == "started" and state.get("kind") == "story-done":  # Forge made the change already
        sentence, step = "{label} records a finished story's outcome.", "forge close {item}"
    if status == "started" and switch:
        sentence, step = "{label} is started.", "the repo owner runs forge merge enable in their own terminal"
    if status == "started" and state.get("kind") == "migrate":  # forge migrate made it already
        sentence, step = "{label} moves this repo to the new Forge.", "forge close {item}"
    values = {"item": item, "label": label, "status": status,
              "reason": str(state.get("reason") or "it has serious findings or red checks").rstrip(".")}
    if status == "fixing":
        findings = [f.get("title", "a serious finding") for _, f in
                    review.blocking(state.get("review") or {}) if isinstance(f, dict)]
        if findings:
            values["reason"] = "; ".join(findings)
    if status == "ready" and not pr.get("url") and state.get("branch") and shutil.which("gh"):
        # The bulk list missed it (GitHub can time out on it); ask for this branch's link alone.
        view = repo.run("gh", "pr", "view", state["branch"], "--json", "url", "--jq", ".url", cwd=top)
        pr = {"url": view.stdout.strip()} if view.returncode == 0 and view.stdout.strip() else pr
    stop = state.get("stop") or {}
    answered = ([f"The repo's default answered the review loop stop on {label}: narrow it to its "
                 "Done-when lines; follow-up fixes own the open findings: "
                 f"{', '.join(stop.get('fixes') or []) or 'none'}."] if stop.get("by") == "default" else [])
    if status == "ready" and (url := pr.get("url")):
        next_step = (step.format(**values) if step == "forge merge {item}"
                     else f"merge {url}, then forge next")
        return answered + [f"{label} is ready to merge: {url}", f"Next: {next_step}"]
    built = ""
    if step in ("forge work {item}", "forge land {item}"):
        built = _builder(item, state, path or top, refusals)
        if not built and state.get("tool"):
            built = f"  # {state['tool'].title()} builds it"
    wait = journey.wait_line(top, item, state, journey.started(top, item, state, "build"),
                             pr, checks, "build")
    return answered + [sentence.format(**values), *([wait] if wait else []),
                       f"Next: {step.format(**values)}{built}"]


def resolve_refusal(item: str, state: dict[str, Any], top: Path, stuck: bool) -> tuple[str, str]:
    """The refusal of --resolve on an item with no open stop; its next step is the one forge next gives."""
    stop = state.get("stop")
    if stop and not stop.get("choice"):
        return (close.REFUSALS["bad_choice"][0], close.REFUSALS["stuck"][1]) if stuck else close.REFUSALS["bad_choice"]
    lines = _item(item, item, state, top, top, {}, {})
    step = (lines[-1].removeprefix("Next: ").split("  # ")[0]) if lines else "forge next"
    return (close.REFUSALS["chosen_already" if stop else "no_stop"][0], step)


def _builder(item: str, state: dict[str, Any], folder: Path, refusals: dict[Path, str]) -> str:
    """The worker beside a build step, chosen as forge work chooses it, with where its
    settings came from, when a forge.local.toml sets any; "" otherwise."""
    cfg = _report_config(folder, refusals)
    if "local" not in cfg:
        return ""
    # Keep in step with forge work's choice of design and kind in worker.work.
    key, _, name = item.partition("/")
    design = (repo.user_facing(cfg, task.rows(task.sections((folder / "plans" / f"{key}.md").read_text(
        encoding="utf-8"))).get(name, {})) if name else
        state.get("fix_kind") == "ui")
    later = (repo.worker(cfg, "build", design, state.get("tool"))[0] == "codex" or design) and bool(
        codex.record(folder, item).get("start") or state.get("status", "started") != "started")
    kind = "fix" if later else "build" if name else "lite"
    if not name and state.get("fix_kind"):
        kind = "build" if state["fix_kind"] == "backend" else "lite"
    sources = repo.setting_sources(cfg, kind, design)
    return f"  # {repo.worker(cfg, kind, design, state.get('tool'))[0].title()} builds it ({sources})"


def _prs(top: Path, state: str, fields: str) -> list[dict[str, Any]]:
    """GitHub's pull requests in a state, when gh is available; git's landed state still works offline."""
    if not shutil.which("gh"):
        return []
    done = repo.run("gh", "pr", "list", "--state", state, "--limit", "1000", "--json", fields, cwd=top)
    try:
        prs = json.loads(done.stdout) if done.returncode == 0 else []
    except ValueError:
        return []
    return [pr for pr in prs if isinstance(pr, dict) and isinstance(pr.get("headRefName"), str)
            ] if isinstance(prs, list) else []
