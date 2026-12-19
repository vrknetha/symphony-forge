"""forge work: build the worker's brief and run the worker on a task or fix in its own checkout."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from string import Template
from typing import Any

from forge import agent_tools, antigravity, ask_tool, box_rounds, claude_sdk, codex, design, doctor, machine, merge_timings, native, owner_choices, read_notes, repo, review_process, roles, routing, run_usage, story, task
from forge import fasttest, fullrun, round_notes
from forge.repo import git, refuse

HERE = Path(__file__).parent
# The shipped how-to per concern of the client stack; the brief names it and the worker may read it.
CONVENTIONS = (HERE / "templates" / "conventions").resolve()
TEST_PATHS = repo.TEST_PATHS
REVIEW_LOOP = (
    "A fix gets one full review. A story part gets up to two. Ordinary open findings become named follow-ups at the limit. "
    "Repair an open P0 or required finding in the first round. If either remains open after the second review, wait for the owner's choice of one more round, split or accept. "
    "From round two, new blocking P1 `Simpler:` findings also stay open and wait for the owner's choice at the review limit. "
    "When repairing a finding, choose the smallest sufficient fix and reuse any existing helper named in the finding (or explain in the commit why the existing path cannot cover the case) rather than building a larger custom subsystem. "
    "If close applied the owner's policy for a lower required finding, complete that repair round. "
    "At the cold-read limit, open story notes become checks the builders must prove. "
    "A spec or decision keeps them as accepted risks.")
LIVE_RUN = ("Before review round two, run the real flow once (not tests or stubs). "
            "Add `Live run: <what you ran> - <what you saw>` to your `Functional check:` paragraph.")
RELATED_TEST_LIST_LIMIT = 2_000
NUDGING = "The worker left changes uncommitted, so Forge asks it once to follow its test instructions and commit."
SETTINGS = ("Workers never edit `forge.toml`. Never edit it even temporarily. It belongs to the "
            "coordinator, through a settings fix the owner asked for. Report a needed settings "
            "change in your last message instead. To run an extra suite, run its command directly "
            "alongside `forge test`.")
SETTINGS_ALLOWED = ("This item's Done-when names `forge.toml`. Edit only the named settings in "
                    "`forge.toml` and nothing else there. To run an extra suite, run its command "
                    "directly alongside `forge test`.")
START_HERE = ("Do not read the coordinator guide (the forge skill's `SKILL.md`): this brief has "
              "everything a worker needs. Start from the files and tests this brief names and "
              "search only affected paths through callers, callees, config, schemas and tests. "
              "Do not use `forge next` to choose work: it guides the coordinator across all items. "
              "Run it when this brief needs it. "
              "If this round has no failed checks or open findings, complete this brief; "
              "do not ask which failure or finding to fix.")
FILE_OWNERSHIP = ("Do not change a file that another open task's Scope owns. "
                  "Leave it and name it in your handback. "
                  "This restriction excludes paths with a segment named tests, test, __tests__ or spec. "
                  "These test paths can be shared. Parts can also share these exact coordinator guide paths: "
                  + ", ".join(sorted(task.COORDINATOR_GUIDES)) + ".")
STORY_FILES = "Never delete story-level files, such as design images, to keep a part narrow."
# Sent once, in the same conversation, when a round ends with changes left uncommitted.
COMMIT_NUDGE = ("Your turn ended with changes left uncommitted, so the review can't see them. "
                "Before you stop, $test_step "
                "End your turn only once nothing is left uncommitted.\n")

REFUSALS = {
    "merged": ("The pull request for {item} is already merged. Start a new fix for follow-up work.",
               'forge fix start "<why>" --done "<done when>"'),
    "no_checkout": ("{item} has no checkout here, so it hasn't been started.", "forge next"),
    "failed": ("The worker stopped with exit code {status}; its log is {log}.", "forge work {item}"),
    "claude_buffer": ("A Claude message exceeded the {limit} MiB buffer limit. "
                      "If the message contains an image, reduce the image size before you retry.",
                      "forge work {item}"),
    "no_turn": ("Claude ended without running a turn, so no worker ran; it may be waiting on a "
                "prompt such as a hooks review. Its log is {log}.",
                "forge doctor --fix, then forge work {item}"),
    "sdk": ("{problem}", "forge doctor --fix"),
    "claude_sdk": ("{problem}", "cd {top} && forge doctor --fix"),
    "turn": ("The Codex turn didn't complete: {why}; its log is {log}.", "forge work {item}"),
    "brief": ('"What changes for you" or "Done when" in the story doc of {item}\'s checkout isn\'t '
              "what story {key} approved, so Forge sends no brief from it.",
              "git -C {top} checkout {base} -- {doc}, commit it, then forge work {item}"),
    "empty_note": ("The --note text is empty.", 'forge work {item} --note "<text>"'),
    "question": ("The worker is waiting for an answer:\n{question}",
                 'forge work {item} --note "<answer>"'),
}


def checkout(item: str, tool: str | None = None) -> tuple[re.Match[str], Path]:
    """Find a work checkout before reading its settings."""
    task.require_active(item)
    match = repo.ITEM.fullmatch(item)
    if not match or not (match["task"] or match["fix"]):
        refuse(repo.REFUSALS["bad_item"], item=item)
    branches = [f"task/{match['key']}-{match['task']}"] if match["task"] else [f"fix/{item}", f"forge/{item}"]
    top = repo.root()
    default = repo.default_branch(top)
    git("fetch", "-q", "origin", default, cwd=top)
    if task._merged(f"origin/{default}", item, top):
        refuse(REFUSALS["merged"], item=item)
    trees = story.worktrees(top)
    top = next((trees[branch] for branch in branches if branch in trees), None)
    if top is None:
        top = task.pick_up(item, branches, tool=tool)
    elif tool:
        task.check_tool(top, item, tool, ref="HEAD^{commit}" if repo.merge_open(top) else "HEAD")
    if top is None:
        refuse(REFUSALS["no_checkout"], item=item)
    return match, top


@contextlib.contextmanager
def stop_signals(args: argparse.Namespace) -> Iterator[None]:
    """Cover preparation as well as the builder, including work called by land."""
    retry = f"forge work {repo.quote(args.item)}"
    if getattr(args, "note", None) is not None:
        retry += f" --note {repo.quote(args.note)}"

    def interrupted(signum: int, _frame: Any) -> None:
        print(f"The round did not finish. Run {retry} again.", flush=True)
        raise SystemExit(128 + signum)

    previous = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def work(args: argparse.Namespace) -> None:
    with stop_signals(args):
        if _work(args):  # Claude failed its split design round; the coordinating Codex session builds
            _work(argparse.Namespace(**{**vars(args), "fallback": "codex"}))


def refuse_blocked_merge(top: Path, item: str, command: str, stderr: str) -> None:
    from forge import land_repair
    if error := land_repair.blocked_merge_refusal(top, item, command, stderr):
        raise error


def prepare(item: str, tool: str | None = None, *,
            command: str = "work", allow_blocked_merge: bool = False) -> tuple[
                re.Match[str], Path, tuple[str, str], box_rounds.Result | None]:
    """Merge before even the pin check reads settings; work consumes this one-shot result."""
    from forge import stops

    pending = repo.command_fact("prepared work", Path.cwd(), dict)
    if item not in pending:
        match, top = checkout(item, tool)
        repo.command_fact("worker stop reason", top, dict)[item] = stops.stop_reason(top, item, top)
        default = repo.default_branch(top)
        incoming = first = ""
        with codex.hold(top, item, "Build"):
            if repo.merge_open(top):
                pending[item] = match, top, ("", ""), None
                return pending[item]
            recovered = box_rounds.recover(top, item)
            if recovered and (question := questions(recovered.output, recovered.nudged)):
                identity = repo.record_event(top, item, "worker question", question=question)
                box_rounds.record(top, item, question=question, question_id=identity)
            from forge import land_repair
            first, incoming = land_repair.prepare_merge(
                top, item, default, command, allow_blocked_merge=allow_blocked_merge)
        pending[item] = match, top, (first, incoming), recovered
    return pending[item]


def _round_effort(chosen: dict[str, str], family: str, failed: bool) -> dict[str, str]:
    """Raise only the worker's effort after a verified failure, keeping higher repo choices."""
    order = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
    top_effort = {"codex": "high", "claude": "xhigh", "antigravity": "high"}
    effort, top = chosen["effort"], top_effort[family]
    if failed and effort in order and order.index(effort) < order.index(top):
        return {**chosen, "effort": top}
    return chosen


