"""Host question-tool prompts, option parsing, and resolve-exchange contract."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forge import agychat
from forge.workflows import repo_runtime as repo

from forge.workflows.read_notes import (
    ANTIGRAVITY_TOOL as ANTIGRAVITY_TOOL,
    CLAUDE_TOOL as CLAUDE_TOOL,
    CODEX_TOOL as CODEX_TOOL,
    _quoted as _quoted,
    _stop_instruction as _stop_instruction,
    active_host as active_host,
    format_stop_question as format_stop_question,
    resolve_id as resolve_id,
)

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
_SLACK_RESOLVE_PREFIX = re.compile(
    r"^\s*(?:<@[UW][A-Za-z0-9]+(?:\|[^>\s]*)?>(?:[ \t]+[^\s:]+:)?[ \t]+)?"
)
_PLAIN_SLACK_CHOICE = re.compile(
    r"^\s*(?:(?P<switch>switch)(?:\s+(?P<tool>claude|codex|antigravity))?|(?P<choice>more|split|accept|same|narrow))\s*[.!]?\s*$",
    re.I,
)
_PLAIN_OPTION_CHOICES: dict[str, tuple[str, str]] = {
    **{k.lower(): (v, "") for k, v in REVIEW_OPTIONS.items()},
    **{
        k.lower(): (v, k[len("Switch to "):].lower() if k.lower().startswith("switch to ") else "")
        for k, v in STUCK_OPTIONS.items()
    },
}
_SLACK_TS = re.compile(r"^(\d+)(?:\.(\d+))?$")
_BUILDERS = ("claude", "codex", "antigravity")
_RESOLVE_OPTION_SETS: frozenset[frozenset[str]] = frozenset({
    frozenset({"One more round", "Split", "Accept"}),
    frozenset({"One more round", "Accept"}),
    *(
        frozenset({f"Switch to {other.title()}", f"Keep {current.title()} for one more round", "Narrow", *extra})
        for current in _BUILDERS
        for other in _BUILDERS
        if other != current
        for extra in ((), ("Split",))
    ),
})
_BULLET = re.compile(r"^\s*(?:[-*]|\d+[.)])\s+(.+?)\s*$")
_INLINE_OPTIONS = re.compile(r"^\s*(?:options|choices)\s*:\s*(.+?)\s*$", re.I)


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


def parse_slack_resolve(text: object, *, thread_item: str = "") -> dict[str, str] | None:
    """Parse an owner Slack resolve reply, or a plain choice reply in an ask thread for thread_item."""
    if not isinstance(text, str):
        return None
    body = _SLACK_RESOLVE_PREFIX.sub("", text, count=1)
    if explicit := parse_codex_typed_resolve(body):
        return explicit
    target = _clean_text(thread_item)
    if not target:
        return None
    cleaned = body.strip()
    if match := _PLAIN_SLACK_CHOICE.match(cleaned):
        choice = (match.group("switch") or match.group("choice") or "").lower()
        tool = (match.group("tool") or "").lower()
        return {"target": target, "choice": choice, "tool": tool}
    if mapped := _PLAIN_OPTION_CHOICES.get(cleaned.rstrip(".!").strip().lower()):
        choice, tool = mapped
        return {"target": target, "choice": choice, "tool": tool}
    return None


def is_resolve_question(question: object) -> bool:
    """Return True when a single question offers a complete Forge resolve option set."""
    if not isinstance(question, dict):
        return False
    raw = question.get("options")
    if not isinstance(raw, list):
        return False
    labels = _option_labels(raw)
    return len(labels) == len(raw) == len(set(labels)) and frozenset(labels) in _RESOLVE_OPTION_SETS


def is_resolve_exchange(tool_name: str, payload: dict[str, Any] | None = None) -> bool:
    """Return True when a host question-tool call carries at least one complete resolve option set."""
    if tool_name not in HOST_TOOLS.values() or not isinstance(payload, dict):
        return False
    if "options" in payload:
        return is_resolve_question(payload)
    tool_input = payload.get("tool_input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    return isinstance(questions, list) and any(is_resolve_question(q) for q in questions)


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


def _now_ts() -> float:
    return _parse_at(repo.now(), datetime.now(timezone.utc).timestamp())


def _prune_store(store: Path) -> None:
    cutoff = _now_ts() - _MAX_AGE_SECONDS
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


def _record_matches_pending(rec: dict[str, Any], pending: list[dict[str, Any]]) -> list[dict[str, Any]]:
    source = _clean_text(rec.get("source"))
    if source == "tool":
        return [s for s in pending if _tool_record_matches_stop(rec, s, pending)]
    if source in ("typed", "slack") or _clean_text(rec.get("runtime")) == "slack":
        return [s for s in pending if _typed_or_slack_matches_stop(rec, s)]
    return []


def _mark_ambiguous(path: Path, rec: dict[str, Any]) -> None:
    if rec.get("ambiguous"):
        return
    rec["ambiguous"] = True
    try:
        path.write_text(json.dumps(rec, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        return


def _is_multi_target_question(rec: dict[str, Any], pending: list[dict[str, Any]]) -> bool:
    if _clean_text(rec.get("source")) != "tool" or len(pending) < 2:
        return False
    rec_id = _clean_text(rec.get("id"))
    id_stops = {i for i, s in enumerate(pending) if rec_id and rec_id.startswith("resolve_") and _stop_id_matches(rec_id, s)}
    rec_item = _clean_text(rec.get("item"))
    id_non_checkout = bool(id_stops) and all(pending[i]["kind"] in ("read", "signoff") for i in id_stops)
    cwd_stops = set() if id_non_checkout else {
        i for i, s in enumerate(pending)
        if rec_item and s["kind"] in ("review", "stuck") and _target_matches(rec_item, s["target"])
    }
    bound_stops = id_stops | cwd_stops
    if len({pending[i]["target"].strip().lower() for i in bound_stops}) > 1:
        return True
    question = _clean_text(rec.get("question"))
    if not question:
        return False
    q_low = _norm_rel(question.lower())
    m = re.match(r"^how should forge handle\s+(.+?)\s*\?*$", q_low)
    subject = _norm_name(m.group(1)) if m else None
    text = subject if subject is not None else q_low
    exact_title_stops = (
        {i for i, s in enumerate(pending) if subject in _stop_names(s)[1]}
        if subject is not None else set()
    )
    if (
        exact_title_stops
        and len({pending[i]["target"].strip().lower() for i in exact_title_stops}) == 1
        and not (bound_stops - exact_title_stops)
        and not any(
            subject == ident
            for i, s in enumerate(pending)
            if i not in exact_title_stops
            for ident in _stop_idents(s)
        )
    ):
        return False
    rel_stops = {
        i for i, s in enumerate(pending)
        if s.get("rel") and _contains_ident(text, _norm_rel(_clean_text(s["rel"]).lower()))
    }
    text_stops = {
        i for i, s in enumerate(pending)
        if any(_contains_ident(text, ident) for ident in _stop_idents(s))
    }
    distinct_rels = {_norm_rel(_clean_text(pending[i]["rel"]).lower()) for i in rel_stops}
    if len(distinct_rels) > 1 or len({pending[i]["target"].strip().lower() for i in (bound_stops | text_stops)}) > 1:
        return True
    title_text = _strip_doc_paths(text, pending)
    exact_titles = (
        {t for s in pending for t in _stop_names(s)[1] if subject == t}
        if subject is not None else set()
    )
    def _matched_titles(stop: dict[str, Any]) -> set[str]:
        return {
            t for t in _stop_names(stop)[1]
            if not (exact_titles and t not in exact_titles and any(t in ex for ex in exact_titles))
            and _contains_phrase(title_text, t)
        }
    matched_by_idx = {i: titles for i, s in enumerate(pending) if (titles := _matched_titles(s))}
    if rel_stops:
        rel_titles = {t for i in rel_stops for t in _stop_names(pending[i])[1]}
        if any(i not in rel_stops and (titles - rel_titles) for i, titles in matched_by_idx.items()):
            return True
    if not bound_stops:
        return len(text_stops | set(matched_by_idx)) > 1
    if len(bound_stops) == 1:
        bound_titles = _stop_names(pending[next(iter(bound_stops))])[1]
        return any(i not in bound_stops and (titles - bound_titles) for i, titles in matched_by_idx.items())
    matched_bound = {i: titles for i, titles in matched_by_idx.items() if i in bound_stops}
    if len(matched_bound) > 1 and any(
        titles - _stop_names(pending[j])[1] for i, titles in matched_bound.items() for j in matched_bound if j != i
    ):
        return True
    known_titles = {t for i in (matched_bound or bound_stops) for t in _stop_names(pending[i])[1]}
    return any(i not in bound_stops and (titles - known_titles) for i, titles in matched_by_idx.items())


def _write_exchange(top: Path, key: str, record: dict[str, Any]) -> Path | None:
    now_ts = _now_ts()
    if _parse_at(record.get("at"), now_ts) < now_ts - _MAX_AGE_SECONDS:
        return None
    try:
        pending = _pending_stops(top)
        if len(_record_matches_pending(record, pending)) > 1 or _is_multi_target_question(record, pending):
            record = {**record, "ambiguous": True}
    except (repo.Refused, OSError):
        pass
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


def _answer_values(raw: object) -> list[Any] | None:
    if isinstance(raw, dict):
        values = raw.get("answers")
    elif isinstance(raw, list):
        values = raw
    elif isinstance(raw, str):
        values = [raw]
    else:
        return None
    return values if isinstance(values, list) else None


def _question_key(question: dict[str, Any]) -> str:
    qid = _clean_text(question.get("id"))
    return qid if qid else _clean_text(question.get("question"))


def _single_answer(question: dict[str, Any], answers: dict[str, Any]) -> str:
    key = _question_key(question)
    if not key or key not in answers:
        return ""
    values = _answer_values(answers[key])
    if values is None or len(values) != 1:
        return ""
    answer = _clean_text(values[0])
    if not answer or answer == "User Skipped":
        return ""
    return answer


def has_ordinary_answer(payload: dict[str, Any]) -> bool:
    """Return True when a Claude/Codex question call contains an answered non-resolve question."""
    tool_input = payload.get("tool_input")
    response = payload.get("tool_response")
    if not isinstance(tool_input, dict) or not isinstance(response, dict):
        return False
    questions = tool_input.get("questions")
    answers = response.get("answers")
    if not isinstance(questions, list) or not isinstance(answers, dict):
        return False
    key_counts = Counter(key for q in questions if isinstance(q, dict) and (key := _question_key(q)))
    for question in questions:
        if not isinstance(question, dict) or is_resolve_question(question):
            continue
        key = _question_key(question)
        if not key or key_counts.get(key, 0) != 1 or key not in answers:
            continue
        values = _answer_values(answers[key])
        if values and any((cleaned := _clean_text(v)) and cleaned != "User Skipped" for v in values):
            return True
    return False


def record_hook_exchange(top: Path, payload: dict[str, Any], *, item: str = "") -> Path | None:
    """Record resolve-eligible Claude Code or Codex Plan Mode hook exchanges."""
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
    if not _completed_payload(payload, response):
        return None
    questions = tool_input.get("questions")
    answers = response.get("answers")
    if not isinstance(questions, list) or not questions or not isinstance(answers, dict):
        return None
    key_counts = Counter(key for q in questions if isinstance(q, dict) and (key := _question_key(q)))
    single = len(questions) == 1
    if single and len(answers) != 1:
        return None
    last: Path | None = None
    for idx, question in enumerate(questions):
        if not is_resolve_question(question):
            continue
        if key_counts.get(_question_key(question), 0) != 1:
            continue
        multi = question.get("multiSelect")
        is_multi = question.get("is_multi_select")
        if (multi is not None and multi is not False) or (is_multi is not None and is_multi is not False):
            continue
        options = _option_labels(question.get("options"))
        answer = _single_answer(question, answers)
        if not answer or answer not in options:
            continue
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
            "options": options,
            "answer": answer,
        }
        ev = event if single else f"{event}:{idx}"
        written = _write_exchange(top, marker(runtime, session, ev), record)
        if written is not None:
            last = written
    return last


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
        if not is_resolve_question(ex):
            continue
        multi = ex.get("is_multi_select")
        if multi is not None and multi is not False:
            continue
        options = _option_labels(ex.get("options"))
        answer = _clean_text(ex.get("answer"))
        if not answer or answer == "User Skipped" or answer not in options:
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
            "options": options,
            "answer": answer,
        }
        ev = clean_event if single else f"{clean_event}:{idx}"
        written = _write_exchange(top, marker("antigravity", clean_session, ev), record)
        if written is not None:
            last = written
    return last


def _slack_ts_iso(value: object) -> str:
    raw = _clean_text(value)
    match = _SLACK_TS.fullmatch(raw)
    if not match:
        return ""
    seconds = int(match.group(1))
    if seconds <= 0:
        return ""
    micros = int((match.group(2) or "").ljust(6, "0")[:6])
    try:
        return datetime.fromtimestamp(seconds, tz=timezone.utc).replace(microsecond=micros).isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def record_slack_message(top: Path, receipt: dict[str, Any], *, thread_item: str = "") -> Path | None:
    """Record an owner forge-slack resolve reply."""
    if not isinstance(receipt, dict):
        return None
    parsed = parse_slack_resolve(receipt.get("text"), thread_item=thread_item)
    if not parsed:
        return None
    ts_raw = _clean_text(receipt.get("ts"))
    answer_at = _slack_ts_iso(ts_raw)
    if not answer_at:
        return None
    channel = _clean_text(receipt.get("channel"))
    event_id = _clean_text(receipt.get("event_id")) or ts_raw
    sender = _clean_text(receipt.get("sender"))
    if not event_id or not sender:
        return None
    record = {
        "runtime": "slack", "source": "slack", "session": channel, "item": "", "at": answer_at,
        "consumed": False, "target": parsed["target"], "choice": parsed["choice"], "tool": parsed["tool"],
        "channel": channel, "event_id": event_id, "sender": sender, "ts": ts_raw,
        "thread_ts": _clean_text(receipt.get("thread_ts")),
    }
    return _write_exchange(top, marker("slack", channel or "slack", event_id), record)


# --- ENFORCE resolve verification --------------------------------------------------------


def _target_matches(candidate: str, target: str) -> bool:
    cand, tgt = _clean_text(candidate), _clean_text(target)
    if not cand or not tgt:
        return False
    if tgt == "client-signoff" or tgt.startswith(("docs/", "plans/")):
        return cand == tgt
    if "/" in tgt or (tgt.isupper() and tgt.replace("-", "").replace("_", "").isalnum()):
        return cand.lower() == tgt.lower()
    return cand == tgt


def _valid_option_sets(kind: str, *, can_split: bool, stop_tool: str = "") -> frozenset[frozenset[str]]:
    if kind in ("review", "read", "signoff"):
        return frozenset({frozenset({"One more round", "Split", "Accept"} if can_split else {"One more round", "Accept"})})
    current = (stop_tool or "claude").lower()
    extra = ("Split",) if can_split else ()
    return frozenset(
        frozenset({f"Switch to {other.title()}", f"Keep {current.title()} for one more round", "Narrow", *extra})
        for other in _BUILDERS
        if other != current
    )


def _valid_choices(kind: str, *, can_split: bool) -> set[str]:
    if kind in ("review", "read", "signoff"):
        return {"more", "split", "accept"} if can_split else {"more", "accept"}
    return {"switch", "same", "narrow", "split"} if can_split else {"switch", "same", "narrow"}


def _active_session(host: str) -> str:
    if host == "antigravity":
        return _clean_text(os.environ.get("ANTIGRAVITY_CONVERSATION_ID"))
    if host == "codex":
        return _clean_text(os.environ.get("CODEX_THREAD_ID"))
    if host == "claude":
        return _clean_text(os.environ.get("CLAUDE_CODE_SESSION_ID"))
    return ""


def _terminal_fallback() -> bool:
    blocked = ("ANTIGRAVITY_CONVERSATION_ID", "CLAUDECODE", "CODEX_THREAD_ID", "FORGE_WORKER", "FORGE_RUNNER")
    return (not any(os.environ.get(name) for name in blocked)
            and sys.stdin.isatty() and sys.stdout.isatty())


def _is_fresh(rec_at: object, stop_at: str | None) -> bool:
    if not stop_at:
        return True
    stop_ts = _parse_at(stop_at, -1.0)
    if stop_ts < 0:
        return True
    rec_ts = _parse_at(rec_at, -1.0)
    return rec_ts >= stop_ts


def _read_title(path: Path, body: str, fallback: str) -> str:
    from forge.workflows import read_notes
    heading = re.search(r"^# (.+)$", body, re.M)
    return read_notes.plain(heading[1]) if heading else fallback


def read_identity(rel: str, record: dict[str, Any]) -> str:
    """Return a stable identity for one independent cold-read stop."""
    raw = f"{rel}\0{record.get('read_hash') or ''}\0{record.get('read_at') or ''}\0{record.get('round') or ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def signoff_identity(saved: dict[str, Any]) -> str:
    """Return a stable identity for one independent client sign-off stop."""
    wait = saved.get("owner_wait") or {}
    rev = json.dumps(saved.get("review") or {}, sort_keys=True)
    raw = f"{wait.get('wait_id') or ''}\0{wait.get('at') or ''}\0{rev}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _split_fix(state: dict[str, Any]) -> bool:
    return bool(state.get("split_fix") or (state.get("stacked_on") and
                state.get("why", "").startswith(("Review findings split from ", "Sign-off findings: "))))


def _pending_stops(top: Path, fallback_stop: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    from forge.git.item_records import merged as item_merged
    from forge.workflows import plan_records, proof, read_notes

    try:
        trees = sorted(set(plan_records.worktrees(top).values()) | {top})
    except (repo.Refused, OSError):
        trees = [top]
    try:
        landed = plan_records.landed_ref(top)
    except (repo.Refused, OSError):
        landed = ""
    seen: dict[tuple[str, ...], dict[str, Any]] = {}
    for tree in trees:
        read_files = [notes for folder in ("specs", "decisions", "stories")
                      for notes in sorted((tree / "docs" / folder).glob("*.read.md"))]
        cfg = repo.DEFAULTS
        if read_files and (tree / "forge.toml").is_file():
            try:
                cfg = repo.config(tree)
            except repo.Refused:
                cfg = repo.DEFAULTS
        for state_file in (*sorted((tree / ".factory" / "fixes").glob("*.json")),
                           *sorted((tree / ".factory" / "stories").glob("*/tasks/*.json"))):
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if state.get("status") == "merged":
                continue
            stop = state.get("stop")
            if not isinstance(stop, dict) or (stop.get("choice") and stop.get("by") != "default"):
                continue
            if "question" in stop:
                if stop.get("predicted_files"):
                    continue
                skind = "stuck"
            else:
                skind = "review"
            if state_file.parent.name == "fixes":
                sitem = state_file.stem
                if landed and item_merged(landed, sitem, top):
                    continue
                stitle = read_notes.plain(state.get("why", "")) or sitem
            else:
                skey = state_file.parent.parent.name
                sitem = f"{skey}/{state_file.stem}"
                if landed and item_merged(landed, sitem, top):
                    continue
                stitle = read_notes.plain(state.get("title", "") or state.get("why", "")) or ""
                if not stitle:
                    try:
                        _, _, row = proof.task(tree, sitem)
                        plan = (tree / "plans" / f"{skey}.md").read_text(encoding="utf-8")
                        story_title = re.search(r"^# (.+)$", plan, re.M)
                        stitle = (f"{story_title[1]}: {row.get('name', '')}"
                                  if story_title else row.get("name", "")) or sitem
                    except Exception:
                        stitle = sitem
            key = (sitem, skind)
            entry = {"target": sitem, "kind": skind, "title": stitle, "identity": "",
                     "can_split": not _split_fix(state), "stop_tool": _clean_text(stop.get("tool")).lower(),
                     "stop_at": stop.get("at")}
            if key not in seen or (entry["stop_at"] or "") > (seen[key]["stop_at"] or ""):
                seen[key] = entry
        for notes in read_files:
            doc = notes.with_name(notes.name.removesuffix(".read.md") + ".md")
            if not doc.is_file():
                continue
            try:
                record, findings = read_notes._record(notes.read_text(encoding="utf-8"))
                if not read_notes.legacy_stop(record, findings, cfg["cold_read_rounds"]):
                    continue
                _, body = read_notes._record(doc.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            sitem, rel = doc.stem, doc.relative_to(tree).as_posix()
            ident = read_identity(rel, record)
            key = ("read", rel, ident)
            if key not in seen:
                seen[key] = {"target": sitem, "kind": "read", "rel": rel, "identity": ident,
                             "title": _read_title(doc, body, sitem), "can_split": True,
                             "stop_tool": "", "stop_at": record.get("read_at")}
        signoff_file = tree / ".factory" / "client-signoff.json"
        if signoff_file.is_file():
            try:
                saved = json.loads(signoff_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            if isinstance(saved, dict) and saved.get("stop"):
                ident = signoff_identity(saved)
                key = ("signoff", "client-signoff", ident)
                if key not in seen:
                    seen[key] = {"target": "client-signoff", "kind": "signoff", "identity": ident,
                                 "title": "Client sign-off", "can_split": True, "stop_tool": "",
                                 "stop_at": (saved.get("owner_wait") or {}).get("at")}
    if fallback_stop:
        fkind = fallback_stop["kind"]
        fident = fallback_stop.get("identity") or ""
        if fkind == "read":
            fkey: tuple[str, ...] = ("read", fallback_stop.get("rel") or "", fident)
        elif fkind == "signoff":
            fkey = ("signoff", "client-signoff", fident)
        else:
            fkey = (fallback_stop["target"], fkind)
        if fkey not in seen:
            seen[fkey] = fallback_stop
    return list(seen.values())


def _norm_rel(text: str) -> str:
    return re.sub(r"(?<![a-zA-Z0-9._/-])(?:\./)+(?=[a-zA-Z0-9_])", "", text.replace("\\", "/"))


def _norm_name(text: str) -> str:
    return _clean_text(text).lower().rstrip(".?!").strip()


def _ident_pattern(ident: str) -> str:
    return rf"(?<![a-z0-9._/-]){re.escape(ident.lower())}(?![a-z0-9_/-]|\.[a-z0-9_/-])"


def _contains_ident(text: str, ident: str) -> bool:
    return bool(text and ident and re.search(_ident_pattern(ident), text))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(text and phrase and re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text))


def _stop_idents(stop: dict[str, Any]) -> list[str]:
    rel = _norm_rel(_clean_text(stop.get("rel")).lower())
    tgt = _clean_text(stop.get("target")).lower()
    return [rel, tgt] if rel and tgt and rel != tgt else ([rel] if rel else ([tgt] if tgt else []))


def _stop_target_matches(candidate: str, stop: dict[str, Any]) -> bool:
    raw = _clean_text(candidate).replace("\\", "/")
    rel = _norm_rel(_clean_text(stop.get("rel")))
    return _target_matches(raw, stop["target"]) or bool(rel and _target_matches(_norm_rel(raw), rel))


def _stop_id_matches(rec_id: str, stop: dict[str, Any]) -> bool:
    rel = _norm_rel(_clean_text(stop.get("rel")))
    return bool(rec_id and (rec_id == resolve_id(stop["target"]) or (rel and rec_id == resolve_id(rel))))


_DOC_PATH = re.compile(r"(?<![a-z0-9._-])[a-z0-9._-]+(?:/[a-z0-9._-]+)+\.md(?![a-z0-9_/-]|\.[a-z0-9_/-])", re.I)


def _strip_doc_paths(text: str, pending: list[dict[str, Any]]) -> str:
    text = _DOC_PATH.sub(" ", _norm_rel(text))
    rels = sorted({_norm_rel(_clean_text(s.get("rel")).lower()) for s in pending if s.get("rel")}, key=len, reverse=True)
    for rel in rels:
        text = re.sub(_ident_pattern(rel), " ", text)
    return text


def _stop_names(stop: dict[str, Any]) -> tuple[set[str], set[str]]:
    tgt = stop["target"].strip().lower()
    titles: set[str] = set()
    title = _norm_name(stop.get("title") or "")
    if title:
        titles.add(title)
        if "/" in stop["target"] and ": " in title:
            story_name, task_name = (part.strip() for part in title.split(": ", 1))
            if task_name:
                titles.add(task_name)
                if story_name:
                    titles.add(f"{task_name} (part of {story_name})")
    return ({tgt} | titles), titles


def _same_stop(stop: dict[str, Any], target: str, kind: str, identity: str) -> bool:
    if stop["target"] != target or stop["kind"] != kind:
        return False
    return not identity or stop.get("identity") == identity


def _question_matches_stop(question: str, stop: dict[str, Any], pending: list[dict[str, Any]],
                           *, bound: bool = False) -> bool:
    if not question:
        return bound
    q_low = _norm_rel(question.lower().strip())
    m = re.match(r"^how should forge handle\s+(.+?)\s*\?*$", q_low)
    subject = _norm_name(m.group(1)) if m else None
    _, own_titles = _stop_names(stop)
    own_idents = _stop_idents(stop)
    own_ident = stop.get("identity") or ""

    if subject is not None:
        if subject in own_idents:
            return True
        other_idents = {
            oid
            for other in pending
            if not _same_stop(other, stop["target"], stop["kind"], own_ident)
            for oid in _stop_idents(other)
            if oid not in own_idents
        }
        if subject in other_idents:
            return False
        if subject in own_titles:
            return True
        for other in pending:
            if _same_stop(other, stop["target"], stop["kind"], own_ident):
                continue
            _, other_titles = _stop_names(other)
            if any(oid not in own_idents and _contains_ident(subject, oid) for oid in _stop_idents(other)):
                return False
            if subject in (other_titles - own_titles):
                return False
        return bound and subject in ("this stop", "this stuck item")

    title_text = _strip_doc_paths(q_low, pending)
    for other in pending:
        if _same_stop(other, stop["target"], stop["kind"], own_ident):
            continue
        _, other_titles = _stop_names(other)
        if any(oid not in own_idents and _contains_ident(q_low, oid) for oid in _stop_idents(other)):
            return False
        if any(_contains_phrase(title_text, ot) for ot in (other_titles - own_titles)):
            return False
    if any(_contains_ident(q_low, ident) for ident in own_idents):
        return True
    return any(_contains_phrase(title_text, nm) for nm in own_titles)


def _tool_record_matches_stop(rec: dict[str, Any], stop: dict[str, Any], pending: list[dict[str, Any]]) -> bool:
    if not _is_fresh(rec.get("at"), stop.get("stop_at")):
        return False
    options = frozenset(rec.get("options") or ())
    if options not in _valid_option_sets(stop["kind"], can_split=stop["can_split"], stop_tool=stop["stop_tool"]):
        return False
    rec_item = _clean_text(rec.get("item"))
    rec_id = _clean_text(rec.get("id"))
    if rec_id and rec_id.startswith("resolve_") and not _stop_id_matches(rec_id, stop):
        return False
    if rec_item and stop["kind"] in ("review", "stuck") and not _target_matches(rec_item, stop["target"]):
        return False
    bound = bool(rec_item and _target_matches(rec_item, stop["target"])) or _stop_id_matches(rec_id, stop)
    return _question_matches_stop(_clean_text(rec.get("question")), stop, pending, bound=bound)


def _typed_or_slack_matches_stop(rec: dict[str, Any], stop: dict[str, Any]) -> bool:
    if not _is_fresh(rec.get("at"), stop.get("stop_at")):
        return False
    rec_target = _clean_text(rec.get("target"))
    if not rec_target or not _stop_target_matches(rec_target, stop):
        return False
    rec_item = _clean_text(rec.get("item"))
    if rec_item and stop["kind"] in ("review", "stuck") and not _target_matches(rec_item, stop["target"]):
        return False
    return _clean_text(rec.get("choice")).lower() in _valid_choices(stop["kind"], can_split=stop["can_split"])


def _answer_to_choice(kind: str, answer: str) -> tuple[str, str]:
    """Return (choice, switch_dest) for a tool answer label."""
    if kind in ("review", "read", "signoff"):
        return REVIEW_OPTIONS.get(answer, ""), ""
    mapped = STUCK_OPTIONS.get(answer, "")
    if mapped == "switch" and answer.lower().startswith("switch to "):
        return "switch", answer[len("Switch to "):].strip().lower()
    return mapped, ""


def _tool_mismatch_reason(rec: dict[str, Any], stop: dict[str, Any], pending: list[dict[str, Any]], matched: list[dict[str, Any]]) -> str:
    target, rec_id, rec_item = stop["target"], _clean_text(rec.get("id")), _clean_text(rec.get("item"))
    if rec_id and rec_id.startswith("resolve_") and not _stop_id_matches(rec_id, stop):
        return f"the recorded answer's id '{rec_id}' does not match '{resolve_id(stop.get('rel') or target)}'."
    if rec_item and stop["kind"] in ("review", "stuck") and not _target_matches(rec_item, target):
        return f"the recorded answer was captured for item '{rec_item}', not '{target}'."
    if len(matched) == 1 and not _same_stop(matched[0], target, stop["kind"], stop.get("identity") or ""):
        return f"the recorded answer matched a different open stop '{matched[0]['target']}', not '{target}'."
    rec_question = _clean_text(rec.get("question"))
    bound = bool(rec_item and _target_matches(rec_item, target)) or _stop_id_matches(rec_id, stop)
    if not _question_matches_stop(rec_question, stop, pending, bound=bound):
        if not rec_question:
            return "the recorded answer has no prompt or item identifier matching this stop."
        expected = f"How should Forge handle {stop.get('title') or target}?"
        return f"the recorded prompt '{rec_question}' does not match '{expected}'."
    return "no fresh, unconsumed owner answer matches this stop."


def _refusal_message(target: str, kind: str, reason: str, *, can_split: bool, stop_tool: str = "", title: str = "", tool: str = "") -> tuple[str, str]:
    if kind == "stuck":
        current = (stop_tool or "claude").lower()
        req = tool.lower()
        other = req if req in _BUILDERS and req != current else SWITCH_WORKER.get(current, "claude")
        options = [f"Switch to {other.title()}", f"Keep {current.title()} for one more round", "Narrow",
                   *(["Split"] if can_split else [])]
        codex_choices = "switch|same|narrow|split" if can_split else "switch|same|narrow"
        prompt = f"How should Forge handle {title}?" if title else "How should Forge handle this stuck item?"
        route = _stop_instruction(prompt, options, target=target, codex_choices=codex_choices, switch_note=True)
        tool_flag = f" --tool {req}" if req in _BUILDERS else ""
        cmd = f'forge close {target} --resolve <{codex_choices}>{tool_flag} --reason "<human\'s choice>"'
    else:
        options = ["One more round", "Split", "Accept"] if can_split else ["One more round", "Accept"]
        codex_choices = "more|split|accept" if can_split else "more|accept"
        prompt = f"How should Forge handle {title}?" if title else "How should Forge handle this stop?"
        route = _stop_instruction(prompt, options, target=target, codex_choices=codex_choices)
        if kind == "read":
            cmd = f'forge read {target} --resolve <accept|more|split> --reason "<human\'s choice>"'
        elif kind == "signoff":
            cmd = 'forge decision accept client-signoff --by "<name>" --resolve <accept|more|split> --reason "<human\'s choice>"'
        else:
            cmd = f'forge close {target} --resolve <{codex_choices}> --reason "<human\'s choice>"'
    slack_fmt = f"resolve {target} <{codex_choices}>"
    return (
        f"Cannot verify owner's resolve choice for {target}: {reason}\n"
        f"{route}\n"
        f"Or have the owner run the command directly in their own interactive terminal, "
        f"or reply via forge-slack with `resolve <target> <choice>` (for this stop: `{slack_fmt}`).",
        cmd,
    )


def verify_resolve(
    top: Path,
    target: str,
    choice: str,
    *,
    kind: str = "review",
    stop_at: str | None = None,
    can_split: bool = True,
    stop_tool: str = "",
    tool: str = "",
    title: str = "",
    rel: str = "",
    identity: str = "",
) -> dict[str, Any] | None:
    """Verify a resolve choice against host question-tool, Codex typed, terminal, or Slack proof."""
    if _terminal_fallback():
        return None
    host = active_host()
    is_worker = os.environ.get("FORGE_WORKER") == "1" or os.environ.get("FORGE_RUNNER") == "1"
    session = _active_session(host) if host else ""
    dest = (tool or SWITCH_WORKER.get((stop_tool or "claude").lower(), "claude")).lower() if kind == "stuck" else ""
    current_stop = {"target": target, "kind": kind, "title": title, "rel": rel, "identity": identity,
                    "can_split": can_split, "stop_tool": (stop_tool or "").lower(), "stop_at": stop_at}
    pending = _pending_stops(top, fallback_stop=current_stop)
    store = _store_dir(top)
    candidates: list[tuple[float, str, Path, dict[str, Any], bool]] = []
    ambiguous = False
    conflict_note = ""
    conflict_key: tuple[float, str] = (-1.0, "")
    if store.is_dir():
        for path in sorted(store.glob("*.json")):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(rec, dict) or rec.get("consumed"):
                continue
            runtime = _clean_text(rec.get("runtime"))
            source = _clean_text(rec.get("source"))
            if source == "tool":
                eligible = (not is_worker and bool(host) and runtime == host and bool(session)
                            and _clean_text(rec.get("session")) == session)
                matched = [s for s in pending if _tool_record_matches_stop(rec, s, pending)]
            elif source == "typed":
                eligible = (not is_worker and host == "codex" and runtime == "codex" and bool(session)
                            and _clean_text(rec.get("session")) == session)
                matched = [s for s in pending if _typed_or_slack_matches_stop(rec, s)]
            elif source == "slack" or runtime == "slack":
                eligible = True
                matched = [s for s in pending if _typed_or_slack_matches_stop(rec, s)]
            else:
                continue
            if rec.get("ambiguous"):
                if eligible and any(_same_stop(s, target, kind, identity) for s in matched):
                    ambiguous = True
                continue
            if len(matched) > 1:
                _mark_ambiguous(path, rec)
                if eligible and any(_same_stop(s, target, kind, identity) for s in matched):
                    ambiguous = True
                continue
            if len(matched) != 1 or not _same_stop(matched[0], target, kind, identity):
                if (eligible and source == "tool" and _is_fresh(rec.get("at"), stop_at)
                        and frozenset(rec.get("options") or ()) in _valid_option_sets(kind, can_split=can_split, stop_tool=stop_tool)):
                    key = (_parse_at(rec.get("at"), 0.0), path.name)
                    if key >= conflict_key:
                        conflict_key = key
                        conflict_note = _tool_mismatch_reason(rec, current_stop, pending, matched)
                continue
            candidates.append((_parse_at(rec.get("at"), 0.0), path.name, path, rec, eligible))
    if not candidates:
        msg = ("the recorded answer matches more than one open stop; identify this stop explicitly." if ambiguous
               else conflict_note or "no fresh, unconsumed owner answer matches this stop.")
        repo.refuse(_refusal_message(target, kind, msg, can_split=can_split, stop_tool=stop_tool, title=title, tool=tool))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, path, latest, latest_eligible = candidates[0]
    if not latest_eligible:
        msg = ("a newer verified owner answer in another session supersedes the earlier choice; resolve from that session."
               if any(item[4] for item in candidates[1:]) else "no fresh, unconsumed owner answer matches this stop.")
        repo.refuse(_refusal_message(target, kind, msg, can_split=can_split, stop_tool=stop_tool, title=title, tool=tool))
    source = _clean_text(latest.get("source"))
    runtime = _clean_text(latest.get("runtime"))
    if source == "tool":
        got_choice, got_dest = _answer_to_choice(kind, _clean_text(latest.get("answer")))
    else:
        got_choice = _clean_text(latest.get("choice")).lower()
        got_dest = (_clean_text(latest.get("tool")) or SWITCH_WORKER.get((stop_tool or "claude").lower(), "claude")).lower() if got_choice == "switch" else ""
    if got_choice != choice:
        repo.refuse(_refusal_message(
            target, kind,
            f"the owner's latest recorded answer is '{got_choice or latest.get('answer')}', not '{choice}'.",
            can_split=can_split, stop_tool=stop_tool, title=title, tool=tool,
        ))
    if kind == "stuck" and choice == "switch" and got_dest != dest:
        repo.refuse(_refusal_message(
            target, kind,
            f"the owner's latest recorded switch destination is '{got_dest}', not '{dest}'.",
            can_split=can_split, stop_tool=stop_tool, title=title, tool=tool,
        ))
    return {"path": path, "source": source, "runtime": runtime}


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
