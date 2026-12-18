"""Host question-tool prompts, option parsing, and resolve-exchange contract."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forge import agychat, repo

ANTIGRAVITY_TOOL = "ask_question"
CLAUDE_TOOL = "AskUserQuestion"
CODEX_TOOL = "request_user_input"
HOST_TOOLS: dict[str, str] = {
    "antigravity": ANTIGRAVITY_TOOL,
    "claude": CLAUDE_TOOL,
    "codex": CODEX_TOOL,
}
STORE_DIR = "resolve-exchanges"
_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
_MAX_ENTRIES = 200
_SUCCESS = {"success", "succeeded", "completed"}

REVIEW_OPTIONS: dict[str, str] = {
    "One more round": "more",
    "Split": "split",
    "Accept": "accept",
}
STUCK_OPTIONS: dict[str, str] = {
    "Switch to Claude": "switch",
    "Switch to Codex": "switch",
    "Switch to Antigravity": "switch",
    "Keep Claude for one more round": "same",
    "Keep Codex for one more round": "same",
    "Keep Antigravity for one more round": "same",
    "Narrow": "narrow",
    "Split": "split",
}
SWITCH_WORKER: dict[str, str] = {"claude": "codex", "codex": "claude", "antigravity": "claude"}
_CODEX_TYPED = re.compile(
    r"^\s*resolve\s+(?P<target>[A-Za-z0-9._/-]+)\s+"
    r"(?:(?P<switch>switch)(?:\s+(?P<tool>claude|codex|antigravity))?|(?P<choice>more|split|accept|same|narrow))\s*$",
    re.I,
)
_BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.+?)\s*$")
_INLINE_OPTIONS = re.compile(r"^\s*(?:options|choices)\s*:\s*(.+?)\s*$", re.I)


def active_host() -> str | None:
    """Return the active coordinator host ('antigravity', 'claude', 'codex') or None."""
    return agychat.coordinator_app()


def resolve_id(target: str) -> str:
    """Deterministic Codex Plan Mode request_user_input id for a stop target."""
    slug = re.sub(r"[^a-z0-9]+", "_", (target or "").lower()).strip("_")
    return f"resolve_{slug or 'stop'}"


def _quoted(options: list[str]) -> str:
    return ", ".join(f'"{option}"' for option in options)


def _stop_instruction(prompt: str, options: list[str], *, target: str, codex_choices: str,
                      switch_note: bool = False) -> str:
    host = active_host()
    shown_target = target or "<target>"
    quoted = _quoted(options)
    qid = resolve_id(target)
    typed = f"resolve {shown_target} <{codex_choices}>"
    extra = f" (or `resolve {shown_target} switch <claude|codex|antigravity>` for another builder)" if switch_note else ""
    if host == "antigravity":
        return f'Ask the owner with {ANTIGRAVITY_TOOL} (single-choice), prompt "{prompt}", options: {quoted}.'
    if host == "claude":
        return f'Ask the owner with {CLAUDE_TOOL} (single-choice), prompt "{prompt}", options: {quoted}.'
    if host == "codex":
        return (f"In Codex Default chat, ask the owner to reply with `{typed}`{extra}; "
                f'in Codex Plan Mode, use {CODEX_TOOL} (id "{qid}", prompt "{prompt}", options: {quoted}).')
    return (f'Ask the owner with {ANTIGRAVITY_TOOL} (Antigravity) or {CLAUDE_TOOL} (Claude Code), '
            f'prompt "{prompt}", options: {quoted}; or in Codex ask them to reply with `{typed}`{extra} '
            f'in Default chat or use {CODEX_TOOL} (id "{qid}") in Plan Mode.')


def format_stop_question(name: str, delivers: str, flagged: list[str], who: str, accept: str,
                         parts: str = "Done when", *, can_split: bool = True, target: str = "") -> str:
    """Format a review, cold-read, or sign-off round-limit stop question with the active host route."""
    options = ["One more round", "Split", "Accept"] if can_split else ["One more round", "Accept"]
    codex_choices = "more|split|accept" if can_split else "more|accept"
    prompt = f"How should Forge handle {name}?" if name else "How should Forge handle this stop?"
    instruction = _stop_instruction(prompt, options, target=target, codex_choices=codex_choices)
    return "\n".join([
        who,
        f"{name}: {delivers}" if delivers else name,
        *(["It still has these problems:", *flagged] if flagged else []),
        "One more round, split or accept?" if can_split else "One more round or accept?",
        f"- One more round: repair these cases in its {parts} and run one more round.",
        *(["- Split: move these cases into a new story or fix of their own; this one goes on "
           "without them."] if can_split else []),
        f"- Accept: {accept}",
        instruction,
    ])


def format_stuck_question(question: str, *, item: str = "", tool: str = "", can_split: bool = True) -> str:
    """Append the active host's question-tool instruction to a saved host-independent stuck question."""
    base = (question or "").rstrip()
    if not base:
        return base
    current = (tool or "claude").lower()
    other = SWITCH_WORKER.get(current, "claude")
    options = [f"Switch to {other.title()}", f"Keep {current.title()} for one more round", "Narrow",
               *(["Split"] if can_split else [])]
    codex_choices = "switch|same|narrow|split" if can_split else "switch|same|narrow"
    first_line = base.splitlines()[0]
    title = first_line.split(" is stuck.", 1)[0].strip() if " is stuck." in first_line else ""
    prompt = f"How should Forge handle {title}?" if title else "How should Forge handle this stuck item?"
    instruction = _stop_instruction(prompt, options, target=item, codex_choices=codex_choices, switch_note=True)
    return f"{base}\n{instruction}"


