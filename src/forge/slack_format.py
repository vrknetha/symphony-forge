"""Pure stdlib Slack Block Kit formatting, intent tags, host detection and signature helpers."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
import re
import socket
from typing import Any

INTENT_LABELS: dict[str, str] = {
    "ask": "❓ Question",
    "handoff": "🤝 Handoff",
    "blocked": "🚧 Blocked",
    "decision": "🧭 Your call",
    "fyi": "💬 Heads up",
    "claimed": "🔨 Claimed",
    "shipped": "✅ Shipped",
}
INTENT_KINDS = tuple(INTENT_LABELS)

_KIND_PREFIX = re.compile(r"^\s*\[([A-Za-z]+)\](?:[ \t]+|(?=\r?\n|$))")
_USER_TARGET = re.compile(r"^<@([UW][A-Za-z0-9]+)>(?:[ \t]+([^\s:]+):)?$")
_BUILTIN_BROADCAST = re.compile(r"<!(?:channel|here|everyone)(?:\|[^>\s]*)?>")
_LEADING_BUILTIN_BROADCAST = re.compile(r"^\s*<!(?:channel|here|everyone)(?:\|[^>\s]*)?>")
_ADDRESSED_PREFIX = re.compile(r"^\s*(?:<@|forge-all\b)")
_BOT_FROM_PREFIX = re.compile(r"^From ([UW][A-Za-z0-9]+) ([^\s:]+)(?:[ \t]+(.*))?$")
_FORGE_BLOCK_ID = re.compile(r"^forge:([UW][A-Za-z0-9]+):([^\s:]+)$")


def match_builtin_broadcast(text: str) -> tuple[bool, str]:
    leading = _LEADING_BUILTIN_BROADCAST.match(text)
    if leading:
        return True, text[leading.end():]
    if _BUILTIN_BROADCAST.search(text):
        return True, text
    return False, text


def starts_with_address(text: str) -> bool:
    return bool(_ADDRESSED_PREFIX.match(text))


def ordinary_deliveries(
    eligible: set[str],
    project_auth: Mapping[str, Mapping[str, Any]],
    *,
    tracked_name: str | None,
    tracked_proj: str | None,
    owner_of,
    user: str,
    sender_session: str | None,
    skip_bot_self: bool,
) -> list[tuple[str, str | None, bool, bool, str]]:
    """Build per-recipient (session, via, buffer_unarmed, react, sender) specs for ordinary traffic."""
    result: list[tuple[str, str | None, bool, bool, str]] = []
    excluded_proj = tracked_proj if tracked_proj in eligible else None
    if excluded_proj is not None and tracked_name is not None:
        t_owner = owner_of(excluded_proj)
        if not (skip_bot_self and t_owner == user and (sender_session is None or tracked_name == sender_session)):
            result.append((tracked_name, "thread_follow", True, True, t_owner))
    for proj in eligible:
        if proj == excluded_proj or project_auth[proj]["deliver"] != "all":
            continue
        primary = project_auth[proj]["primary"]
        p_owner = owner_of(proj)
        if skip_bot_self and p_owner == user and (sender_session is None or primary == sender_session):
            continue
        result.append((primary, "channel_all", False, False, p_owner))
    return result


def extract_unaddressed_bot_origin(
    text: str,
    blocks: object = None,
) -> tuple[str | None, str | None, str] | None:
    lines = text.splitlines()
    from_origin: tuple[str, str] | None = None
    body = text
    if lines:
        match = _BOT_FROM_PREFIX.match(lines[0].strip())
        if match:
            from_user, from_session, first_body = match.groups()
            from_origin = (from_user, from_session)
            tail = "\n".join(lines[1:])
            body = f"{first_body}\n{tail}" if first_body and tail else (first_body or tail)
    block_origin: tuple[str, str] | None = None
    if isinstance(blocks, Sequence) and not isinstance(blocks, (str, bytes)):
        for block in blocks:
            if not isinstance(block, Mapping) or block.get("type") != "context":
                continue
            block_id = block.get("block_id")
            if not isinstance(block_id, str) or not block_id.startswith("forge:"):
                continue
            match = _FORGE_BLOCK_ID.fullmatch(block_id)
            if not match:
                return None
            candidate = (match.group(1), match.group(2))
            if block_origin is not None and block_origin != candidate:
                return None
            block_origin = candidate
    if from_origin is not None and block_origin is not None and from_origin != block_origin:
        return None
    origin = from_origin or block_origin
    if origin is None:
        return None, None, body
    return origin[0], origin[1], body


def normalize_kind(kind: str | None, *, addressed: bool = False) -> str:
    if kind is None:
        return "fyi"
    cleaned = kind.strip().lower() if isinstance(kind, str) else ""
    if cleaned not in INTENT_LABELS:
        raise ValueError(f"Choose --kind from {', '.join(INTENT_KINDS)}.")
    return cleaned


def parse_kind(text: str, *, default: str = "ask") -> tuple[str, str]:
    match = _KIND_PREFIX.match(text)
    if match:
        candidate = match.group(1).lower()
        if candidate in INTENT_LABELS:
            return candidate, text[match.end():]
    return default, text


def detect_host(env: Mapping[str, str] | None = None) -> str | None:
    source = os.environ if env is None else env

    def has(key: str) -> bool:
        value = source.get(key)
        return isinstance(value, str) and bool(value.strip())

    is_t3 = has("T3_ACP_MCP_NODE") or any(
        key.startswith("T3_CODE_") and isinstance(value, str) and bool(value.strip())
        for key, value in source.items()
    )
    is_agy = has("ANTIGRAVITY_CONVERSATION_ID") or has("ANTIGRAVITY_APP_DATA_DIR")
    is_codex = has("CODEX_THREAD_ID")
    is_claude = has("CLAUDECODE")

    if is_t3:
        if is_agy:
            return "T3 Code · Antigravity"
        if is_codex:
            return "T3 Code · Codex"
        if is_claude:
            return "T3 Code · Claude"
        return "T3 Code"
    if is_agy:
        return "Antigravity"
    if is_codex:
        return "Codex"
    if is_claude:
        return "Claude Code"
    return None


def resolve_machine(data: Mapping[str, Any] | None = None) -> str | None:
    if data is not None:
        configured = data.get("machine")
        if isinstance(configured, str) and configured.strip():
            return configured.strip()
    hostname = socket.gethostname().split(".", 1)[0].strip()
    return hostname or None


def resolve_coordinator_name(
    data: Mapping[str, Any],
    project: Mapping[str, Any],
    session: str,
    *,
    override: str | None = None,
) -> str | None:
    if isinstance(override, str) and override.strip():
        return override.strip()
    names = project.get("names")
    if isinstance(names, Mapping):
        per_session = names.get(session)
        if isinstance(per_session, str) and per_session.strip():
            return per_session.strip()
    default_name = data.get("coordinator_name")
    if isinstance(default_name, str) and default_name.strip():
        return default_name.strip()
    return None


def resolve_person_name(
    data: Mapping[str, Any] | None,
    user_id: str | None = None,
) -> str | None:
    if not isinstance(data, Mapping):
        return None
    people = data.get("people")
    if not isinstance(people, Mapping):
        return None
    target = user_id if user_id is not None else data.get("user_id")
    if not isinstance(target, str) or not target.strip():
        return None
    target = target.strip()
    for person_name, uid in people.items():
        if isinstance(person_name, str) and person_name.strip() and uid == target:
            return person_name.strip()
    return None


def format_target(address: str | None) -> str | None:
    if not address:
        return None
    if address == "forge-all":
        return "forge-all"
    match = _USER_TARGET.fullmatch(address)
    if not match:
        return address
    user_id, session = match.groups()
    if session:
        return f"<@{user_id}> ({session})"
    return f"<@{user_id}>"


DEFAULT_APP_NAME = "Symphony Forge"


def resolve_app_name(project: Mapping[str, Any] | None = None) -> str:
    if isinstance(project, Mapping):
        for key in ("name", "alias"):
            value = project.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return DEFAULT_APP_NAME


def format_signature(
    *,
    app_name: str | None = DEFAULT_APP_NAME,
    person: str | None = None,
    session: str | None = None,
    coordinator_name: str | None = None,
    host: str | None = None,
    machine: str | None = None,
    item: str | None = None,
) -> str:
    app_label = (
        app_name.strip()
        if isinstance(app_name, str) and app_name.strip()
        else DEFAULT_APP_NAME
    )
    person_label = person.strip() if isinstance(person, str) else ""
    sess = session.strip() if isinstance(session, str) else ""
    coord = coordinator_name.strip() if isinstance(coordinator_name, str) else ""
    if coord:
        inner = " · ".join(part for part in (person_label, sess) if part)
        identity = f"{coord} ({inner})" if inner else coord
    elif person_label and sess:
        identity = f"{person_label} ({sess})"
    else:
        identity = person_label or sess
    segments = [
        f"⚒️ {app_label}",
        identity,
        host.strip() if isinstance(host, str) else "",
        machine.strip() if isinstance(machine, str) else "",
        item.strip() if isinstance(item, str) else "",
    ]
    return " · ".join(segment for segment in segments if segment)


def format_envelope(
    user_id: str,
    session: str,
    body: str,
    *,
    kind: str,
    address: str | None = None,
) -> str:
    tagged = f"[{kind}] {body}"
    if address is None:
        return tagged
    return f"{address}\nFrom {user_id} {session}\n{tagged}"


def _valid_pr_url(url: str | None) -> bool:
    return (
        isinstance(url, str)
        and url.startswith(("https://", "http://"))
        and not any(ch.isspace() or ch in "<>|" for ch in url)
    )


def format_item_meta(
    body: str,
    *,
    pr_number: int | None = None,
    pr_url: str | None = None,
    unblocks: Sequence[str] | None = None,
) -> str | None:
    segments: list[str] = []
    if isinstance(pr_number, int) and not isinstance(pr_number, bool) and pr_number > 0:
        has_url = _valid_pr_url(pr_url)
        already_in_body = (
            (has_url and pr_url in body)
            or bool(re.search(rf"(?i)(?<![A-Za-z0-9_])PR\s*#{pr_number}(?!\d)", body))
        )
        if not already_in_body:
            segments.append(f"<{pr_url}|PR #{pr_number}>" if has_url else f"PR #{pr_number}")
    if unblocks:
        remaining: list[str] = []
        seen: set[str] = set()
        for raw in unblocks:
            if not isinstance(raw, str):
                continue
            part = raw.strip()
            if not part or part in seen:
                continue
            seen.add(part)
            if not re.search(rf"(?<![A-Za-z0-9_/-]){re.escape(part)}(?![A-Za-z0-9_/-])", body):
                remaining.append(part)
        if remaining:
            segments.append(f"Unblocks: {', '.join(remaining)}")
    return " · ".join(segments) if segments else None


def format_blocks(
    body: str,
    *,
    kind: str,
    address: str | None = None,
    signature: str,
    meta: str | None = None,
    sender_user: str | None = None,
    sender_session: str | None = None,
) -> list[dict[str, Any]]:
    label = INTENT_LABELS[kind]
    target = format_target(address)
    lead = f"{target} · *{label}*" if target else f"*{label}*"
    section = f"{lead}\n{body}\n{meta}" if isinstance(meta, str) and meta.strip() else f"{lead}\n{body}"
    context_block: dict[str, Any] = {
        "type": "context",
        "elements": [{"type": "plain_text", "text": signature, "emoji": True}],
    }
    if (
        isinstance(sender_user, str)
        and sender_user
        and isinstance(sender_session, str)
        and sender_session
    ):
        context_block["block_id"] = f"forge:{sender_user}:{sender_session}"
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": section}},
        context_block,
    ]


def format_claim_text(item: str, branch: str, starter: str | None = None) -> str:
    if starter:
        return f"Claimed {item} on {branch} by {starter} — dibs locked in Git."
    return f"Claimed {item} on {branch} — dibs locked in Git."