def _work(args: argparse.Namespace) -> bool:
    item = args.item
    auto_answer_id = os.environ.pop("FORGE_AUTO_ANSWER_ID", None)
    note = getattr(args, "note", None)
    if note is not None and not note.strip():
        refuse(REFUSALS["empty_note"], item=item)
    selected = getattr(args, "tool", None)
    match, top, (merge_first, incoming), recovered = prepare(
        item, selected, command=getattr(args, "words", "work"),
        allow_blocked_merge=bool(getattr(args, "repair_note", "")))
    conflict_base = getattr(args, "conflict_base", None)
    repo.command_fact("prepared work", top, dict).pop(item)
    stop_reason = repo.command_fact("worker stop reason", top, dict).pop(item, "").partition("\nNext: ")[0]
    if repo.merge_open(top):
        _recover_merge(top, item, selected, note)
        return False
    if (recovered and recovered.outcome == "completed" and getattr(args, "land_rounds", None) is not None
            and not merge_first and note is None and not codex.record(top, item).get("question")):
        return False  # Land can close the completed build without spending another repair round.
    config = routing.routed(top, repo.config(top))  # the item's own forge.toml, but workers, tools and models from the default branch
    state = repo.read_state(item, top) or {}

    def next_commit_nudge(previous: str = "", *, completed: bool = True) -> str:
        if previous:
            repo.require_finished_merge(top, item)
        elif not conflict_base and completed and _dirty_after_restore(top, item, state):
            if getattr(args, "repair_note", "") and not repo.merge_open(top):
                from forge import land_repair
                if not land_repair.check_uncommitted(top, item, state):
                    return ""
            print(NUDGING, flush=True)
            return commit_nudge(top, base, incoming)
        return ""

    from forge import close, nextstep, review, time_records  # close imports story, which imports this module
    # GitHub is read only when this round answers or ends a wait on a person, never just to queue.
    asking = note is not None or codex.record(top, item).get("question") or time_records.pending_merge_wait(top, item)
    pr = close.branch_pr(top, state) if asking else None
    # A question answered on another machine is ended in the pull request's record; the newest open
    # one, here or there, is the one to answer.
    waits = nextstep.wait_records(top, item, (pr or {}).get("body") or "")
    shared_ends = {e.get("wait_id") for e in time_records.from_body((pr or {}).get("body") or "").get("events", [])
                   if e.get("event") == "owner wait end"}
    if codex.record(top, item).get("question_id") in shared_ends:
        codex._record(codex._item_file(top, item, ".json", "Build"), question=None, question_id=None)
    asked_open = [e for e in waits if e["open"] and e.get("event") == "worker question"]
    saved_question = codex.record(top, item)
    answer_id = (asked_open[-1]["id"] if asked_open else
                 saved_question.get("question_id") if saved_question.get("question") else None)
    if auto_answer_id and auto_answer_id != answer_id:
        return False
    if match["task"]:
        doc = f"plans/{match['key']}.md"
        story._parsed(story._text(top / doc), doc)  # pyright: ignore[reportPrivateUsage]
        sections = task.sections((top / doc).read_text(encoding="utf-8"))
        row = task.rows(sections).get(match["task"], {})
        design = repo.user_facing(config, row)
    else:
        design = state.get("fix_kind") == "ui"
    tool = getattr(args, "fallback", None) or selected or state.get("tool")
    family = repo.worker(config, "build", design, tool)[0]
    on_codex = family == "codex"
    on_agy = family == "antigravity"
    remote = box_rounds.candidate(top, config, family, merge_first, allow_busy=True)

    def local_native() -> bool:
        # Native Codex children inherit the coordinator's tier. The SDK can request normal speed.
        return (repo.route(config, family, command="work", item=item) == "native"
                and (not on_codex or config["codex_fast"] != "off"))

    is_native = not remote and local_native()
    role = ("frontend" if design else "worker" if match["task"] else
            "coder" if state.get("fix_kind") == "backend" else "fixer")
    if note is None and (question := (asked_open[-1].get("question") if asked_open else None)
                         or codex.record(top, item).get("question")):
        refuse(REFUSALS["question"], item=item, question=ask_tool.format_worker_question(question, target=item))
    claude_frontend = design and tool == "claude"
    # SDK continuations and explicitly selected Claude frontend continuations use fix settings.
    later = (claude_frontend or (not is_native and (on_codex or design))) and bool(
        codex.record(top, item).get("start") or state.get("status", "started") != "started")
    native_kind = "Build" if claude_frontend or match["task"] or state.get("fix_kind") == "backend" else "Lite"
    kind = "Fix" if later and (claude_frontend or match["task"] or not state.get("fix_kind")) else native_kind
    # Readiness checks run before the round's status commit.
    approval = _approval(match["key"], item, top) if match["task"] else None
    if remote:
        claude = []
    else:
        claude = _ready(top, config, kind, family, design, is_native)
    review.bound_review(top, item, state, state.get("review") or {})
    findings, failing = _fix_round(top, item, state)
    failed = not design and bool(findings or state.get("tests") or
                                 any(name == required or name.startswith(required + " (")
                                     for name, _ in failing for required in config.get("checks", [])))

    def build_choice(kind: str, native: bool) -> tuple[dict[str, str], str]:
        _, choice, reason = repo.worker(config, kind.lower(), design, tool)
        choice = _round_effort(choice, family, failed)
        reason = "Claude failed this design round" if getattr(args, "fallback", None) else reason
        requested = " requested" if native else ""
        return choice, (f"Building {item} with {family.title()} ({choice['model']}, "
                        f"{choice['effort']}{requested}) because {reason}")

    chosen, building = build_choice(kind, is_native)
    if claude:
        claude = ["--model", chosen["model"], "--effort", chosen["effort"]]
    answered = note is not None and answer_id
    cleared_branch = False
    if answered:
        from forge import owner_touches, stops

        if not auto_answer_id:
            owner_touches.capture(top, item, state, f"worker-answer:{item}:{answered}")
            if (state.get("worker_question") or {}).get("wait_id") == answered:
                state.pop("worker_question", None)
                cleared_branch = True
            repo.commit_state(f"Record the owner's answer for {item}", repo.write_state(item, state, top), top=top)
        repo.record_event(top, item, "owner wait end", wait_id=answered)
        stops.lift(top, item, keep_stop=True)
    pending_merge = time_records.pending_merge_wait(top, item, (pr or {}).get("body") or "")
    if pending_merge:
        repo.record_event(top, item, "owner wait end", wait_id=pending_merge["id"])
    if answered:
        close.share_wait(top, item, state, push=cleared_branch, clear_question=answered)
    elif pr and pending_merge:
        close._refresh_record(top, item, state, pr)
    # Every worker takes the item's lock, so one round at a time reads and updates its record. Codex
    # workers also stop a leftover Codex process and read back a turn it left before the status
    # commit, and leave none running when this ends, whether it succeeds, fails or is interrupted.
    # The round then waits for one of the machine's agent slots.
    with contextlib.ExitStack() as holding:
        def switch_local(reacquire: bool) -> None:
            nonlocal is_native, kind, chosen, building, claude, owner, admission, thread, fresh
            is_native = local_native()
            if is_native:
                kind = kind if claude_frontend else native_kind
                chosen, building = build_choice(kind, is_native)
            claude = (["--model", chosen["model"], "--effort", chosen["effort"]]
                      if _ready(top, config, kind, family, design, is_native) else [])
            owner, admission = box_rounds.fallback_work_slot(
                holding, top, item, kind, chosen, admission,
                is_native=is_native, on_codex=on_codex, building=building, reacquire=reacquire)
            if is_native and reacquire:
                thread, fresh = None, "the Linux machine did not accept the build"

        if is_native:
            owner, admission = holding.enter_context(native.hold(top, item, kind, chosen))
            print(building, flush=True)
        else:
            holding.enter_context(codex.hold(top, item, kind, notes=True))
            if not remote and not on_codex:
                print(building, flush=True)
            had_remote = bool(remote)
            admission, remote = box_rounds.enter_work_slot(holding, top, item, chosen, remote)
            if had_remote and not remote:
                switch_local(False)
        box_rounds.require_recovered(top, item)
        if on_codex and not is_native and not remote:
            codex.recover(top, item)
        saved = codex.record(top, item)
        state = repo.read_state(item, top) or {}
        # Earlier releases kept both fallback chats without recording which tool ran last.
        last = state.get("worker") or (family if saved.get("conversation") and saved.get("claude") else
                                      "codex" if saved.get("conversation") else
                                      "claude" if saved.get("claude") else None)
        previous = bool(last) or state.get("status", "started") != "started"
        moved = (f"its last round ran on {last.title()}" if last else
                 "Forge has no record of which worker its last round ran on")
        question = saved.get("question")
        if question and note is None:
            refuse(REFUSALS["question"], item=item, question=ask_tool.format_worker_question(question, target=item))
        if previous and last != family:  # a failed start leaves nothing of the other to resume
            codex._record(codex._item_file(top, item, ".json", kind), conversation=None,
                          start=None, head=None, claude=None, antigravity=None)
        if is_native:
            session, (session_record, thread, fresh) = None, native.resumable(top, item, owner)
            if saved.get("round_location"):
                thread, fresh = None, "its last round ran on another machine"
            elif claude_frontend and thread and session_record.get("model") != chosen:
                thread, fresh = None, "the model or effort changed"
        else:
            thread, fresh = (codex.conversation(top, item, approval) if on_codex
                             and last == family and not remote and not saved.get("round_location")
                             else (None, "first turn"))
            # A Claude worker continues the item's last session, including in a replacement checkout.
            session = None if on_codex or remote or saved.get("round_location") else saved.get(family)
            if last != family:
                fresh = moved if previous else fresh
            elif session:
                thread = session["id"]
            elif not on_codex and previous:
                fresh = f"Forge has no record of its {family.title()} session on this machine"
        state = repo.read_state(item, top) or {}
        stop = state.get("stop") or {}
        if note is None and stop.get("by") == "owner" and stop.get("worker_round") == state.get("round"):
            note = f"The owner chose {stop['choice']}: {stop['reason']}. Follow the owner's choice."
        close.stuck_round(top, item, state, config)
        if owner_choices.policy_pending(state):
            note = ((note + "\n") if note else "") + (
                "The owner's policy authorized this repair round. Continue with the open functional findings.")
        if "round" in state:
            round_number = state["round"] + 1
        elif session:
            round_number = session["rounds"] + 1
        else:
            turns = codex._item_file(top, item, ".log", kind)
            round_number = 1 + len({(entry["conversation"], entry["turn"])
                                    for line in turns.read_text(encoding="utf-8").splitlines()
                                    if "turn" in (entry := json.loads(line))}) if turns.exists() else 1
        changes = None
        if thread and not merge_first:
            saved = session_record if is_native else session or codex.record(top, item)
            changes = _changes(top, saved.get("head") or saved["start"])
        brief, subject = _brief(match, top, state, findings, failing, note, question, round_number, changes)
        fresh_brief = None
        if thread:
            fresh_brief, _ = _brief(match, top, state, findings, failing, note, question,
                                   round_number)
        repair_note = getattr(args, "repair_note", "")
        prefix = (merge_first + (f"{repair_note}\n" if repair_note else "")
                  + (f"## Why Forge stopped\n\n{stop_reason}\n\n" if stop_reason else ""))
        if conflict_base and merge_first:
            prefix += ("Use this round only to repair the merge. If the repair needs a product decision, "
                       "leave the conflict for the owner and ask a Question.\n\n")
        state["status"] = "fixing" if findings or failing else "working"
        state["worker"] = family
        if selected:
            state["tool"] = selected
        state["round"] = round_number
        admission["round"] = round_number
        if conflict_base or (is_native or remote) and getattr(args, "land_rounds", None) is not None:
            state["land"] = {**(state.get("land") or {}), "rounds": getattr(args, "land_rounds", 0),
                             "stop": state.get("stop")}
        if conflict_base:
            state["land"]["conflict"] = conflict_base
        message = f"{item} is {state['status']}" if not conflict_base else f"Repair the merge for {item}"
        if note is not None:
            message += "\n\nCoordinator note:\n" + ((question + "\n") if question else "") + "Answer: " + note
        repo.commit_state(message, repo.write_state(item, state, top),
                          top=top)
        if remote:
            remote = box_rounds.prepare(top, remote)
            if not remote:
                switch_local(True)
                box_rounds.require_recovered(top, item)
                admission["round"] = round_number
        place = "sample" if repo.sample_data(top, config) else _test_place(top)
        base: str

        def with_tests(prompt: str) -> str:
            return prefix + fullrun.prepare_worker_brief(top, prompt, roles.worker_test_step(place, base, incoming), is_fix=not match["task"])

        repo.record_event(top, item, "work phase", lane_id=admission["id"],
                          phase="fixing_findings" if findings or failing else "building")
        if not remote and saved.get("round_location"):
            box_rounds.record(top, item, round_location=None)
        if is_native:
            base = git("rev-parse", "HEAD", cwd=top)
            brief = with_tests(brief)
            driver = agent_tools.tool(family, native=True)
            options = dict(owner=owner, entry=admission, round_number=round_number, role=role,
                           fresh_brief=with_tests(fresh_brief) if fresh_brief else brief,
                           why=fresh, chosen=chosen, head=base, incoming=incoming)
            if thread:
                driver.resume(top, item, brief, thread, **options)
            else:
                driver.start(top, item, brief, **options)
            return False
        start, clock = repo.now(), time.monotonic()
        outcome = "failed"
        final = None
        asked = ""
        replies: list[str] = []
        try:
            if not remote and not on_codex:
                budget = repo.subagent_budget(config, "build" if design else kind.lower())
                before = review_process.snapshot(top) if design else None

                def before_turn(prompt: str) -> str:
                    # Remembering a new session can commit its identity before the builder starts.
                    nonlocal before, base
                    base = git("rev-parse", "HEAD", cwd=top)
                    if design:
                        before = review_process.snapshot(top)
                    return with_tests(prompt)

                try:
                    notes = round_notes.take(top, item)
                    brief = round_notes.append(brief, notes)
                    if fresh_brief:
                        fresh_brief = round_notes.append(fresh_brief, notes)
                    final = _session_round(item, top, brief, fresh_brief, claude,
                            session, thread, None if fresh == "first turn" else fresh,
                            budget, before_turn,
                            family=family, chosen=chosen, kind=kind)
                except (repo.Refused, OSError) as error:
                    # Only both with split falls back; one tool, or the owner's chosen one, keeps its
                    # failed round.
                    if (conflict_base or not design or config["tools"] != "both" or config["workers"] != "split" or
                            state.get("tool") or
                            review_process.snapshot(top) != before):
                        raise
                    reason = str(error).split("\n", 1)[0].removeprefix("The worker ")
                    chosen = repo.design_models(config, "codex")
                    building = (f"Building {item} with Codex ({chosen['model']}, "
                                f"{chosen['effort']}) because Claude {reason}")
                    message = (f"Claude {reason}; fell back to Codex with "
                               f"{chosen['model']} at {chosen['effort']} effort.")
                    print(message, flush=True)
                    with repo.work_log(top, item).open("a", encoding="utf-8") as out:
                        out.write(message + "\n")
                    if (repo.route(config, "codex", command="work", item=item) == "native"
                            and config["codex_fast"] != "off"):
                        return True  # handed out as this Codex session's frontend subagent
                    ready(top, config, kind, True, design=True)
                    codex.recover(top, item)
                    if previous and last != "codex":
                        codex._record(codex._item_file(top, item, ".json", kind), conversation=None,
                                      start=None, head=None, claude=None)
                    thread, fresh = (codex.conversation(top, item, approval)
                                     if later and last == "codex" else
                                     (None, moved if previous else "first turn"))
                    state["worker"] = "codex"
                    repo.commit_state(f"{item} fell back to Codex",
                                      repo.write_state(item, state, top), top=top)
                    brief, fresh_brief = fresh_brief or brief, None
                    if thread and not merge_first:
                        saved = codex.record(top, item)
                        fresh_brief = brief
                        brief, _ = _brief(match, top, state, findings, failing, note, question,
                                          round_number, _changes(top, saved.get("head") or saved["start"]))
                    on_codex = True
                else:
                    saved = codex.record(top, item)[family]
                    follow = next_commit_nudge()
                    driver = agent_tools.tool(family)
                    options = (dict(chosen=chosen, kind=kind) if on_agy
                               else dict(models=claude, budget=budget))
                    while follow or (notes := round_notes.take(top, item, finish=True)):
                        prompt = follow or round_notes.text(notes)
                        try:
                            reply = driver.resume(top, item, prompt, saved["id"],
                                                  usage_role="nudge" if follow else "primary", **options)
                            replies.append(reply)
                        finally:
                            codex._record(codex._item_file(top, item, ".json", kind),
                                **{family: {**saved, "head": git("rev-parse", "HEAD", cwd=top)}})
                        follow = next_commit_nudge(follow)
                    outcome = "completed"
                    return False
            base = remote["source"] if remote else git("rev-parse", "HEAD", cwd=top)
            brief = with_tests(brief)
            if fresh_brief:
                fresh_brief = with_tests(fresh_brief)
            name = f"{match['key']} · {subject}" if match["task"] else f"Fix · {subject}"
            if len(name) > 60:
                prefix = name[:59]
                name = (prefix.rstrip() if name[59].isspace() else
                        prefix.rsplit(" ", 1)[0] or prefix) + "…"
            if remote:
                print(f"{building} on {remote['host']}", flush=True)
                related = codex._item_file(top, item, ".related-tests.txt", "Build")
                paths = {top.resolve().as_posix(): "{forge-checkout}",
                         HERE.as_posix(): "{forge-install}",
                         related.as_posix(): "{forge-related-tests}"}
                # shortcut: the remote request has one brief, until it can resume a conversation.
                brief = round_notes.append(brief, round_notes.take(top, item, last=True))
                for path in sorted(paths, key=len, reverse=True):
                    brief = brief.replace(path, paths[path])
                request = box_rounds.Request(
                    "work", item, family, chosen["model"], chosen["effort"],
                    remote["source"], remote["base"],
                    {"kind": kind, "name": name, "brief": brief, "design": design,
                     "approval": approval, "note": note,
                     "related_tests": related.read_text(encoding="utf-8")
                     if "{forge-related-tests}" in brief else ""})
                remote_result = box_rounds.run(top, request, remote, admission)
                result = {"status": remote_result.outcome}
                outcome = remote_result.outcome
                final = remote_result.output
                replies.append(remote_result.nudged)
            else:
                driver = agent_tools.tool("codex")
                options = dict(kind=kind, name=name, fresh=fresh, approval=approval, usage_activity="build",
                               note=note, fresh_prompt=fresh_brief, design=design, effort=chosen["effort"],
                               coordinator_notes=lambda: round_notes.take(top, item),
                               on_thread=(lambda _: print(building, flush=True)) if on_codex else None)
                result = (driver.resume(top, item, brief, thread, **options) if thread
                          else driver.start(top, item, brief, **options))
                outcome = "completed" if result["status"] == "completed" else "failed"
                final = (result.get("text") or "") if outcome == "completed" else None
                follow = next_commit_nudge(completed=outcome == "completed")
                while outcome == "completed" and (follow or (notes := round_notes.take(top, item, finish=True))):
                    again = driver.resume(top, item, follow or round_notes.text(notes),
                                          result["conversation"], kind=kind, name=name, fresh="",
                                          approval=approval, design=design, effort=chosen["effort"],
                                          same_thread=not follow, usage_activity="build",
                                          usage_role="nudge" if follow else "primary")
                    if again["status"] != "completed":
                        result, outcome = again, "failed"
                    else:
                        replies.append(again.get("text") or "")
                    follow = next_commit_nudge(follow, completed=outcome == "completed")
        finally:
            round_notes.seal(top, item)
            if not remote and not repo.merge_open(top):
                _restore_settings(item, top, state)
            if final is not None:
                asked = questions(final, *replies)
                identity = repo.record_event(top, item, "worker question", question=asked) if asked else None
                codex._record(codex._item_file(top, item, ".json", kind),
                              builder_report=native.builder_report(top, [final, *replies])
                              if outcome == "completed" and not asked else None,
                              question=asked or None, question_id=identity)
                if asked:
                    print(f"{ask_tool.format_worker_question(asked, target=item)}\nNext: forge work {item} --note \"<answer>\"")
            repo.record_timing(top, item, "worker round", start, clock, outcome, chosen)
            repo.require_finished_merge(top, item)
            if asked:
                close.share_wait(top, item, state, question=(asked, identity) if identity else None)
            elif pr and (note is not None or pending_merge):
                close._refresh_record(top, item, state)
            if left := _git_status(top, "-uall").splitlines():
                print("Warning: the worker ended its round with changes left uncommitted, so the review "
                      f"won't see them: {', '.join(line.split(maxsplit=1)[1] for line in left)}.")
        if result["status"] != "completed":
            driver = family.title() if remote else "Codex"
            why = (f"{driver} reported it {result['status']}" if result["status"]
                   else f"{driver} never reported its end")
            refuse(REFUSALS["turn"], why=why, log=repo.work_log(top, item), item=item)
    return False