def question_options(text: str) -> list[str]:
    """Extract 2+ explicit option labels from a worker Question: block, or [] for plain questions."""
    if not text:
        return []
    found: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if match := _BULLET.match(line):
            option = match.group(1).strip()
            if option:
                found.append(option)
        elif match := _INLINE_OPTIONS.match(line):
            body = match.group(1).strip().rstrip(".?")
            if any(sep in body for sep in ("|", ";", ",")):
                raw_parts = [part.strip() for part in re.split(r"\s*[|;,]\s*", body) if part.strip()]
                parts: list[str] = []
                for idx, part in enumerate(raw_parts):
                    if idx == len(raw_parts) - 1:
                        if re.match(r"^or\s+", part, flags=re.I):
                            parts.append(re.sub(r"^or\s+", "", part, flags=re.I).strip())
                        else:
                            parts.extend(piece.strip() for piece in re.split(r"\s+or\s+", part, flags=re.I)
                                         if piece.strip())
                    else:
                        parts.append(part)
            else:
                parts = [piece.strip() for piece in re.split(r"\s+or\s+", body, flags=re.I) if piece.strip()]
            for cleaned in parts:
                if cleaned:
                    found.append(cleaned)
    deduped = list(dict.fromkeys(found))
    return deduped if len(deduped) >= 2 else []


def worker_question_instruction(text: str, *, target: str = "") -> str:
    """Return the active host's single-choice instruction for a worker question with options, or ''."""
    options = question_options(text)
    if not options:
        return ""
    host = active_host()
    quoted = _quoted(options)
    shown_target = target or "<target>"
    qid = resolve_id(target)
    typed = f"resolve {shown_target} <choice>"
    if host == "antigravity":
        return f"Ask the owner with {ANTIGRAVITY_TOOL} (single-choice) using options: {quoted}."
    if host == "claude":
        return f"Ask the owner with {CLAUDE_TOOL} (single-choice) using options: {quoted}."
    if host == "codex":
        return (f"In Codex Default chat, ask the owner to reply with `{typed}` choosing one of: {quoted}; "
                f'in Codex Plan Mode, use {CODEX_TOOL} (id "{qid}") with those options.')
    return (f"Ask the owner with {ANTIGRAVITY_TOOL} (Antigravity) or {CLAUDE_TOOL} (Claude Code), "
            f'or in Codex ask them to reply with `{typed}` in Default chat or use {CODEX_TOOL} (id "{qid}") '
            f"in Plan Mode, using options: {quoted}.")


def format_worker_question(text: str, *, target: str = "") -> str:
    """Append the active host's single-choice instruction when a worker question lists 2+ options."""
    if not text:
        return text
    instruction = worker_question_instruction(text, target=target)
    return f"{text}\n{instruction}" if instruction else text


def parse_codex_typed_resolve(text: str) -> dict[str, str] | None:
    """Parse a Codex Default-mode typed resolve confirmation line, or return None."""
    if not isinstance(text, str):
        return None
    match = _CODEX_TYPED.match(text.strip())
    if not match:
        return None
    choice = (match.group("switch") or match.group("choice") or "").lower()
    tool = (match.group("tool") or "").lower()
    return {"target": match.group("target"), "choice": choice, "tool": tool}


def is_resolve_exchange(tool_name: str, payload: dict[str, Any] | None = None) -> bool:
    """Return True when a host question-tool call carries resolve-eligible options or id."""
    if tool_name not in HOST_TOOLS.values():
        return False
    if not isinstance(payload, dict):
        return True
    known = set(REVIEW_OPTIONS) | set(STUCK_OPTIONS)
    raw = str(payload)
    return "resolve_" in raw or any(label in raw for label in known)


