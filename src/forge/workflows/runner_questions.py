"""Keep delivery separate from the runner's decision to pause work."""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from forge import runner_log
from forge.workflows import repo_runtime as repo
from forge.workflows import plan_records, read_notes, stop_records
from forge.workflows import codex_records as codex
from forge.workflows import plan_records as task

DAY = 86400
PENDING = "Desktop notice pending."
_MARKER = stop_records._MARKER


def _still_waiting(top: Path, item: str, landed: str) -> bool:
    from forge.workflows import approval, story, task_records

    tree = stop_records._worktree(top, item)
    if story.KEY.fullmatch(item) and repo.current_branch(tree) == f"story/{item}":
        return approval.waiting_digest(item, tree) is not None
    if task_records._merged(landed, item, top):
        return False
    if "/" in item and (task_records._dropped(item.split("/", 1)[0], top, None) or task_records.part_removed(top, item)):
        return False
    state = repo.read_state(item, tree)
    if state:
        return state.get("status") != "dropped"
    if "/" in item:
        key, part = item.split("/", 1)
        plan = story._plan(top, key)
        return bool(plan and part in task_records.rows(task_records.sections(plan)))
    return False


def _stop_log(path: Path, data: dict[str, Any]) -> dict[str, str]:
    with contextlib.suppress(OSError):
        return runner_log.messages(path.parent, data)
    return {}


def _notice_step(top: Path, item: str, lines: list[str]) -> str:
    for line in reversed(lines):
        if line.startswith("Next: "):
            return line
    if codex.record(top, item).get("question"):
        return f'Next: forge work {item} --note "<answer>"'
    return "Next: forge next"


def _notice_body(top: Path, item: str, code: int, lines: list[str]) -> str:
    from forge.workflows import ask_tool, review_records as review, story

    if code and (message := stop_records.stop_reason(top, item)):
        return message
    if story.KEY.fullmatch(item):
        marker = f"The plan for {item} needs you."
        for index in range(len(lines) - 1, -1, -1):
            if lines[index] == marker:
                return "\n".join(lines[index + 1:]).strip() or marker
    question = codex.record(top, item).get("question")
    if isinstance(question, str) and question.strip():
        return ask_tool.format_worker_question(question.strip(), target=item)
    tree = stop_records._worktree(top, item)
    state = repo.read_state(item, tree) or {}
    stop = state.get("stop") or {}
    if stop and not stop.get("choice"):
        if isinstance(stop.get("question"), str) and stop["question"].strip():
            return (stop["question"].strip() if stop.get("predicted_files")
                    else ask_tool.format_stuck_question(stop["question"].strip(), item=item,
                                                        tool=stop.get("tool") or state.get("tool") or "",
                                                        can_split=not stop_records.split_fix(state)))
        if reason := review.stop_question(tree, item, state).strip():
            return reason
    tail = lines
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip().startswith(("Stopped:", "Stopped after ")):
            tail = lines[i + 1:]
            break
    next_line = ""
    refusal = ""
    for raw in tail:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Next: "):
            next_line = line
            continue
        if not refusal:
            refusal = line
    if not refusal:
        refusal = next((raw.strip() for raw in lines if raw.strip()), f"{item} needs you.")
    if next_line and next_line not in refusal:
        return f"{refusal}\n{next_line}"
    return refusal


def _stop_message(top: Path, item: str, signature: str | None, log: dict[str, str]) -> str:
    if signature is None:
        return f"You stopped this item.\nNext: forge land {item}"
    if item in log:
        return log[item]
    return f"{_notice_body(top, item, 1, [])}\n{_notice_step(top, item, [])}"


