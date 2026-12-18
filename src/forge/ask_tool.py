"""Host question-tool prompts, option parsing, and resolve-exchange contract."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from forge import agychat

ANTIGRAVITY_TOOL = "ask_question"
CLAUDE_TOOL = "AskUserQuestion"
CODEX_TOOL = "request_user_input"
HOST_TOOLS: dict[str, str] = {
    "antigravity": ANTIGRAVITY_TOOL,
    "claude": CLAUDE_TOOL,
    "codex": CODEX_TOOL,
}
STORE_DIR = "resolve-exchanges"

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


# --- Pinned CAPTURE / ENFORCE contract stubs -------------------------------------------


def record_hook_exchange(top: Path, tool: str, payload: dict[str, Any], **kwargs: Any) -> Path | None:
    """Record a resolve-eligible Claude Code or Codex Plan Mode hook exchange (implemented in CAPTURE)."""
    return None


def record_codex_typed_resolve(top: Path, prompt: str, **kwargs: Any) -> Path | None:
    """Record a Codex Default-mode typed resolve confirmation (implemented in CAPTURE)."""
    return None


def record_antigravity_exchange(top: Path, payload: dict[str, Any], **kwargs: Any) -> Path | None:
    """Record a resolve-eligible Antigravity ask_question exchange (implemented in CAPTURE)."""
    return None


def record_slack_message(top: Path, text: str, **kwargs: Any) -> Path | None:
    """Record an owner forge-slack resolve reply (implemented in CAPTURE)."""
    return None


def verify_resolve(top: Path, target: str, choice: str, **kwargs: Any) -> dict[str, Any] | None:
    """Verify a resolve choice against recorded host/Slack receipts (implemented in ENFORCE)."""
    return None


def consume_resolve(top: Path, receipt: dict[str, Any] | Path | None, **kwargs: Any) -> None:
    """Mark a verified resolve exchange consumed after commit (implemented in ENFORCE)."""
    return None