# --- Bounded resolve-exchange store and CAPTURE recorders ------------------------------


def _clean_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def marker(runtime: str, session: str, event: str) -> str:
    """Return the deterministic SHA-256 replay marker for a runtime/session/event tuple."""
    return hashlib.sha256(f"{runtime}\0{session}\0{event}".encode("utf-8")).hexdigest()


def _store_dir(top: Path) -> Path:
    return repo.forge_dir(top) / STORE_DIR


def _parse_at(value: object, fallback: float) -> float:
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            pass
    return fallback


def _prune_store(store: Path) -> None:
    cutoff = datetime.now(timezone.utc).timestamp() - _MAX_AGE_SECONDS
    entries: list[tuple[float, str, Path]] = []
    for path in store.glob("*.json"):
        try:
            mtime = path.stat().st_mtime
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raw = {}
            stamp = _parse_at(raw.get("at") if isinstance(raw, dict) else None, mtime)
            if stamp < cutoff:
                path.unlink(missing_ok=True)
                continue
            entries.append((stamp, path.name, path))
        except OSError:
            continue
    if len(entries) > _MAX_ENTRIES:
        entries.sort(key=lambda entry: (entry[0], entry[1]))
        for _, _, path in entries[: len(entries) - _MAX_ENTRIES]:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                continue


def _write_exchange(top: Path, key: str, record: dict[str, Any]) -> Path | None:
    try:
        store = _store_dir(top)
        store.mkdir(parents=True, exist_ok=True)
    except (repo.Refused, OSError):
        return None
    path = store / f"{key}.json"
    try:
        with path.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    except FileExistsError:
        return None
    except OSError:
        return None
    _prune_store(store)
    return path


def _is_antigravity_payload(payload: dict[str, Any]) -> bool:
    return bool(
        os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
        or "conversationId" in payload
        or "hookEventName" in payload
    )


def _is_non_owner_caller(payload: dict[str, Any] | None = None) -> bool:
    if os.environ.get("FORGE_WORKER") == "1" or os.environ.get("FORGE_RUNNER") == "1":
        return True
    return bool(payload and ("agent_id" in payload or "agentId" in payload))


def _completed_payload(payload: dict[str, Any], response: dict[str, Any]) -> bool:
    if any(part.get("is_error") is True or part.get("cancelled") is True for part in (payload, response)):
        return False
    status = response.get("status")
    return status is None or _clean_text(status).lower() in _SUCCESS