def open_list(top: Path, data: dict[str, Any] | None = None) -> list[tuple[str, str, str]]:
    """Read the runner's open owner stops and their next steps."""
    from forge.workflows import story

    path = repo._common_path(top) / "forge" / "runner.json"
    if data is None:
        data = stop_records._read(path)
    stopped, told = data["stopped"], data["told"]
    if not (stopped or told):
        return []
    landed = story.landed_ref(top)
    log = _stop_log(path, data)
    rows = []
    for item in dict.fromkeys([*told, *stopped]):
        if (repo.ITEM.fullmatch(item)
                and (item in stopped or stop_records.parked(top, item, signature=told[item]))
                and _still_waiting(top, item, landed)):
            message = _stop_message(top, item, None if item in stopped else told[item], log)
            lines = message.splitlines()
            reason = "\n".join(line for line in lines if not line.startswith("Next: ")).strip()
            step = next((line for line in reversed(lines) if line.startswith("Next: ")), "Next: forge next")
            rows.append((item, reason or f"{item} needs you.", step))
    return rows


def notify_stop(top: Path, item: str, tree: Path, body: str, chat: str, *, first: bool = True) -> bool | None:
    from forge.workflows import story

    title = item
    if story.KEY.fullmatch(item) and repo.current_branch(tree) == f"story/{item}":
        title = (repo.read_state(item, tree) or {}).get("title") or item
    with contextlib.suppress(Exception):
        others = sum(other != item for other, _, _ in open_list(top))
        if others:
            body += f"\n+ {others} more {'needs' if others == 1 else 'need'} you"
    title = f"{top.name}: {title}"
    if os.name == "nt":
        if not first:
            return None
        # The balloon can truncate its body, so lead with the step recorded for the chat.
        step = next(line for line in reversed(chat.splitlines()) if line.startswith("Next: "))
        body = "\n".join([step, *(line for line in body.splitlines() if line != step)])
        helper = Path(__file__).resolve().parents[1] / "windows_notice.py"
        with contextlib.suppress(OSError):
            subprocess.Popen([sys.executable, str(helper), title, body],
                             creationflags=subprocess.CREATE_NO_WINDOW,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        return None
    return stop_records._notify(title, body)


def source(top: Path, item: str, tree: Path, message: str, signature: str) -> tuple[str, str] | None:
    from forge.workflows import approval, plan_records as planrun
    from forge.workflows import review_records as review

    if plan_records.KEY.fullmatch(item):
        text = message.partition("\nNext: ")[0].strip()
        digest = approval.waiting_digest(item, tree)
        if not digest:
            return None
        if text == planrun.APPROVAL:
            committed = plan_records.show(tree, "HEAD", f"plans/{item}.md")
            return (digest, text) if committed and plan_records.approval_hash(committed) == digest else None
        plan = plan_records._text(tree / "plans" / f"{item}.md")
        if planrun.QUESTION in plan.splitlines():
            section = plan.partition(planrun.QUESTION + "\n")[2].split("\n##", 1)[0].strip()
            if section and section in (text, text.removeprefix("Question:").strip()):
                return signature, section
            return None
        notes = plan_records._text(tree / "plans" / f"{item}.read.md")
        if read_notes.stopped(*read_notes._record(notes), repo.config(tree)["cold_read_rounds"]):
            return signature, read_notes.read_question(plan, notes)
        if text == planrun.DESIGN_QUESTION:
            return signature, text
        return None
    worker = codex.record(top, item)
    if worker.get("question"):
        return worker.get("question_id") or signature, worker["question"]
    state = repo.read_state(item, tree) or {}
    stop = state.get("stop")
    if stop and not stop.get("choice"):
        return stop.get("wait_id") or signature, stop.get("question") or review.stop_question(tree, item, state)
    return None


def attach(record: dict, previous: dict, identity: str, text: str, now: float) -> None:
    old = previous.get("question", {})
    if old.get("id") == identity:
        record["recipient_login"] = previous["recipient_login"]
        record["question"] = old
    else:
        record["question"] = {"id": identity, "text": text, "first_accepted_at": None,
                              "next_attempt_at": now, "failed_attempts": 0, "retry_until": now + DAY}


def deliver(top: Path, item: str, record: dict, now: float, *, wake: bool) -> dict | None:
    """Return the updated stop, or clear it if the owner already answered."""
    from forge.workflows import board_facts, board_reads as board, close_remote as close

    question = record["question"].copy()
    attempt = question["next_attempt_at"]
    if question["first_accepted_at"] is None and now >= question["retry_until"]:
        attempt = None
    # Missing notifiers and exhausted retries wait for a normal wake, including old zero dates.
    send = now >= attempt if attempt else wake
    if os.name == "nt" and question["failed_attempts"]:
        send = False
    if not plan_records.KEY.fullmatch(item):
        if send:
            pr = close.branch_pr(top, record)
        else:
            cached = board_facts.cached_prs(top) or {}
            pr = next((row for row in cached.get("open", []) if row.get("headRefName") == record["branch"]
                       and row.get("isCrossRepository") is False), None)
        waits = board.wait_records(top, item, (pr or {}).get("body") or "")
        if any(w.get("id") == question["id"] and not w["open"] for w in waits):
            return None
    if not send and attempt and now < attempt:
        return record
    recipient = record.get("recipient_login")
    if not send or (recipient and (task.github_login(top, warn=False) or "").casefold()
                    != recipient.lstrip("@").casefold()):
        question["next_attempt_at"] = None
        return {**record, "question": question, "retry_at": None}
    tree = stop_records._worktree(top, item)
    data = stop_records._read(stop_records._path(top))
    sig = data["told"].get(item)
    if (not sig or item in data["stopped"] or sig != stop_records._sig(top, item, tree)
            or source(top, item, tree, question["text"], sig) != (question["id"], question["text"])):
        return None
    message = _stop_message(top, item, sig, _stop_log(stop_records._path(top), data))
    accepted = notify_stop(top, item, tree, question["text"], message,
                           first=question["failed_attempts"] == 0)
    due = None
    if accepted or question["first_accepted_at"] is not None:
        if accepted and question["first_accepted_at"] is None:
            question["first_accepted_at"] = now
        question["next_attempt_at"] = now + DAY
    else:
        failures = question["failed_attempts"]
        if accepted is False and now < question["retry_until"]:
            question["failed_attempts"] += 1
            due = min(now + min(60 * 2 ** min(failures, 5), 1800), question["retry_until"])
        elif os.name == "nt":
            question["failed_attempts"] = 1
        question["next_attempt_at"] = due
    return {**record, "question": question, "retry_at": due}


display = stop_records.display_question


def visible(top: Path, branches: dict[str, str], prs: list[dict]) -> dict[str, dict]:
    data = stop_records._read(repo._common_path(top) / "forge" / "runner.json")
    local = data.get("runner_stops", {})
    questions = {}
    if any(record.get("question") for record in local.values()):
        for item, _, _ in open_list(top, data):
            if item not in data["stopped"] and local.get(item, {}).get("question"):
                questions[item] = display(local[item])
    for pr in prs:
        item = branches.get(pr.get("headRefName"))
        # An answer can reach the local branch before the runner removes its published copy.
        if item and item not in local and item not in questions and (question := published(pr)):
            questions[item] = question
    return questions


def published(pr: dict) -> dict | None:
    if pr.get("isCrossRepository") is not False or not pr.get("headRefOid"):
        return None
    marker = _MARKER.search(pr.get("body") or "")
    if not marker:
        return None
    try:
        record = json.loads(marker[1])
    except ValueError:
        return None
    q = record.get("question")
    if (record.get("head") != pr["headRefOid"] or not isinstance(q, dict)
            or not isinstance(record.get("recipient_login"), (str, type(None)))
            or not isinstance(q.get("text"), str) or not isinstance(q.get("accepted"), bool)):
        return None
    return {**q, "recipient_login": record.get("recipient_login")}
