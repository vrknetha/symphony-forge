"""Read the last completed action from Antigravity's full conversation transcript."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge import agychat


@dataclass(frozen=True)
class Action:
    session: str
    event: str
    prompt: str = ""
    plan: str = ""
    choice: str = ""
    ordinary: tuple[int, ...] = ()


def read(payload: dict[str, Any], choices: list[str]) -> Action | None:
    session = payload.get("conversationId")
    invocation = payload.get("invocationNum")
    count = payload.get("initialNumSteps")
    if (not agychat.here() or session != os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
            or payload.get("rootConversationId") != session
            or not isinstance(session, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", session)
            or type(invocation) is not int or invocation < 0 or type(count) is not int
            or "agent_id" in payload or "agentId" in payload or "tool_name" in payload):
        return None
    configured = os.environ.get("ANTIGRAVITY_APP_DATA_DIR")
    data = Path(configured) if configured else Path.home() / ".gemini" / "antigravity-cli"
    transcript = Path("brain") / session / ".system_generated" / "logs" / "transcript_full.jsonl"
    path = data / transcript
    supplied = payload.get("transcriptPath")
    if not isinstance(supplied, str) or Path(supplied) != path:
        return None
    turn = []
    previous = -1
    try:
        if path.resolve() != data.resolve() / transcript:
            return None
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                if not isinstance(row, dict):
                    return None
                index = row.get("step_index")
                if type(index) is not int or index <= previous:
                    return None
                previous = index
                if row.get("type") == "USER_INPUT":
                    turn.clear()
                turn.append(row)
    except (OSError, RuntimeError, ValueError):
        return None
    if (not turn or previous + 1 != count or turn[0].get("type") != "USER_INPUT"
            or turn[0].get("source") != "USER_EXPLICIT" or turn[0].get("status") != "DONE"):
        return None
    prompt = payload.get("lastUserInput")
    content = turn[0].get("content")
    if not isinstance(prompt, str) or not isinstance(content, str):
        return None
    request = f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>"
    prefix, found, suffix = content.partition(request)
    if (content.count("<USER_REQUEST>") != 1 or content.count("</USER_REQUEST>") != 1
            or not found or (prefix and not prefix.endswith("\n"))
            or not (suffix == "" or suffix.startswith("\n<ADDITIONAL_METADATA>"))):
        return None
    if invocation:
        return _question(turn, session, choices)
    steps = [row for row in turn if row.get("type") != "SYSTEM_MESSAGE"]
    return Action(session, str(turn[0]["step_index"]), prompt=prompt) if len(steps) == 1 else None


def _exchange(
    planner: dict[str, Any], result: dict[str, Any], gap: int = 1,
) -> tuple[str, list[dict[str, Any]], list[str]] | None:
    # PostToolUse runs before the answer reaches disk. The next PreInvocation sees both
    # steps, but 1.5.30 omits tool IDs, so only a single call at this index is identifiable.
    calls = planner.get("tool_calls")
    content = result.get("content")
    if (planner.get("type") != "PLANNER_RESPONSE" or result.get("type") != "GENERIC"
            or planner["step_index"] + gap != result["step_index"]
            or any(row.get("source") != "MODEL" or row.get("status") != "DONE"
                   or row.get("cancelled") or row.get("error")
                   for row in (planner, result))
            or not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict)
            or calls[0].get("name") != "ask_question" or not isinstance(content, str)):
        return None
    call = calls[0]
    args = call.get("args")
    questions = args.get("questions") if isinstance(args, dict) else None
    if (not isinstance(questions, list) or not questions
            or not all(isinstance(q, dict) for q in questions)):
        return None
    call_id = call.get("id")
    if (call_id != result.get("tool_call_id")
            or call_id is not None and (not isinstance(call_id, str) or not call_id.strip())):
        return None
    event = f"call:{call_id}" if call_id else str(planner["step_index"])
    lines = content.splitlines()
    if len(lines) >= 2 and lines[0].startswith("Created At: ") and lines[1].startswith("Completed At: "):
        lines = lines[2:]
        if lines and lines[0].startswith("Duration: "):
            lines = lines[1:]
    if len(lines) != len(questions):
        return None
    answers = []
    for number, line in enumerate(lines, 1):
        label = f"A{number}:"
        if not line.startswith(label):
            return None
        answers.append(line[len(label):].strip())
    return event, questions, answers


def _question(turn: list[dict[str, Any]], session: str, choices: list[str]) -> Action | None:
    steps = [(pos, row) for pos, row in enumerate(turn) if row.get("type") != "SYSTEM_MESSAGE"]
    if len(steps) < 3:
        return None
    (planner_pos, planner), (result_pos, result) = steps[-2:]
    exchange = _exchange(planner, result, result_pos - planner_pos)
    if not exchange:
        return None
    event, questions, answers = exchange
    answered = tuple(i for i, answer in enumerate(answers) if answer and answer != "User Skipped")
    if not answered:
        return None
    question = questions[0]
    if not any(q.get("question") == "Approve this plan?" for q in questions):
        return Action(session, event, ordinary=answered)
    multi = question.get("is_multi_select")
    if (len(questions) != 1 or question.get("options") != choices
            or (multi is not None and multi is not False)):
        return None
    shown_index = len(steps) - 2
    shown = planner.get("content")
    if not shown and len(steps) > 3:
        prior_pos, prior = steps[-3]
        if (prior.get("type") == "PLANNER_RESPONSE" and prior.get("source") == "MODEL"
                and prior.get("status") == "DONE" and not prior.get("tool_calls")
                and prior["step_index"] + (planner_pos - prior_pos) == planner["step_index"]):
            shown_index -= 1
            shown = prior.get("content")
    if not isinstance(shown, str) or not shown.startswith("# "):
        return None
    headings = shown.splitlines()
    if (len(re.findall(r"^# ", shown, re.M)) != 1
            or headings.count("## What changes for you") != 1 or headings.count("## Done when") != 1):
        return None
    # An answered question ends its presentation even when the same user turn continues.
    for i in range(shown_index - 1, 0, -1):
        row_pos, row = steps[i]
        prev_pos, prev = steps[i - 1]
        if _exchange(prev, row, row_pos - prev_pos):
            break
        if row.get("type") == "PLANNER_RESPONSE" and any(
                line in ("## What changes for you", "## Done when")
                for line in str(row.get("content", "")).splitlines()):
            return None
    return Action(session, event, plan=shown, choice=answers[0])