def _option_labels(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    labels: list[str] = []
    for option in raw:
        text = _clean_text(option.get("label") if isinstance(option, dict) else option)
        if text:
            labels.append(text)
    return labels


def _single_answer(question: dict[str, Any], answers: dict[str, Any]) -> str:
    qid = _clean_text(question.get("id"))
    qtext = _clean_text(question.get("question"))
    if qid and qid in answers:
        raw = answers[qid]
    elif qtext and qtext in answers:
        raw = answers[qtext]
    elif len(answers) == 1:
        raw = next(iter(answers.values()))
    else:
        return ""
    if isinstance(raw, dict):
        values = raw.get("answers")
    elif isinstance(raw, list):
        values = raw
    elif isinstance(raw, str):
        values = [raw]
    else:
        return ""
    if not isinstance(values, list) or len(values) != 1:
        return ""
    answer = _clean_text(values[0])
    if not answer or answer == "User Skipped":
        return ""
    return answer


def record_hook_exchange(top: Path, payload: dict[str, Any], *, item: str = "") -> Path | None:
    """Record a resolve-eligible Claude Code or Codex Plan Mode hook exchange."""
    if not isinstance(payload, dict) or _is_antigravity_payload(payload) or _is_non_owner_caller(payload):
        return None
    tool = payload.get("tool_name")
    if tool == CLAUDE_TOOL:
        if "turn_id" in payload:
            return None
        runtime = "claude"
    elif tool == CODEX_TOOL:
        if "turn_id" not in payload or payload.get("async") is True:
            return None
        runtime = "codex"
    else:
        return None
    session = _clean_text(payload.get("session_id"))
    event = _clean_text(payload.get("tool_use_id"))
    if not session or not event:
        return None
    tool_input = payload.get("tool_input")
    response = payload.get("tool_response")
    if not isinstance(tool_input, dict) or not isinstance(response, dict):
        return None
    if not _completed_payload(payload, response) or not is_resolve_exchange(tool, payload):
        return None
    questions = tool_input.get("questions")
    answers = response.get("answers")
    if (not isinstance(questions, list) or len(questions) != 1
            or not isinstance(questions[0], dict) or not isinstance(answers, dict)):
        return None
    question = questions[0]
    multi = question.get("multiSelect")
    is_multi = question.get("is_multi_select")
    if (multi is not None and multi is not False) or (is_multi is not None and is_multi is not False):
        return None
    answer = _single_answer(question, answers)
    if not answer:
        return None
    record = {
        "runtime": runtime,
        "source": "tool",
        "session": session,
        "item": item,
        "at": repo.now(),
        "consumed": False,
        "tool": tool,
        "id": _clean_text(question.get("id")),
        "question": _clean_text(question.get("question")),
        "options": _option_labels(question.get("options")),
        "answer": answer,
    }
    return _write_exchange(top, marker(runtime, session, event), record)


def record_codex_typed_resolve(top: Path, payload: dict[str, Any], *, item: str = "") -> Path | None:
    """Record a Codex Default-mode typed resolve confirmation."""
    if not isinstance(payload, dict) or _is_antigravity_payload(payload) or _is_non_owner_caller(payload):
        return None
    parsed = parse_codex_typed_resolve(payload.get("prompt"))
    if not parsed:
        return None
    session = _clean_text(payload.get("session_id"))
    turn_id = _clean_text(payload.get("turn_id"))
    if not session or not turn_id:
        return None
    record = {
        "runtime": "codex",
        "source": "typed",
        "session": session,
        "item": item,
        "at": repo.now(),
        "consumed": False,
        "target": parsed["target"],
        "choice": parsed["choice"],
        "tool": parsed["tool"],
    }
    return _write_exchange(top, marker("codex", session, turn_id), record)


def record_antigravity_exchange(
    top: Path,
    session: str,
    event: str,
    exchanges: tuple[dict[str, Any], ...],
    *,
    item: str = "",
) -> Path | None:
    """Record resolve-eligible Antigravity ask_question exchanges."""
    if _is_non_owner_caller():
        return None
    clean_session = _clean_text(session)
    clean_event = _clean_text(event)
    if not clean_session or not clean_event or not exchanges:
        return None
    last: Path | None = None
    single = len(exchanges) == 1
    for idx, ex in enumerate(exchanges):
        if not isinstance(ex, dict) or not is_resolve_exchange(ANTIGRAVITY_TOOL, ex):
            continue
        multi = ex.get("is_multi_select")
        if multi is not None and multi is not False:
            continue
        answer = _clean_text(ex.get("answer"))
        if not answer or answer == "User Skipped":
            continue
        record = {
            "runtime": "antigravity",
            "source": "tool",
            "session": clean_session,
            "item": item,
            "at": repo.now(),
            "consumed": False,
            "tool": ANTIGRAVITY_TOOL,
            "id": "",
            "question": _clean_text(ex.get("question")),
            "options": _option_labels(ex.get("options")),
            "answer": answer,
        }
        ev = clean_event if single else f"{clean_event}:{idx}"
        written = _write_exchange(top, marker("antigravity", clean_session, ev), record)
        if written is not None:
            last = written
    return last


def record_slack_message(top: Path, receipt: dict[str, Any]) -> Path | None:
    """Record an owner forge-slack resolve reply."""
    if not isinstance(receipt, dict):
        return None
    channel = _clean_text(receipt.get("channel"))
    event_id = _clean_text(receipt.get("event_id")) or _clean_text(receipt.get("ts"))
    sender = _clean_text(receipt.get("sender"))
    text = _clean_text(receipt.get("text"))
    if not event_id or not sender or not text:
        return None
    record = {
        "runtime": "slack",
        "source": "slack",
        "session": channel,
        "item": "",
        "at": repo.now(),
        "consumed": False,
        "text": text,
        "channel": channel,
        "event_id": event_id,
        "sender": sender,
        "ts": _clean_text(receipt.get("ts")),
        "thread_ts": _clean_text(receipt.get("thread_ts")),
    }
    return _write_exchange(top, marker("slack", channel or "slack", event_id), record)


# --- Pinned ENFORCE contract stubs -----------------------------------------------------


def verify_resolve(top: Path, target: str, choice: str, **kwargs: Any) -> dict[str, Any] | None:
    """Verify a resolve choice against recorded host/Slack receipts (implemented in ENFORCE)."""
    return None


def consume_resolve(top: Path, receipt: dict[str, Any] | Path | None, **kwargs: Any) -> None:
    """Strip a verified resolve exchange to a minimal replay stub after commit."""
    path: Path | None = None
    if isinstance(receipt, Path):
        path = receipt
    elif isinstance(receipt, dict) and isinstance(receipt.get("path"), (str, Path)):
        path = Path(receipt["path"])
    if path is None or not path.is_file():
        return
    try:
        path.write_text(json.dumps({"consumed": True, "at": repo.now()}, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        return
