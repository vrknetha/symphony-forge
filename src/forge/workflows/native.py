"""Native coordinator handback command; offer/hold/report helpers live in native_offer."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from forge import native_usage
from forge.workflows import repo_runtime as repo
from forge.workflows import codex_records as codex, lane_state as machine, native_offer
from forge.workflows.native_offer import (
    Iterator as Iterator,
    contextmanager as contextmanager,
    redirect_stdout as redirect_stdout,
    Path as Path,
    Any as Any,
    urlsplit as urlsplit,
    repo as repo,
    ask_tool as ask_tool,
    codex as codex,
    contextsize as contextsize,
    machine as machine,
    round_notes as round_notes,
    UNKNOWN_USAGE as UNKNOWN_USAGE,
    native_session as native_session,
    offer_json as offer_json,
    parent_ids as parent_ids,
    session as session,
    session_id as session_id,
    _coordinator_directory as _coordinator_directory,
    coordinator_hook as coordinator_hook,
    _coordinator_repo as _coordinator_repo,
    _saved_codex_coordinator as _saved_codex_coordinator,
    coordinator_warnings as coordinator_warnings,
    hold as hold,
    _start as _start,
    offer as offer,
    pending_offer as pending_offer,
    resumable as resumable,
    hand_out as hand_out,
    _builder_summary as _builder_summary,
    builder_report as builder_report,
    current_report as current_report,
    lock_alive as lock_alive,
    worker_alive as worker_alive,
    cancel as cancel,
    opening_pin as opening_pin,
)

COMMANDS = [{"words": "handback", "run": "handback", "changes_state": True, "position": 36,
             "help": "Record the result of a session subagent",
             "args": [(("item",), {"metavar": "target"}), (("--text",), {}),
                      (("--round",), {"type": int, "required": True}),
                      (("--subagent",), {"required": True})],
             "listing": "| `forge handback <target>` | Records a session subagent result and frees its held place |"}]


def handback(args: Any) -> int:
    from forge.workflows import story

    owner, top = session(), repo.root()
    path = codex._item_file(top, args.item, ".json", "Build")
    if not codex._json(path).get("pending"):
        path = codex._item_file(top, args.item, ".json", "Grill")
    lock = path.with_suffix(".lock")
    kept = False
    with codex._one_at_a_time(lock):
        pending = codex._json(path).get("pending")
        held = codex._json(lock)
        owned = pending and pending["session"] == owner["id"] and round_notes.owned(
            lock, pending["entry"]["process"])
        if not pending or args.round != pending["result"]["round"]:
            root = machine.main_checkout(top).as_posix()
            for entry in machine.entries():
                if (entry.get("native") and entry.get("session") == owner["id"]
                        and entry.get("repo_root") == root and entry.get("item") == args.item
                        and entry.get("round") == args.round):
                    machine.leave(entry)
            message = "That round was stopped or replaced, so Forge recorded nothing."
            if owned:
                number = pending["result"]["round"]
                subagent = pending.get("subagent") or "<id>"
                raise repo.Refused(f"{message} Round {number} is open in this session.",
                                   f"forge handback {args.item} --round {number} "
                                   f'--subagent {subagent} --text "<its final report>"')
            raise repo.Refused(message, "")
        if not owned:
            what, command = ("build round", "work") if "role" in pending else ("read", "read")
            raise repo.Refused(f"This session has no pending {what} for that target.",
                               f"forge {command} {args.item}")
        if not args.subagent.strip():
            raise repo.Refused("Give the subagent's id with its result.", "")
        if pending.get("subagent") and args.subagent != pending["subagent"]:
            raise repo.Refused(f"This round is waiting for subagent {pending['subagent']}.",
                               f"forge handback {args.item} --round {args.round} "
                               f'--subagent {pending["subagent"]} --text "<its last message>"')
        said = (args.text if args.text is not None else sys.stdin.read()).strip()
        if not said and "role" in pending:
            raise repo.Refused("No message reached Forge. Give the subagent's last message with "
                               "--text or pipe it on stdin.",
                               f"forge handback {args.item} --round {args.round} "
                               f'--subagent {args.subagent} --text "<its last message>"')
        if "role" in pending and not (said.startswith("Report:") and said[7:].strip()):
            raise repo.Refused("The build round stays open. Wait for the subagent to finish. "
                               "Submit its final message starting with Report:.",
                               f"forge handback {args.item} --round {args.round} "
                               f'--subagent {args.subagent} --text "<its final report>"')
        try:
            if "intake" in pending["result"]:
                from forge.workflows import intake
                kept = intake.result(path, pending, said, args.subagent)
                return 0
            if "role" in pending:
                notes = round_notes.drain(lock, finish=True)
                if notes:
                    replies = [*pending.get("replies", []), said]
                    codex._record(path, pending={**pending, "replies": replies,
                                                  "subagent": args.subagent})
                    print(f"Send this to subagent {args.subagent}, then hand back again:\n"
                          f"{round_notes.text(notes).strip()}")
                    kept = True
                    return 0
                kept = _work_result(path, args.item, pending, said, owner, args.subagent)
                if kept and held.get("note_round"):
                    codex._record(lock, note_phase="running")
                return 0
            checkout = Path(pending["checkout"])
            outcome = "failed"
            pending["result"]["run_ended_at"] = repo.now()
            try:
                result = story.read_result(checkout, args.item, pending["result"], said)
                outcome = "completed" if result == 0 else "failed"
                return result
            finally:
                offer_model = (pending.get("offer") or {}).get("model")
                usage_meta = native_usage.record_handback_usage(
                    checkout, path, args.item, "read", pending,
                    subagent=args.subagent, outcome=outcome, model_hint=offer_model,
                    started_at=pending["result"].get("run_started_at"),
                    ended_at=pending["result"]["run_ended_at"],
                )
                codex._record(path, native={"session": owner["id"], "subagent": args.subagent,
                                            "native_run": held.get("native_run"), **usage_meta})
                if run_id := pending.get("run_id"):
                    repo.record_event(checkout, args.item, "run end", kind="read", round=args.round,
                                      run_id=run_id, at=pending["result"]["run_ended_at"], outcome=outcome, **UNKNOWN_USAGE)
        finally:
            if not kept:
                codex._record(path, pending=None)
                machine.leave(pending["entry"])
                if round_notes.owned(lock, pending["entry"]["process"]):
                    lock.unlink(missing_ok=True)


def _proof_paragraph(text: str) -> str:
    """The report's Proof list: its label through the last proof line, blank lines included."""
    from forge import proof

    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("Proof list:")), None)
    if start is None:
        return ""
    end = start
    for i in range(start + 1, len(lines)):
        if proof.LINE.match(lines[i]) or re.match(r"\s*(?:-\s*)?check:", lines[i], re.I) or (lines[i].startswith((" ", "\t")) and i == end + 1):
            end = i
        elif lines[i].strip() and not lines[i].startswith((" ", "\t")):
            break
    return "\n".join(lines[start:end + 1]) if end > start else ""


