"""Keep delivery separate from the runner's decision to pause work."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from forge import repo
from forge.workflows import plan_records, read_notes
from forge.workflows import codex_records as codex
from forge.workflows import plan_records as task

DAY = 86400
PENDING = "Desktop notice pending."
_MARKER = re.compile(r"(?m)^<!-- forge:runner-stop (\{[^\n]*\}) -->\n")


def source(top: Path, item: str, tree: Path, message: str, signature: str) -> tuple[str, str] | None:
    from forge.workflows import approval, planrun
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


def deliver(top: Path, item: str, record: dict, now: float, *, wake: bool,
            stop_log_fn=None, stop_message_fn=None, notify_stop_fn=None) -> dict | None:
    """Return the updated stop, or clear it if the owner already answered."""
    from forge.workflows import board_facts, board_reads as board, close_remote as close, stop_records as stops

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
    tree = stops._worktree(top, item)
    data = stops._read(stops._path(top))
    sig = data["told"].get(item)
    if (not sig or item in data["stopped"] or sig != stops._sig(top, item, tree)
            or source(top, item, tree, question["text"], sig) != (question["id"], question["text"])):
        return None
    message = stop_message_fn(top, item, sig, stop_log_fn(stops._path(top), data))
    accepted = notify_stop_fn(top, item, tree, question["text"], message,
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


def display(record: dict) -> dict[str, Any]:
    q = record["question"]
    return {"text": q["text"], "accepted": q["first_accepted_at"] is not None,
            "recipient_login": record.get("recipient_login")}


def visible(top: Path, branches: dict[str, str], prs: list[dict], *, open_list_fn=None) -> dict[str, dict]:
    from forge.workflows import stop_records as stops

    data = stops._read(repo._common_path(top) / "forge" / "runner.json")
    local = data.get("runner_stops", {})
    questions = {}
    if open_list_fn is not None and any(record.get("question") for record in local.values()):
        for item, _, _ in open_list_fn(top, data):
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