def _recover_merge(top: Path, item: str, selected: str | None, note: str | None) -> None:
    cfg = routing.routed(top, repo.config(top, ref="HEAD"))
    state, saved = repo.read_state(item, top) or {}, codex.record(top, item)
    kind = "Build" if "/" in item or state.get("fix_kind") == "backend" else "Lite"
    family, chosen, _ = repo.worker(cfg, kind.lower(), False, selected or state.get("tool"))
    base, incoming = git("rev-parse", "HEAD", cwd=top), git("rev-parse", "MERGE_HEAD", cwd=top)
    prompt = commit_nudge(top, base, incoming)
    if note:
        prompt += f"\nCoordinator note: {note}\n"
    if repo.route(cfg, family, command="work", item=item) == "native" and (
            family != "codex" or cfg["codex_fast"] != "off"):
        with native.hold(top, item, kind, chosen) as (owner, entry):
            _, thread, why = native.resumable(top, item, owner)
            native.hand_out(top, item, owner, entry, state.get("round", 0) + 1, "worker",
                            prompt, prompt, thread, why, chosen, family, base, incoming)
        return
    models = _ready(top, cfg, kind, family, False, False)
    with codex.hold(top, item, kind), machine.agent_slot(top, "work", item, chosen["model"], chosen["effort"]):
        if family == "codex":
            codex.run(top, item, kind, item, prompt, "full-access", saved.get("conversation"),
                      model=chosen["model"], effort=chosen["effort"], usage_activity="build")
        else:
            session = saved.get(family)
            _session_round(item, top, prompt, None, models, session, session["id"] if session else None,
                           None, repo.subagent_budget(cfg, kind.lower()), None, family=family, chosen=chosen, kind=kind)
        repo.require_finished_merge(top, item)