def _work_result(path: Path, item: str, pending: dict[str, Any], said: str, owner: dict[str, Any],
                 subagent: str) -> bool:
    """What a build round does once its worker ends; True keeps the place for the commit nudge."""
    from forge.workflows import run_records, task_records as task

    top, head = Path(pending["checkout"]), pending["head"]
    incoming = pending.get("incoming", "")
    replies = [*pending.get("replies", []), said]
    if repo.merge_open(top):
        if pending.get("nudged") or pending.get("merge_recovery"):
            usage_meta = native_usage.record_handback_usage(
                top, path, item, "build", pending,
                subagent=subagent, outcome="failed",
                model_hint=(pending.get("model") or {}).get("model"),
                started_at=pending.get("at"),
            )
            codex._record(path, native_round=None, native={
                "session": owner["id"], "subagent": subagent, "head": head,
                "rounds": pending["result"]["round"], "outcome": "failed",
                **usage_meta,
            })
            repo.record_event(top, item, "run end", kind="work", round=pending["result"]["round"],
                              run_id=pending["run_id"], outcome="failed", **UNKNOWN_USAGE)
            repo.require_finished_merge(top, item)
        codex._record(path, pending={**pending, "nudged": True, "replies": replies, "subagent": subagent})
        print(f"Send this to subagent {subagent}, then hand back again:\n{run_records.commit_nudge(top, head, incoming)}")
        return True
    state = repo.read_state(item, top) or {}
    task._restore_settings(item, top, state)
    # A session subagent has no worker guard in the commit hook, so a committed change comes back too.
    if not task.settings_allowed(item, top, state):
        # Reconstruct the round's inherited settings plus incoming default-branch changes.
        # HEAD may also contain worker edits made before or after that merge.
        base = repo.git("merge-base", f"origin/{repo.default_branch(top)}", "HEAD", cwd=top)
        common = repo.git("merge-base", head, base, cwd=top)
        with tempfile.TemporaryDirectory(prefix="forge-settings-") as folder:
            files = [Path(folder) / name for name in ("inherited", "base", "incoming")]
            for file, ref in zip(files, (head, common, base)):
                # repo.run normalizes command output; settings must retain their exact bytes.
                file.write_bytes(subprocess.check_output(
                    ["git", "show", f"{ref}:forge.toml"], cwd=top, stdin=subprocess.DEVNULL))
            expected = subprocess.run(["git", "merge-file", "-p", *(str(file) for file in files)],
                                      cwd=top, stdin=subprocess.DEVNULL, capture_output=True)
            if expected.returncode < 0 or expected.returncode == 255:
                expected.check_returncode()
            merged = files[-1].read_bytes() if expected.returncode else expected.stdout
        current = subprocess.check_output(
            ["git", "show", "HEAD:forge.toml"], cwd=top, stdin=subprocess.DEVNULL)
        if current != merged:
            (top / "forge.toml").write_bytes(merged)
            repo.git("add", "--", "forge.toml", cwd=top)
            repo.git("commit", "-q", "-m", "Restore forge.toml; settings change in their own fix",
                     "--", "forge.toml", cwd=top)
            print("Restored forge.toml changes committed on this branch; settings change in their own fix.",
                  flush=True)
    left = repo.git("status", "--porcelain", "-uall", cwd=top).splitlines()
    if left and not pending.get("nudged"):
        codex._record(path, pending={**pending, "nudged": True, "replies": replies, "subagent": subagent})
        print(f"Send this to subagent {subagent}, then hand back again:\n"
              f"{run_records.commit_nudge(top, head, incoming)}")
        return True
    # Native builders report their proof in text, but close reads only commit messages.
    from forge import proof as proof_list
    from forge.workflows import review_records as review
    replies.insert(0, pending.get("said", ""))  # An older pending nudge stores one prior reply.
    report = next((proof for reply in replies if (proof := _proof_paragraph(reply))), "")
    if report:
        found, base = proof_list._proof(top, item, "HEAD")
        if not found:
            check = review.commit_paragraph(top, base, "Functional check:")
            # -o with no paths commits nothing from the index, so staged edits stay uncommitted.
            repo.git("commit", "-q", "-o", "--allow-empty", "-m", "Record the proof list",
                     "-m", "\n\n".join(filter(None, [report, check])), cwd=top)
    outcome = "completed"
    usage_meta = native_usage.record_handback_usage(
        top, path, item, "build", pending,
        subagent=subagent, outcome=outcome,
        model_hint=(pending.get("model") or {}).get("model"),
        started_at=pending.get("at"),
    )
    asked = run_records.questions(*replies)
    identity = repo.record_event(top, item, "worker question", question=asked) if asked else None
    codex._record(path, question=asked or None, question_id=identity,
                  builder_report=builder_report(top, replies) if not asked else None,
                  native_round=None,  # finished: next offers close
                  native={"session": owner["id"], "subagent": subagent,
                          "native_run": pending["entry"]["process"].get("native_run"),
                          "head": repo.git("rev-parse", "HEAD", cwd=top),
                          "model": pending["model"],
                          "rounds": pending["result"]["round"], "outcome": outcome,
                          **usage_meta})
    repo.record_event(top, item, "run end", kind="work", round=pending["result"]["round"],
                      run_id=pending["run_id"], outcome=outcome, **UNKNOWN_USAGE)
    receipt = f"Accepted the report for {item}, round {pending['result']['round']}."
    if asked:
        print(f"{ask_tool.format_worker_question(asked, target=item)}\n{receipt} Next: forge work {item} --note \"<answer>\"")
        from forge.workflows import owner_choices
        owner_choices.share_wait(top, item, state)
    else:
        step = f"forge close {item}"
        print(f"{receipt} Next: " + (f"commit the remaining changes, then run {step}" if left else step))
    repo.record_timing(top, item, "worker round", pending["at"],
                       time.monotonic() - (time.time() - pending["started"]), outcome, pending["model"])
    if left:
        print("Warning: the worker ended its round with changes left uncommitted, so the review "
              f"won't see them: {', '.join(line.split(maxsplit=1)[1] for line in left)}.")
    return False