def questions(*answers: str) -> str:
    """The trailing Question: blocks of a round's last messages, each once."""
    return "\n\n".join(dict.fromkeys(match[1] for answer in answers
        if (match := re.search(r"(?:\A|\n\s*\n)(Question:.*)\Z", answer.strip(), re.S))))


def _dirty_after_restore(top: Path, item: str, state: dict[str, Any]) -> bool:
    _restore_settings(item, top, state)
    return repo.merge_open(top) or bool(_git_status(top, "-uall"))


def _git_status(top: Path, *args: str) -> str:
    # The owner can commit a stop while the worker checks its checkout.
    return git("status", "--porcelain", *args, cwd=top, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"})


def _restore_settings(item: str, top: Path, state: dict[str, Any]) -> None:
    if _git_status(top, "--", "forge.toml") and not task.settings_allowed(item, top, state):
        merging = repo.merge_open(top)
        source, name = ("MERGE_HEAD", "the incoming merge") if merging else ("HEAD", "this branch")
        git("restore", f"--source={source}", "--staged", "--worktree", "--", "forge.toml", cwd=top)
        print(f"Restored uncommitted forge.toml changes from {name}; settings change in their own fix.",
              flush=True)


def ready(top: Path, config: dict[str, Any], kind: str, on_codex: bool,
          design: bool = False, native: bool = False) -> list[str]:
    """Readiness and model flags for the existing cold-read and intake callers."""
    return _ready(top, config, kind, "codex" if on_codex else "claude", design, native)


def _ready(top: Path, config: dict[str, Any], kind: str, family: str,
           design: bool, native: bool) -> list[str]:
    driver = agent_tools.tool(family, native=native)
    if problem := driver.health():
        if driver.route == "cli":
            refuse((problem, antigravity.INSTALL))
        if config["tools"] != "both":
            refuse(repo.REFUSALS["tool_missing"], tool=config["tools"], name=driver.private_sdk)
        refusal = "sdk" if family == "codex" else "claude_sdk"
        refuse(REFUSALS[refusal], problem=problem, top=repo.quote(top))
    if family == "antigravity":
        if not design:
            repo.worker_models(config, kind.lower(), family)
        return []
    if family == "claude":
        # A worker always names its models; a cold read with no entry runs on Claude's own.
        chosen = (repo.design_models(config, "claude") if design else
                  (repo.models if kind == "Grill" else repo.worker_models)(config, kind.lower(),
                                                                          "claude"))
        return ["--model", chosen["model"], "--effort", chosen["effort"]] if chosen else []
    if not design:  # a design round's Codex models are design_models', which never refuse
        codex.settings(config, kind)
    codex.require_trust(top)  # before the status commit, so a refusal changes nothing
    return []


def _approval(key: str, item: str, top: Path) -> str:
    """The story's approval, read from its own branch, where approvals are committed, else from the
    default branch once that branch is gone; refused when the story's record has none, when the
    approved part of the story doc changed since, until it is approved again, and when the
    checkout's own story doc, which the brief is made from, isn't the approved one."""
    doc = f"plans/{key}.md"
    base = f"story/{key}"
    # Only a gone branch falls back: a doc deleted on the branch refuses below as a change.
    if repo.run("git", "rev-parse", "--verify", "-q", f"{base}^{{commit}}").returncode:
        base = task.main_ref()
    state = task.show(base, repo.state_path(key))
    approved = (json.loads(state or "{}").get("approval") or {}).get("hash")
    if not approved:
        refuse(task.REFUSALS["not_approved"], key=key)
    if approved != task.approval_hash(task.show(base, doc) or ""):
        refuse(task.REFUSALS["changed"], key=key)
    # The story's own worktree holds the doc its next approval reads, uncommitted edits included.
    planning = story.stories_here(top).get(key)
    if planning and approved != task.approval_hash(story._text(planning / doc)):  # pyright: ignore[reportPrivateUsage]
        refuse(task.REFUSALS["changed"], key=key)
    if approved != task.approval_hash(story._text(top / doc)):  # pyright: ignore[reportPrivateUsage]
        if design.kept_plan(top, key) != story._text(top / doc):  # a design part's redraw keeps the approval
            refuse(REFUSALS["brief"], item=item, key=key, top=top, base=base, doc=doc)
        return task.approval_hash(story._text(top / doc)) or approved
    return approved


def _changes(top: Path, start: str) -> tuple[str, set[str]]:
    """Return the turn summary and changed paths, including untracked files and both sides of renames."""
    if repo.run("git", "cat-file", "-e", f"{start}^{{commit}}", cwd=top).returncode:
        start = git("hash-object", "-w", "-t", "tree", "--stdin", cwd=top)
        commits = "The previous commit is unavailable, so the list covers the entire checkout."
    else:
        commits = git("log", "--oneline", f"{start}..HEAD", cwd=top) or "None."
    files = repo.checkout_changes(top, start)
    paths = {path for line in files.splitlines() for path in line.split("\t")[1:]}
    return (f"\n## Since your last turn\n\nThe new commits:\n\n{commits}\n\nChanged files in "
            "the checkout since your last turn ended, new files included:\n\n"
            f"```text\n{files}```\n"), paths


def _fix_round(top: Path, item: str, state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """A published screen change can fail CI before its first review."""
    from forge import review, time_records

    tests = [("Tests on the close run", state["tests"])] if state.get("tests") else []
    result = state.get("review") or {}
    last_ci = next((e for e in reversed(time_records.read(top, "events"))
                    if e.get("item") == item and e.get("event") == "CI result"), {})
    if result or last_ci.get("outcome") == "failed":
        tests.extend(_failing(state["branch"]))
    return [finding for _, finding in review.blocking(result)], tests


def _failing(branch: str) -> list[tuple[str, str]]:
    try:  # gh exits non-zero when a check fails, so read what it printed either way
        checks = json.loads(repo.run("gh", "pr", "checks", branch, "--json", "name,bucket,link").stdout)
    except ValueError:  # no pull request yet
        return []
    failing = []
    for check in checks if isinstance(checks, list) else []:
        if check.get("bucket") == "fail":
            job = re.search(r"/job/(\d+)", check.get("link") or "")
            log = ""
            if job:
                view = repo.run("gh", "run", "view", "--job", job[1], "--log-failed")
                log = view.stdout
                if view.returncode:
                    # gh run view needs the whole workflow to finish, even for a completed job.
                    download = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/actions/jobs/{job[1]}/logs")
                    if download.returncode == 0:
                        log = download.stdout
            lines = log.splitlines()
            start = next((n for n in range(len(lines) - 1, -1, -1)
                          if "Failed tests:" in lines[n]), len(lines))
            end = next((n + 1 for n in range(start, len(lines))
                        if "Full test log:" in lines[n]), start)
            picked = sorted(set(range(max(0, len(lines) - 30), len(lines))) | set(range(start, end)) |
                            {n for n, line in enumerate(lines)
                             if fasttest.CASE_REPORT in line or "Done-when proof:" in line})
            failing.append((check.get("name", "a check"), "\n".join(lines[n] for n in picked)))
    return failing


def _test_place(top: Path) -> str:
    default = repo.default_branch(top)
    try:
        return repo.default_config(top, at=f"origin/{default}")["test_place"]
    except repo.Refused as exc:
        if exc.entry != repo.REFUSALS["no_config"]:
            raise
        return repo.config(top)["test_place"]


def _brief(match: re.Match[str], top: Path, state: dict[str, Any],
           findings: list[dict[str, Any]], failing: list[tuple[str, str]],
           note: str | None = None, question: str | None = None,
           round_number: int = 1, changes: tuple[str, set[str]] | None = None) -> tuple[str, str]:
    """The brief from templates/brief.md, where `<!-- if NAME -->` blocks stay only when NAME is
    on, and its subject: the task's name, or the fix's why."""
    on: set[str] = set()
    design_text = ""
    untyped_fix = False
    settings_text = SETTINGS_ALLOWED if task.settings_allowed(match[0], top, state) else SETTINGS
    values: dict[str, str] = {
        "settings": settings_text,
        "test_step": "{forge-test-step}",
        "checkout": top.resolve().as_posix(),
        "start_here": START_HERE,
        "file_ownership": FILE_OWNERSHIP,
        "story_files": STORY_FILES,
        "review_loop": REVIEW_LOOP,
        "live_run": LIVE_RUN,
        "handover": (HERE / "templates" / "handover.md").read_text(encoding="utf-8").strip(),
        "delegation": (HERE / "templates" / "delegation.md").read_text(encoding="utf-8").strip()}
    if note is not None:
        on.add("coordinator")
        values["coordinator"] = note
    if question:
        on.add("answer")
        values.update(question=question, answer=note or "")
    if match["task"]:
        text = (top / "plans" / f"{match['key']}.md").read_text(encoding="utf-8")
        design_text = text
        doc, parsed = task.sections(text), story.parse(text)
        row = task.rows(doc).get(match["task"], {})
        covers = {int(n) for n in re.findall(r"\d+", row.get("Covers", ""))}
        subject = row.get("Name", "")
        moving = re.search(r"^New moving parts:.*", doc.get("Tasks", ""), re.M | re.S)
        on.add("task")
        facing = row.get("User-facing", "").strip().lower()
        user_facing = facing in ("yes", "true")
        scope = task.cell_list(row.get("Scope", ""))
        known_non_ui = facing in ("no", "false") and bool(scope)
        topic_text = "\n".join((*row.values(), doc.get("Why", ""),
                               *(story.item(parsed, n, True) for n in parsed["done"] if n in covers)))
        owed = read_notes.brief(top, f"{match['key']}/{match['task']}")
        if owed:
            on.add("owed")
        values.update(
            owed=owed,
            title=doc["#"], what=doc.get("What changes for you", ""), why=doc.get("Why", ""),
            done="\n".join(story.item(parsed, n, n in covers) for n in parsed["done"]),
            risks=doc.get("Risks", ""), notes=doc.get("Notes", ""),
            moving=moving[0].strip() if moving else "New moving parts: none",
            row="\n".join(f"| {' | '.join(cells)} |" for cells in (
                list(row), ["---"] * len(row), list(row.values()))),
            covers=row.get("Covers", ""), scope=row.get("Scope", ""), tests=row.get("Tests", ""),
            existing_tests=_existing_tests(top, f"{match['key']}/{match['task']}",
                                           scope))
    else:
        on.add("fix")
        scope = []
        fix_kind = state.get("fix_kind")
        user_facing = fix_kind == "ui"
        # Older fixes may also have received the mechanical default without choosing it.
        untyped_fix = fix_kind in (None, "mechanical") and not state.get("fix_kind_explicit")
        subject = state.get("why", "")
        values.update(why=subject, done=state.get("done_when", ""),
                      interfaces=", ".join(f"`{pattern}`" for pattern in
                                           repo.config(top)["interfaces"]) or "none",
                      allowance=state.get("allow_large") or "No recorded allowance")
        known_non_ui = bool(state.get("fix_kind_explicit") and fix_kind and not user_facing)
        topic_text = "\n".join((values["why"], values["done"]))
    sample_data = repo.sample_data(top)
    values["prototype_proof"] = sample_proof() if sample_data else ""
    if not sample_data:
        on.add("automated")
    if not sample_data and not match["task"] and repo.is_prototype(top):
        if design.working_build(top, story.landed_ref(top)):
            template = (HERE / "templates" / "brief.md").read_text(encoding="utf-8")
            values["prototype_proof"] = template.split("<!-- prototype-proof -->\n", 1)[1].split(
                "<!-- sample-data-proof -->\n", 1)[0].strip()
    if user_facing:
        on.add("user-facing")
    summary, changed = changes or ("", None)
    inline_design = user_facing or untyped_fix or changed is not None
    values["design_context"], owned_design = design_context(
        top, design_text, user_facing, inline_design=inline_design, changed=changed)
    values["theme_file"] = " (`apps/web/src/index.css`)" if (top / "apps/web/src/index.css").is_file() else ""
    if owned_design and inline_design:
        on.add("screen-design")
        values["design_folder"] = owned_design
    values["summary"] = (f"Fix round {round_number} on {subject}." if round_number > 1 else
                         f"Build {subject} for {match['key']}." if match["task"] else
                         f"Fix: {subject}.")
    if findings or failing:
        on.add("fix-round")
        values["findings"] = "\n".join(
            f"- {f.get('priority')} {f.get('title', '')} "
            f"({':'.join(str(p) for p in (f.get('file'), f.get('line')) if p) or 'no file'}): "
            f"{f.get('body', '')}"
            for f in findings) or "None."
        values["checks"] = "\n\n".join(
            f"### {name}\n\n```\n{tail}\n```" for name, tail in failing) or "None."
    if changed is not None:
        brief = values["summary"] + "\n\nThe earlier brief in this conversation still applies.\n"
        brief += f"Work in the checkout at `{values['checkout']}`.\n"
        brief += "\n" + START_HERE + "\n"
        brief += "\n" + values["design_context"] + "\n"
        if user_facing:
            brief += ("\nApply DESIGN.md's theme tokens, type and colours to the app's theme file"
                      + values["theme_file"] + ".\n")
            brief += ("Build no screen on the untouched starter theme unless `docs/design/tokens.json` "
                      "exists. `docs/design/tokens.json`, when it exists, is the approved theme. Copy "
                      "it into the theme file by name before the first screen; a theme the client "
                      "approved as neutral counts once its copy is saved there.\n")
            if owned_design:
                brief += (f"Build each screen you touch that is marked Build now at sign-off, or, "
                          f"until sign-off can mark screens Build now, that your Done-when items "
                          f"name, with the components and fields its section of "
                          f"`{owned_design}SCREENS.md` lists. Build nothing for any other screen "
                          f"or field.\n")
        if match["task"]:
            brief += (f"\nScope: {values['scope']}\nTests: {values['tests']}\n"
                      f"Existing related tests: {values['existing_tests']}.\n"
                      f"\n## Current Done when\n\n{values['done']}\n")
            if values["owed"]:
                brief += f"\n{values['owed']}\n"
        brief += "\n" + values["delegation"] + "\n"
        brief += "\n" + FILE_OWNERSHIP + "\n"
        brief += "\n" + STORY_FILES + "\n"
        brief += "\n" + settings_text + "\n"
        brief += "\nNever run `forge stop`: only a person can stop a run, after confirmation in the host.\n"
        brief += "\n" + REVIEW_LOOP + "\n"
        if user_facing:
            brief += "\n" + LIVE_RUN + "\n"
        brief += ("\nBefore you stop, " + values["test_step"] + "\n")
        if not sample_data:
            brief += ("\n`forge close` pushes the committed branch and runs CI on every platform. "
                      "CI output reaches you in your next round. If you need CI evidence, commit and "
                      "stop instead of asking the coordinator to push or run CI. CI is the merge gate. "
                      "Commit your local proof in the `Proof list:` without waiting for CI results or timings.\n")
        if note is not None:
            brief += f"\n## From the coordinator\n\n{note}\n"
        if question:
            brief += f"\n## Your pending question\n\n{question}\n\nThe coordinator answered: {note or ''}\n"
        if findings or failing:
            brief += (f"\n## Fix round\n\n### Open serious findings\n\n{values['findings']}\n"
                      f"\n### Failing checks\n\n{values['checks']}\n")
        return brief + summary + "\n" + values["handover"] + "\n" + values["prototype_proof"] + "\n", subject
    values["standards"] = (HERE / "standards.md").as_posix()
    values["release_notes"] = (HERE / "release-notes").as_posix()
    values["conventions"] = str(CONVENTIONS)
    if re.search(r"\b(?:api[ -]+(?:types|contract)|openapi\.json)\b", topic_text, re.I):
        on.add("api-types-move")
    if not known_non_ui or re.search(
            r"\b(?:playwright|cypress|checkscreen|browser[ -]+tests?)\b|\.spec\.|"
            r"\b(?:apps/web|web|frontend)/", topic_text.replace("\\", "/"), re.I):
        on.add("browser")
    else:
        on.add("browser-reference")
    if user_facing or "browser" in on or untyped_fix:
        on.add("screens")
    uncertain = untyped_fix or bool(match["task"] and not scope)
    if uncertain or re.search(r"\b(?:features?|modules?|record[ -]+(?:kinds?|types?))\b", topic_text, re.I):
        on.add("starter-feature")
    if uncertain or re.search(r"\b(?:tools?|mcp|prompts?|resources?|agents?|reports?)\b", topic_text, re.I):
        on.add("agent-tools")
    database_scope = any(re.search(r"(?:^|[/\\])(?:migrations|prisma|models)(?:[/\\.]|$)", path, re.I)
                         for path in scope)
    if uncertain or database_scope or re.search(
            r"\b(?:databases?|tables?|columns?|index(?:es|ices)?|constraints?|migrations?|schemas?|"
            r"prisma|alembic|quer(?:y|ies)|modules?|notifications?)\b|\.sql\b", topic_text, re.I):
        on.add("database")
    else:
        on.add("database-reference")
    if sample_data:
        on.discard("browser")
    text = (HERE / "templates" / "brief.md").read_text(encoding="utf-8")
    text = text.split("<!-- prototype-proof -->\n", 1)[0]
    text = re.sub(r"<!-- if ([\w-]+) -->\n(.*?)<!-- end -->\n",
                  lambda block: block[2] if block[1] in on else "", text, flags=re.S)
    return Template(text).safe_substitute(values), subject


def sample_proof() -> str:
    """The same sample-data proof in the full brief and an unfinished-round reminder."""
    return (HERE / "templates" / "brief.md").read_text(encoding="utf-8").split(
        "<!-- sample-data-proof -->\n", 1)[1].strip()


def commit_nudge(top: Path, base: str, incoming: str = "") -> str:
    """Ask the worker to finish the round using its repo's selected test place."""
    merging = repo.merge_open(top)
    cfg = repo.config(top, ref="HEAD" if merging else None)
    sample = repo.sample_data(top, cfg)
    lead = ("Git has a merge open. Resolve the merge conflicts and stage the files. "
            "Keep the incoming forge.toml unless this change allows settings edits. "
            "Commit the merge with the Git hooks enabled. Follow these check instructions. $test_step\n"
            if merging else COMMIT_NUDGE)
    place = "sample" if sample else _test_place(top)
    prompt = Template(lead).substitute(test_step=roles.worker_test_step(place, base, incoming))
    return prompt + ("\n" + sample_proof() + "\n" if sample else "")


def design_context(top: Path, text: str, user_facing: bool, *, review_base: str = "",
                   inline_design: bool = True, changed: set[str] | None = None) -> tuple[str, str]:
    """The same design and short skill guidance on both hosts; only an owned canvas sets a gate."""
    from forge import autoreview, roles, sync

    body = task.sections(text).get("What changes for you", "")
    named = re.search(r"^Design: (docs/design/[^/\s]+/) \(", body, re.M)
    folder = owned = named[1] if named else ""
    if not text and repo.config(top)["stage"] == "prototype":
        folder = "docs/design/prototype/"
        owned = folder if repo.is_prototype(top) else ""
    elif re.search(r"^Design: none \(", body, re.M):
        folder = "docs/design/prototype/" if (top / "docs/design/prototype").is_dir() else ""
    parts = ["## Design context"]
    if folder:
        parts.append(("Approved design: " if owned else "Design context only: ") + folder)
        if not owned:
            parts.append("Use this signed canvas as context only; its listed components and fields add no requirement.")
        files = sorted(path.relative_to(top).as_posix() for path in (top / folder).rglob("*") if path.is_file())
        parts.append("Screens, images and design files (open the images when checking screens):\n"
                     + "\n".join(f"- `{path}`" for path in files))
    names = ["PRODUCT.md", "DESIGN.md"] if inline_design else []
    if not inline_design:
        parts.append("Open `PRODUCT.md` for product goals and `DESIGN.md` for design rules if your work needs them.")
        if folder:
            parts.append(f"Open `{folder}SCREENS.md` if your work needs the screen requirements.")
    elif folder:
        names.append(folder + "SCREENS.md")
    generated = autoreview.generated_paths(top, review_base, "HEAD", [
        name for name in names if (top / name).is_file()]) if review_base else set()
    for name in names:
        if changed is not None and name not in changed:
            parts.append(f"`{name}` (unchanged)")
            continue
        path = top / name
        if path.is_file() and name in generated:
            size = repo.git("cat-file", "-s", f"HEAD:{name}", cwd=top)
            content = f"generated: {name} ({size} bytes)"
        else:
            content = path.read_text(encoding="utf-8").strip() if path.is_file() else "Missing."
        parts.append(f"### {name}\n\n" + content)
    if user_facing:
        parts += ["### impeccable and emil-design-eng\n\n"
                  "Follow the design-skill rules in the Frontend section of the standards page.",
                  "### frontend\n\n" + roles.ROLES["frontend"][2].removeprefix(roles.BUILD).strip()]
    audit = sync._synced_text(".codex/skills/test-audit/SKILL.md", "skills/test-audit/SKILL.md")
    parts.append("### test-audit\n\n" + audit.split("## Authoring gate\n", 1)[1].split("## Junk patterns", 1)[0].strip())
    return "\n\n".join(parts), owned


def _existing_tests(top: Path, item: str, scope: list[str]) -> str:
    """The checkout's test files that name a Scope file or folder, listed for the brief."""
    # ponytail: a whole-word match on each entry's last plain name (`board` for `web/board.py`), so
    # a common name such as `index` lists more tests than it should; match imports if that's noisy.
    names = sorted({Path(plain[-1]).stem for entry in scope
                    if (plain := [p for p in Path(entry).parts if not set(p) & set("*?[")])})
    patterns = [arg for name in names for arg in ("-e", name)]
    found = repo.run("git", "grep", "-l", "-w", "-F", *patterns, "--", *TEST_PATHS,
                     cwd=top).stdout.splitlines() if names else []
    listed = ", ".join(f"`{path}`" for path in found)
    if len(listed) > RELATED_TEST_LIST_LIMIT:
        path = codex._item_file(top, item, ".related-tests.txt", "Build")
        path.write_text("\n".join(found) + "\n", encoding="utf-8")
        return f"{len(found)} files listed in `{path.as_posix()}`"
    return listed or "none found"


def _agy_turn(item: str, top: Path, brief: str, chosen: dict[str, str], kind: str,
              resume: str | None, session: dict[str, Any] | None = None, *, usage_role: str = "primary") -> str:
    with repo.record_run(top, item, "worker", family="antigravity", **chosen) as ran:
        ran["model_kind"] = kind.lower()
        try:
            result = antigravity.turn(top, item, brief, cwd=top, mode="full", model=chosen["model"],
                                      effort=chosen["effort"], again=f"forge work {item}", ran=ran,
                                      resume=resume, usage_activity="build", usage_role=usage_role)
        finally:
            if session is not None and ran.get("chat"):
                session["id"] = ran["chat"]
        ran["outcome"] = "completed"
    final = result["text"]
    print(final, flush=True)
    with repo.work_log(top, item).open("a", encoding="utf-8") as out:
        out.write(final + "\n")
    return final


def _session_round(item: str, top: Path, brief: str, fresh_brief: str | None, models: list[str],
            session: dict[str, Any] | None, resume: str | None, why: str | None,
            budget: dict[str, str],
            before_turn: Callable[[str], str] | None, *, family: str,
            chosen: dict[str, str], kind: str) -> str:
    """Resume with the short brief, or start again with the whole brief if the session is gone."""
    path = codex._item_file(top, item, ".json", "Fix")
    log = repo.work_log(top, item)
    rounds = session["rounds"] if session else 0
    on_agy = family == "antigravity"
    driver = agent_tools.tool(family)
    options = (dict(chosen=chosen, kind=kind) if on_agy else dict(models=models, budget=budget))
    try:
        if resume:
            codex.remember(top, item)
            if before_turn is not None:
                brief = before_turn(brief)
            size = log.stat().st_size if log.exists() else 0
            try:
                return driver.resume(top, item, brief, resume, **options)
            except antigravity.NoSession:
                pass
            except repo.Refused:
                # Claude refuses a session it doesn't have before the turn starts, with this line.
                output = log.read_bytes()[size:].decode("utf-8", "replace")
                if on_agy or "No conversation found" not in output:
                    raise
            why = f"{family.title()} no longer has session {resume}"
        if why:
            message = f"Starting a new {family.title()} session with the whole brief, because {why}."
            print(message, flush=True)
            with log.open("a", encoding="utf-8") as out:
                out.write(message + "\n")
        # A replaced session keeps the item's round count.
        fresh_session = {"checkout": str(top), "start": git("rev-parse", "HEAD", cwd=top),
                         "rounds": rounds}
        if not on_agy:
            session = {**fresh_session, "id": str(uuid.uuid4())}
            codex._record(path, **{family: session})
            if os.environ.get("FORGE_BOX_GUEST") != "1":
                codex.remember(top, item, codex._json(path))
        prompt = fresh_brief or brief
        if before_turn is not None:
            prompt = before_turn(prompt)
        if on_agy:
            try:
                return driver.start(top, item, prompt, session=fresh_session, **options)
            finally:
                if "id" in fresh_session:
                    session = fresh_session
        return driver.start(top, item, prompt, session_id=session["id"], **options)
    finally:
        if session:
            codex._record(path, **{family: {**session, "rounds": rounds + 1,
                                           "head": git("rev-parse", "HEAD", cwd=top)}})


def _run(item: str, top: Path, brief: str, models: list[str], budget: dict[str, str],
         *, resume: str | None = None, session_id: str | None = None, usage_role: str = "primary") -> str:
    """Drive the isolated Claude SDK; stream its messages to the terminal and the log."""
    log = repo.work_log(top, item)
    if problem := agent_tools.tool("claude").health():
        refuse(REFUSALS["claude_sdk"], problem=problem, top=repo.quote(top))
    command = [str(claude_sdk.python()), str(claude_sdk.TURN)]
    # Init writes the stock helper pair explicitly, so compare values here.
    diagnostic_budget = repo.CLAUDE_GRILL_DEFAULT if budget == repo.SUBAGENT_DEFAULT else budget
    request = {"prompt": brief, "cwd": str(top),
               "model": models[models.index("--model") + 1],
               "effort": models[models.index("--effort") + 1],
               "permission_mode": "bypassPermissions", "add_dirs": [str(CONVENTIONS)],
               "resume": resume, "session_id": session_id,
               "agents": {name: {"description": description, "prompt": instructions,
                                 **(diagnostic_budget if kind == "review" else budget)}
                          for name, (kind, description, instructions) in
                          {**roles.ROLES, "general-purpose": roles.ROLES["worker"]}.items()}}
    final_result = None
    buffer_limit = None
    with repo.record_run(top, item, "worker", family="claude",
                         model=models[models.index("--model") + 1],
                         effort=models[models.index("--effort") + 1]) as ran, \
            run_usage.track(top, item, "build", family="claude", role=usage_role, ran=ran) as tracker, \
            log.open("a", encoding="utf-8", buffering=1) as out, subprocess.Popen(
            command, cwd=top, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            env=machine.worker_env(), **codex.GROUP) as worker, \
            machine.agent_process(worker, log):
        out.write(f"--- forge work {item} at {repo.now()}\n")
        worker._stdin_write(json.dumps(request))
        for line in worker.stdout:
            out.write(line)
            try:
                event = json.loads(line)
            except ValueError:
                event = None
            if isinstance(event, dict):
                if event.get("type") == "buffer_limit":
                    buffer_limit = event["mib"]
                line = repo.claude_output(top, item, ran, event, tracker=tracker)
                # A result after no model turn (the prompt used up before the model ran) is no round.
                if (event.get("type") == "result" and not event.get("parent_tool_use_id")
                        and event.get("num_turns") != 0 and (event.get("result") or event.get("errors"))):
                    final_result = line.rstrip("\n")
            if line and (not isinstance(event, dict) or event.get("type") == "result"
                         or os.environ.get("FORGE_BOX_GUEST") == "1"):
                print(line, end="", flush=True)
        worker.wait()
        ran["outcome"] = "completed" if worker.returncode == 0 and final_result is not None else "failed"
    if worker.returncode:
        if buffer_limit is not None:
            refuse(REFUSALS["claude_buffer"], limit=buffer_limit, item=item)
        refuse(REFUSALS["failed"], status=worker.returncode, log=log, item=item)
    if final_result is None:  # every Claude turn ends with a result event
        refuse(REFUSALS["no_turn"], log=log, top=top, item=item)
    return final_result


COMMANDS = [{
    "words": "work", "run": "work", "changes_state": True,
    "help": "Run the configured worker on a task or fix",
    "args": [(('item',), {}), (('--note',), {"metavar": "TEXT", "help": "guide this round of work"}),
             (("--tool",), {"choices": ["claude", "codex", "antigravity"], "metavar": "FAMILY",
                            "help": "build this item with this tool, now and in later rounds"})],
    "position": 130,
    "listing": '| `forge work <item>` | Runs the first build or a fix round; `--tool <family>` chooses the builder family and `--note "<text>"` guides the round |',
}]
