"""Pure stdlib Slack Block Kit formatting, intent tags, host detection and signature helpers."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import os
from pathlib import Path
import re
import tomllib
from typing import Any

from forge.state import settings as forge_settings, slack_platform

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

HUMAN_ADDRESS = re.compile(r"^\s*(?:forge-all(?=\s|$)|<@([^>|\s]+)(?:\|[^>\s]*)?>(?:[ \t]+([^\s:]+):|(?=\s|$)))")
HUMAN_MENTION = re.compile(r"<@([^>|\s]+)(?:\|[^>\s]*)?>")
_BOT_RECIPIENT = re.compile(r"<@([^>|\s]+)(?:\|[^>\s]*)?>(?:[ \t]+([^\s:]+):)?")
_BOT_ADDR_EXPR = (
    r"(?:forge-all|<@[^>|\s]+(?:\|[^>\s]*)?>(?:[ \t]+[^\s:]+:)?"
    r"(?:[ \t]+<@[^>|\s]+(?:\|[^>\s]*)?>(?:[ \t]+[^\s:]+:)?)*)"
)
BOT_ADDRESS = re.compile(rf"^{_BOT_ADDR_EXPR}$")
BOT_FROM = re.compile(r"^From ([UW][A-Za-z0-9]+) ([^\s:]+)$")
BOT_FLAT_ENVELOPE = re.compile(
    rf"^({_BOT_ADDR_EXPR})[ \t]+From ([UW][A-Za-z0-9]+) ([^\s:]+)(?:[ \t]+(.*))?$",
)
BOT_FROM_PREFIX = re.compile(r"^From ([UW][A-Za-z0-9]+) ([^\s:]+)(?:[ \t]+(.*))?$")
BOT_MALFORMED_ENVELOPE = re.compile(
    r"^(?:forge-all|<@[^>|\s]+(?:\|[^>\s]*)?>).*[ \t]+From [UW][A-Za-z0-9]+ [^\s:]+",
)
_KIND_PREFIX = re.compile(r"^\s*\[([A-Za-z]+)\](?:[ \t]+|(?=\r?\n|$))")
_USER_TARGET = re.compile(r"^<@([UW][A-Za-z0-9]+)>(?:[ \t]+([^\s:]+):)?$")
_BUILTIN_BROADCAST = re.compile(r"<!(?:channel|here|everyone)(?:\|[^>\s]*)?>")
_LEADING_BUILTIN_BROADCAST = re.compile(r"^\s*<!(?:channel|here|everyone)(?:\|[^>\s]*)?>")
_ADDRESSED_PREFIX = re.compile(r"^\s*(?:<@|forge-all\b)")
_FORGE_BLOCK_ID = re.compile(r"^forge:([UW][A-Za-z0-9]+):([^\s:]+)$")


def parse_bot_recipients(addr: str) -> list[tuple[str, str | None]] | None:
    if addr == "forge-all":
        return None
    return [(match.group(1), match.group(2)) for match in _BOT_RECIPIENT.finditer(addr)]


def parse_bot_envelope(
    text: str,
) -> tuple[list[tuple[str, str | None]] | None, str, str, str] | None:
    lines = text.splitlines()
    if not lines:
        return None
    first = lines[0].strip()
    if BOT_ADDRESS.match(first):
        if len(lines) < 2:
            return None
        origin = BOT_FROM.match(lines[1].strip())
        if not origin:
            return None
        from_user, sender_session = origin.groups()
        return parse_bot_recipients(first), from_user, sender_session, "\n".join(lines[2:])
    flat = BOT_FLAT_ENVELOPE.match(first)
    if not flat:
        return None
    addr, from_user, sender_session, first_body = flat.groups()
    tail = "\n".join(lines[1:])
    body = f"{first_body}\n{tail}" if first_body and tail else (first_body or tail)
    return parse_bot_recipients(addr), from_user, sender_session, body


def match_builtin_broadcast(text: str) -> tuple[bool, str]:
    leading = _LEADING_BUILTIN_BROADCAST.match(text)
    if leading:
        return True, text[leading.end():]
    if _BUILTIN_BROADCAST.search(text):
        return True, text
    return False, text


def starts_with_address(text: str) -> bool:
    return bool(_ADDRESSED_PREFIX.match(text))


def mentions_routable_bot(
    text: str,
    eff_bot_user: str | None,
    channel_main: str | None,
    channel_tokens: Mapping[str, str],
) -> bool:
    if not eff_bot_user:
        return False
    address = HUMAN_ADDRESS.match(text)
    if address and address.group(1) == eff_bot_user:
        sess_token = address.group(2)
        return (channel_tokens.get(sess_token) if sess_token is not None else channel_main) is not None
    return channel_main is not None and any(
        match.group(1) == eff_bot_user for match in HUMAN_MENTION.finditer(text)
    )


def bot_recipients_hit_unlisted(
    recipients: Sequence[tuple[str, str | None]],
    eff_bot_user: str | None,
    channel_main: str | None,
    channel_tokens: Mapping[str, str],
    *,
    session_checkouts: Mapping[tuple[str, str], str] | None = None,
    channel: str | None = None,
    authorized_projects: set[str] | None = None,
) -> bool:
    if not eff_bot_user:
        return False
    for target, sess_token in recipients:
        if target != eff_bot_user:
            continue
        resolved = channel_main if sess_token is None else channel_tokens.get(sess_token)
        if resolved is None:
            continue
        if authorized_projects is None:
            return True
        if (session_checkouts is not None and channel is not None
                and session_checkouts.get((channel, resolved)) not in authorized_projects):
            return True
    return False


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
        match = BOT_FROM_PREFIX.match(lines[0].strip())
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
    return None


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
    body: str | None = None,
) -> str:
    app_label = (
        app_name.strip()
        if isinstance(app_name, str) and app_name.strip()
        else DEFAULT_APP_NAME
    )
    person_label = person.strip() if isinstance(person, str) else ""
    sess = session.strip() if isinstance(session, str) else ""
    coord = coordinator_name.strip() if isinstance(coordinator_name, str) else ""
    seen_names: set[str] = {app_label.lower()}
    coord_part = coord if coord and coord.lower() not in seen_names else ""
    if coord_part:
        seen_names.add(coord_part.lower())
    person_part = person_label if person_label and person_label.lower() not in seen_names else ""
    if person_part:
        seen_names.add(person_part.lower())
    sess_part = sess if sess and sess.lower() not in seen_names else ""
    if coord_part:
        inner = " · ".join(part for part in (person_part, sess_part) if part)
        identity = f"{coord_part} ({inner})" if inner else coord_part
    elif person_part and sess_part:
        identity = f"{person_part} ({sess_part})"
    else:
        identity = person_part or sess_part
    item_part = item.strip() if isinstance(item, str) else ""
    if item_part and isinstance(body, str) and body:
        visible = _visible_body_text(body)
        if re.search(rf"(?<![A-Za-z0-9_/-]){re.escape(item_part)}(?![A-Za-z0-9_/-])", visible):
            item_part = ""
    segments = [
        f"⚒️ {app_label}",
        identity,
        host.strip() if isinstance(host, str) else "",
        machine.strip() if isinstance(machine, str) else "",
        item_part,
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
        visible = _visible_body_text(body)
        remaining: list[str] = []
        seen: set[str] = set()
        for raw in unblocks:
            if not isinstance(raw, str):
                continue
            part = raw.strip()
            if not part or part in seen:
                continue
            seen.add(part)
            if not re.search(rf"(?<![A-Za-z0-9_/-]){re.escape(part)}(?![A-Za-z0-9_/-])", visible):
                remaining.append(part)
        if remaining:
            segments.append(f"Unblocks: {', '.join(remaining)}")
    return " · ".join(segments) if segments else None


_MAX_SECTION_TEXT = 3000
_FENCE_OPEN = re.compile(r"^([ \t]{0,3})((?:[-*+•]|\d+[.)])[ \t]+)?(`{3,}|~{3,})(.*)$")
_TRIPLE_TICK_RUN = re.compile(r"`{3,}")
_SLACK_TOKEN = re.compile(r"<(?:[@#!][^>\n]+|(?:https?|mailto):[^>\n]+)>")
_LABELED_SLACK_LINK = re.compile(r"<(?:https?|mailto):[^|>\n]+\|([^>\n]+)>")
_MD_LINK_SCHEME = re.compile(r"\(((?:https?|mailto):)")
_MD_BOLD = re.compile(r"\*\*(?=\S)([^\n]*?\S)\*\*")
_SLACK_EMPHASIS = re.compile(
    r"(?<![A-Za-z0-9*])\*(?=[^*\s])(?:[^*\n]*?[^*\s])?\*(?![A-Za-z0-9*])"
    r"|(?<![A-Za-z0-9_])_(?=[^_\s])(?:[^_\n]*?[^_\s])?_(?![A-Za-z0-9_])"
    r"|(?<![A-Za-z0-9~])~(?=[^~\s])(?:[^~\n]*?[^~\s])?~(?![A-Za-z0-9~])"
)
_MD_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+(.+?)[ \t]*$", re.MULTILINE)
_MD_BULLET = re.compile(r"^([ \t]*)[-*][ \t]+", re.MULTILINE)
_BLANK_LINE = re.compile(r"\r?\n[ \t]*\r?\n")
_PLACEHOLDER = re.compile(r"\x00FORGE_TK_(\d+)\x00")


def _scan_fenced_blocks(text: str) -> list[tuple[int, int, str, str, int]]:
    """Return (start, end, open_line, close_fence, close_line_start) for fenced code blocks."""
    blocks: list[tuple[int, int, str, str, int]] = []
    pos = 0
    fence_start = -1
    open_line = ""
    close_fence = ""
    close_re: re.Pattern[str] | None = None
    for line in text.splitlines(keepends=True):
        line_start = pos
        pos += len(line)
        body = line.rstrip("\r\n")
        if close_re is None:
            match = _FENCE_OPEN.match(body)
            if not match:
                continue
            indent, prefix, fence, info = match.groups()
            if fence[0] == "`" and "`" in info:
                continue
            prefix = prefix or ""
            skip = len(indent) + len(prefix) if prefix else 0
            fence_start = line_start + skip
            raw_open = line[skip:]
            open_line = raw_open if raw_open.endswith("\n") else f"{raw_open}\n"
            close_fence = fence if prefix else f"{indent}{fence}"
            max_indent = len((indent + prefix).expandtabs(4)) + 3 if prefix else 3
            close_re = re.compile(
                rf"^[ \t]{{0,{max_indent}}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$"
            )
        elif close_re.match(body):
            blocks.append((fence_start, line_start + len(body), open_line, close_fence, line_start))
            close_re = None
    if close_re is not None:
        blocks.append((fence_start, len(text), open_line, close_fence, len(text)))
    return blocks


def _find_matching_backticks(text: str, start: int, end: int, length: int) -> int:
    pos = start
    while pos < end:
        found = text.find("`", pos, end)
        if found == -1:
            return -1
        run_end = found
        while run_end < end and text[run_end] == "`":
            run_end += 1
        if run_end - found == length:
            return found
        pos = run_end
    return -1


def _scan_inline_protected(text: str) -> list[tuple[int, int]]:
    """Return (start, end) spans for inline code spans (1+ backticks) and Slack tokens."""
    spans: list[tuple[int, int]] = []
    n = len(text)
    i = 0
    while i < n:
        next_tick = text.find("`", i)
        next_lt = text.find("<", i)
        if next_tick == -1 and next_lt == -1:
            break
        if next_tick != -1 and (next_lt == -1 or next_tick < next_lt):
            tick_end = next_tick
            while tick_end < n and text[tick_end] == "`":
                tick_end += 1
            blank = _BLANK_LINE.search(text, tick_end)
            para_end = blank.start() if blank else n
            close_pos = _find_matching_backticks(text, tick_end, para_end, tick_end - next_tick)
            if close_pos != -1:
                span_end = close_pos + (tick_end - next_tick)
                spans.append((next_tick, span_end))
                i = span_end
            else:
                i = tick_end
        else:
            match = _SLACK_TOKEN.match(text, next_lt)
            if match:
                spans.append((match.start(), match.end()))
                i = match.end()
            else:
                i = next_lt + 1
    return spans


def _convert_md_links(text: str) -> str:
    """Convert [label](url) links (balanced brackets/parens) to escaped Slack <url|label>."""
    if "](" not in text:
        return text
    parts: list[str] = []
    cursor = 0
    search_from = 0
    n = len(text)
    while search_from < n:
        open_pos = text.find("[", search_from)
        if open_pos == -1:
            break
        pos = open_pos + 1
        b_depth = 1
        close_bracket = -1
        while pos < n:
            ch = text[pos]
            if ch in "\r\n":
                break
            if ch == "\\" and pos + 1 < n and text[pos + 1] in "[]\\":
                pos += 2
                continue
            if ch == "[":
                b_depth += 1
            elif ch == "]":
                b_depth -= 1
                if b_depth == 0:
                    close_bracket = pos
                    break
            pos += 1
        scheme = (
            _MD_LINK_SCHEME.match(text, close_bracket + 1)
            if close_bracket > open_pos + 1
            else None
        )
        if not scheme:
            search_from = open_pos + 1
            continue
        pos = scheme.end()
        depth = 0
        close_pos = -1
        while pos < n:
            ch = text[pos]
            if ch.isspace() or ch in "<>":
                break
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    close_pos = pos
                    break
                depth -= 1
            pos += 1
        if close_pos != -1:
            url = text[scheme.start(1):close_pos]
            label = text[open_pos + 1:close_bracket].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            parts.append(text[cursor:open_pos])
            parts.append(f"<{url}|{label}>")
            cursor = close_pos + 1
            search_from = cursor
        else:
            search_from = open_pos + 1
    if not parts:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def _scan_split_protected(text: str) -> list[tuple[int, int]]:
    """Return inline code, Slack token, and emphasis spans for safe section splitting."""
    spans = _scan_inline_protected(text)
    if "*" not in text and "_" not in text and "~" not in text:
        return spans
    if spans:
        chars = list(text)
        for start, end in spans:
            chars[start:end] = ["\x01"] * (end - start)
        masked = "".join(chars)
    else:
        masked = text
    spans.extend((m.start(), m.end()) for m in _SLACK_EMPHASIS.finditer(masked))
    spans.sort(key=lambda s: (s[0], -s[1]))
    return spans


def _visible_body_text(body: str) -> str:
    """Return visible body text, hiding URL destinations of labeled Markdown/Slack links."""
    converted = markdown_to_mrkdwn(body)
    fenced = _scan_fenced_blocks(converted)
    parts: list[str] = []
    cursor = 0
    for start, end, _ol, _cf, _cls in fenced + [(len(converted), len(converted), "", "", len(converted))]:
        if start > cursor:
            seg = converted[cursor:start]
            pos = 0
            for t_start, t_end in _scan_inline_protected(seg):
                parts.append(seg[pos:t_start])
                tok = seg[t_start:t_end]
                parts.append(tok if tok.startswith("`") else _LABELED_SLACK_LINK.sub(r"\1", tok))
                pos = t_end
            parts.append(seg[pos:])
        parts.append(converted[start:end])
        cursor = end
    return "".join(parts)


def _escape_triple_ticks(text: str) -> str:
    if "```" not in text:
        return text
    return _TRIPLE_TICK_RUN.sub(lambda m: "\u200b".join(m.group(0)), text)


def _normalize_fenced_block(
    raw: str,
    open_line: str,
    close_line_start: int,
    block_start: int,
) -> str:
    open_body = open_line.rstrip("\r\n")
    match = _FENCE_OPEN.match(open_body)
    if not match:
        return raw
    fence = match.group(3)
    raw_open_len = min(len(open_line), len(raw))
    rel_close = close_line_start - block_start
    closed = 0 <= rel_close < len(raw)
    inner = raw[raw_open_len:rel_close] if closed else raw[raw_open_len:]
    escaped_inner = _escape_triple_ticks(inner)
    if fence[0] == "`" and len(fence) == 3:
        if escaped_inner == inner:
            return raw
        suffix = raw[rel_close:] if closed else ""
        return f"{raw[:raw_open_len]}{escaped_inner}{suffix}"
    open_nl = open_line[len(open_body):]
    if not escaped_inner:
        return "```\n```"
    if closed:
        return f"```{open_nl}{escaped_inner}```"
    sep = "" if escaped_inner.endswith("\n") else (open_nl or "\n")
    return f"```{open_nl}{escaped_inner}{sep}```"


def _normalize_inline_code(raw: str) -> str:
    open_len = 0
    while open_len < len(raw) and raw[open_len] == "`":
        open_len += 1
    if open_len <= 1 or len(raw) < 2 * open_len:
        return raw
    inner = raw[open_len:-open_len]
    if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip(" "):
        inner = inner[1:-1]
    if "`" not in inner:
        return f"`{inner}`"
    inner = _escape_triple_ticks(inner)
    if inner.startswith("`") or inner.endswith("`"):
        inner = f" {inner} "
    return f"```{inner}```"


def markdown_to_mrkdwn(text: str) -> str:
    """Convert standard Markdown to Slack mrkdwn while preserving code and Slack tokens."""
    if not text:
        return text
    saved: list[str] = []

    def stash(token: str) -> str:
        idx = len(saved)
        saved.append(token)
        return f"\x00FORGE_TK_{idx}\x00"

    def stash_spans(segment: str, spans: list[tuple[int, int]]) -> str:
        if not spans:
            return segment
        out: list[str] = []
        cursor = 0
        for start, end in spans:
            out.append(segment[cursor:start])
            token = segment[start:end]
            if token.startswith("`"):
                token = _normalize_inline_code(token)
            out.append(stash(token))
            cursor = end
        out.append(segment[cursor:])
        return "".join(out)

    def heading_to_bold(match: re.Match[str]) -> str:
        inner = _MD_BOLD.sub(r"\1", match.group(1)).strip()
        if not inner:
            return match.group(0)
        if inner.startswith("*") and inner.endswith("*") and len(inner) > 2 and "*" not in inner[1:-1]:
            return inner
        return f"*{inner}*"

    fenced = _scan_fenced_blocks(text)
    parts: list[str] = []
    cursor = 0
    for start, end, open_line, _close_fence, close_line_start in fenced:
        gap = text[cursor:start]
        if gap:
            parts.append(stash_spans(gap, _scan_inline_protected(gap)))
        parts.append(
            stash(_normalize_fenced_block(text[start:end], open_line, close_line_start, start))
        )
        cursor = end
    tail = text[cursor:]
    if tail:
        parts.append(stash_spans(tail, _scan_inline_protected(tail)))

    converted = "".join(parts)
    converted = _convert_md_links(converted)
    converted = _MD_HEADING.sub(heading_to_bold, converted)
    converted = _MD_BOLD.sub(r"*\1*", converted)
    converted = _MD_BULLET.sub(r"\1• ", converted)
    if saved:
        converted = _PLACEHOLDER.sub(lambda m: saved[int(m.group(1))], converted)
    return converted


def _find_safe_cut(
    text: str,
    limit: int,
    protected: list[tuple[int, int]],
) -> tuple[int, int]:
    text_len = len(text)
    for sep in ("\n\n", "\n", " "):
        sep_len = len(sep)
        search_end = min(limit + sep_len, text_len)
        while search_end > 0:
            pos = text.rfind(sep, 0, search_end)
            if pos <= 0:
                break
            blocking = [
                start for start, end in protected
                if start < pos < end or start < pos + sep_len < end
            ]
            if not blocking:
                return pos, sep_len
            search_end = min(blocking)
    return -1, 0


def _split_inline_code_chunk(
    remaining: str,
    limit: int,
    span_end: int,
) -> tuple[str, str]:
    tick_len = 0
    while tick_len < span_end and remaining[tick_len] == "`":
        tick_len += 1
    delim = remaining[:tick_len]
    inner_start = tick_len
    inner_end = span_end - tick_len
    max_inner_end = limit - tick_len
    if max_inner_end <= inner_start or tick_len == 0:
        return remaining[:limit], remaining[limit:]
    search_limit = min(max_inner_end + 1, inner_end)
    for sep in ("\n", " "):
        pos = remaining.rfind(sep, inner_start, search_limit)
        while pos > inner_start:
            if pos + 1 < inner_end and (
                tick_len == 1
                or (remaining[pos - 1] != "`" and remaining[pos + 1] != "`")
            ):
                return f"{remaining[:pos]}{delim}", f"{delim}{remaining[pos + 1:]}"
            pos = remaining.rfind(sep, inner_start, pos)
    cut = max_inner_end
    if tick_len > 1:
        while cut > inner_start and (remaining[cut - 1] == "`" or remaining[cut] == "`"):
            cut -= 1
        if cut <= inner_start:
            cut = max_inner_end
    return f"{remaining[:cut]}{delim}", f"{delim}{remaining[cut:]}"


def _split_fenced_chunk(
    remaining: str,
    limit: int,
    f_start: int,
    open_line: str,
    close_fence: str,
    close_line_start: int,
) -> tuple[str, str]:
    inner_start = f_start + len(open_line)
    close_suffix = f"\n{close_fence}"
    max_inner_end = limit - len(close_suffix)
    if max_inner_end <= inner_start:
        if f_start > 0:
            cut_before = f_start
            while cut_before > 0 and remaining[cut_before - 1] in "\r\n":
                cut_before -= 1
            if cut_before > 0:
                return remaining[:cut_before], remaining[f_start:]
        return remaining[:limit], remaining[limit:]

    search_limit = min(max_inner_end + 1, close_line_start)
    pos = remaining.rfind("\n", inner_start, search_limit)
    if pos != -1 and pos + 1 < close_line_start:
        return f"{remaining[:pos]}{close_suffix}", f"{open_line}{remaining[pos + 1:]}"

    cut = min(max_inner_end, close_line_start - 1) if close_line_start > inner_start else max_inner_end
    if cut <= inner_start:
        cut = max_inner_end
    return f"{remaining[:cut]}{close_suffix}", f"{open_line}{remaining[cut:]}"


def _split_section_text(text: str, limit: int = _MAX_SECTION_TEXT) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        fenced = _scan_fenced_blocks(remaining)
        inside_fence = next(
            (block for block in fenced if block[0] < limit < block[1]),
            None,
        )
        if inside_fence is not None:
            f_start, f_end, open_line, close_fence, close_line_start = inside_fence
            if f_start > 0 and (f_end - f_start <= limit or f_start > limit // 2):
                cut_before = next_start = f_start
                if remaining[cut_before - 1] not in "\r\n":
                    line_start = remaining.rfind("\n", 0, cut_before)
                    if line_start != -1:
                        cut_before = next_start = line_start + 1
                while cut_before > 0 and remaining[cut_before - 1] in "\r\n":
                    cut_before -= 1
                if cut_before > 0:
                    chunks.append(remaining[:cut_before])
                    remaining = remaining[next_start:]
                    continue
            chunk, remaining = _split_fenced_chunk(
                remaining, limit, f_start, open_line, close_fence, close_line_start,
            )
            chunks.append(chunk)
            continue

        protected: list[tuple[int, int]] = []
        cursor = 0
        for f_start, f_end, _ol, _cf, _cls in fenced:
            if f_start > limit:
                break
            gap = remaining[cursor:f_start]
            if gap:
                protected.extend((cursor + s, cursor + e) for s, e in _scan_split_protected(gap))
            protected.append((f_start, f_end))
            cursor = f_end
        if cursor <= limit:
            tail = remaining[cursor:]
            if tail:
                protected.extend((cursor + s, cursor + e) for s, e in _scan_split_protected(tail))

        cut, sep_len = _find_safe_cut(remaining, limit, protected)
        if cut <= 0:
            crossing = next(
                (span for span in protected if span[0] <= limit < span[1]),
                None,
            )
            if crossing is not None:
                c_start, c_end = crossing
                if c_start > 0:
                    chunks.append(remaining[:c_start])
                    remaining = remaining[c_start:]
                    continue
                if remaining.startswith("`"):
                    chunk, remaining = _split_inline_code_chunk(remaining, limit, c_end)
                    chunks.append(chunk)
                    continue
            chunks.append(remaining[:limit])
            remaining = remaining[limit:]
        else:
            chunks.append(remaining[:cut])
            remaining = remaining[cut + sep_len:]
    if remaining:
        chunks.append(remaining)
    return chunks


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
    converted_body = markdown_to_mrkdwn(body)
    section_text = f"{lead}\n{converted_body}" if converted_body else lead
    blocks: list[dict[str, Any]] = [
        {"type": "section", "text": {"type": "mrkdwn", "text": chunk}}
        for chunk in _split_section_text(section_text)
    ]
    if isinstance(meta, str) and meta.strip():
        blocks.append({
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": meta.strip()}],
        })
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
    blocks.append(context_block)
    return blocks


def format_claim_text(item: str, branch: str = "", starter: str | None = None) -> str:
    if starter:
        return f"{starter} claimed {item}."
    return f"Claimed {item}."

USER_ID_PATTERN = re.compile(r"^[UW][A-Za-z0-9]+$")
_TOKEN_REDACT_PATTERN = re.compile(r"\b(?:xapp|xoxb)-[A-Za-z0-9._-]+")


def repo_slack_config(project_path: Path) -> dict:
    """Read and validate the optional non-secret [slack] section from a repo's forge.toml."""
    path = project_path / "forge.toml"
    if not path.is_file():
        return {}
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeError):
        raise ValueError(f"Fix the TOML syntax in {path}.") from None
    secret_path = forge_settings._find_slack_secret_key(raw)
    if secret_path is not None:
        raise ValueError(
            f"Refusing {secret_path} in {path}: keep Slack tokens in private 0600 ~/.config/forge/slack.toml."
        )
    table = raw.get("slack")
    if table is None:
        return {}
    problem = forge_settings._slack_problem(table)
    if problem:
        raise ValueError(f"Invalid [slack] in {path}: {problem}.")
    return dict(table)


def _merge_people(
    repo_people: dict[str, str] | None,
    private_people: dict[str, str] | None,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    lower_to_key: dict[str, str] = {}
    for source in (repo_people or {}, private_people or {}):
        for person_name, uid in source.items():
            prev_key = lower_to_key.get(person_name.lower())
            if prev_key is not None and prev_key != person_name:
                del merged[prev_key]
            merged[person_name] = uid
            lower_to_key[person_name.lower()] = person_name
    return merged


def config(directory: Path) -> dict:
    path = directory / "slack.toml"
    if slack_platform.lstat_if_exists(directory) is None:
        raise ValueError(
            f"Slack configuration not found at {path}. Run `forge-slack setup` to configure it."
        )
    if os.name == "nt":
        slack_platform.verify_windows_dir(directory)
    if slack_platform.lstat_if_exists(path) is None:
        raise ValueError(
            f"Slack configuration not found at {path}. Run `forge-slack setup` to configure it."
        )
    with slack_platform.open_private_read(path, binary=True) as stream:
        try:
            data = tomllib.load(stream)
        except (tomllib.TOMLDecodeError, UnicodeError):
            raise ValueError("Fix the TOML syntax in slack.toml.") from None
    for key, prefix in (("app_token", "xapp-"), ("bot_token", "xoxb-"),
                        ("team_id", "T"), ("user_id", ("U", "W"))):
        if not isinstance(data.get(key), str) or not data[key].startswith(prefix):
            raise ValueError(f"Set a valid {key} in slack.toml.")
    if "bot_user_id" in data:
        bot_user = data["bot_user_id"]
        if not isinstance(bot_user, str) or not bot_user.startswith(("U", "W")):
            raise ValueError("Set a valid bot_user_id in slack.toml.")
    for opt_key in ("machine", "coordinator_name"):
        if opt_key in data and not isinstance(data[opt_key], str):
            raise ValueError(f"Set {opt_key} to a string in slack.toml.")
    private_bots = data.get("bots")
    if private_bots is not None and (
            not isinstance(private_bots, dict)
            or not all(isinstance(owner, str) for owner in private_bots.values())):
        raise ValueError("Set a bot-to-user map in [bots] in slack.toml.")
    private_people = data.get("people")
    if private_people is not None:
        if not isinstance(private_people, dict):
            raise ValueError("Set [people] to a name-to-user-ID map in slack.toml.")
        seen_people: set[str] = set()
        for person_name, uid in private_people.items():
            if (not isinstance(person_name, str) or not person_name
                    or person_name.split() != [person_name] or ":" in person_name
                    or person_name.startswith("@") or person_name.lower() == "forge-all"
                    or person_name.lower() in seen_people
                    or not isinstance(uid, str) or not USER_ID_PATTERN.fullmatch(uid)):
                raise ValueError(
                    "Set [people] to unique single-word names (without ':' or whitespace) "
                    "mapped to Slack user IDs (U... or W...) in slack.toml."
                )
            seen_people.add(person_name.lower())
    projects = data.get("projects")
    if not isinstance(projects, dict) or not projects:
        raise ValueError("Set [projects] in slack.toml.")
    merged_projects: dict[str, dict] = {}
    any_repo_bots = False
    by_channel: dict[str, list[tuple[str, dict]]] = {}
    for project_path, project in projects.items():
        if not isinstance(project, dict):
            raise ValueError("Give each Slack project a channel and named sessions.")
        repo_slack = repo_slack_config(Path(project_path))
        repo_bots = repo_slack.get("bots") if isinstance(repo_slack.get("bots"), dict) else {}
        repo_people = repo_slack.get("people") if isinstance(repo_slack.get("people"), dict) else {}
        if repo_bots:
            any_repo_bots = True
        merged_project = dict(project)
        if "channel" not in merged_project and "channel" in repo_slack:
            merged_project["channel"] = repo_slack["channel"]
        if "alias" not in merged_project and "alias" in repo_slack:
            merged_project["alias"] = repo_slack["alias"]
        if "name" not in merged_project and "name" in repo_slack:
            merged_project["name"] = repo_slack["name"]
        if "deliver" not in merged_project and "deliver" in repo_slack:
            merged_project["deliver"] = repo_slack["deliver"]
        merged_project["bots"] = {**repo_bots, **(private_bots or {})}
        proj_people = _merge_people(repo_people, private_people)
        if proj_people or private_people is not None:
            merged_project["people"] = proj_people
        channel = merged_project.get("channel")
        sessions = merged_project.get("sessions")
        if (not isinstance(channel, str) or not channel
                or not isinstance(sessions, list) or not sessions
                or not all(isinstance(name, str) and name and name.split() == [name]
                           and ":" not in name for name in sessions)
                or len(set(sessions)) != len(sessions)):
            raise ValueError("Give each Slack project a channel and distinct named sessions.")
        alias = merged_project.get("alias")
        if alias is not None and (
                not isinstance(alias, str) or not alias or alias.split() != [alias]
                or ":" in alias):
            raise ValueError("Set alias to a single word without ':' in [projects] in slack.toml.")
        proj_name = merged_project.get("name")
        if proj_name is not None and (
                not isinstance(proj_name, str) or not proj_name.strip()
                or "\n" in proj_name or "\r" in proj_name):
            raise ValueError("Set name to a non-empty single-line string in [projects] in slack.toml.")
        deliver = merged_project.get("deliver")
        if deliver is not None and (not isinstance(deliver, str) or deliver not in ("addressed", "all")):
            raise ValueError('Set deliver to "addressed" or "all" in [projects] in slack.toml.')
        names = merged_project.get("names")
        if names is not None and (
                not isinstance(names, dict)
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in names.items())):
            raise ValueError("Set [projects.<path>.names] to a session-to-name map in slack.toml.")
        is_main = merged_project.get("main", True)
        if not isinstance(is_main, bool):
            raise ValueError("Set main to true or false in [projects] in slack.toml.")
        merged_projects[project_path] = merged_project
        by_channel.setdefault(channel, []).append((project_path, merged_project))
    if private_bots is None and not any_repo_bots:
        raise ValueError("Set a bot-to-user map in [bots] in slack.toml.")
    data["bots"] = dict(private_bots) if private_bots is not None else {}
    if private_people is not None:
        data["people"] = dict(private_people)
    data["projects"] = merged_projects
    for channel, entries in by_channel.items():
        if len(entries) <= 1:
            continue
        seen_aliases: set[str] = set()
        seen_sessions: set[str] = set()
        token_targets: dict[str, tuple[str, str]] = {}
        main_count = 0
        for project_path, project in entries:
            alias = project.get("alias")
            sessions = project["sessions"]
            if not alias:
                raise ValueError(
                    f"Projects sharing Slack channel {channel} must each set a distinct alias "
                    "in slack.toml (pass --alias in forge-slack setup)."
                )
            if alias in seen_aliases:
                raise ValueError(
                    f"Duplicate alias '{alias}' on shared Slack channel {channel}; "
                    "give each project on that channel a distinct alias in slack.toml."
                )
            seen_aliases.add(alias)
            if project.get("main", True):
                main_count += 1
            for sess_name in sessions:
                if sess_name in seen_sessions:
                    raise ValueError(
                        f"Duplicate session '{sess_name}' on shared Slack channel {channel}; "
                        "give each project on that channel distinct session names in slack.toml."
                    )
                seen_sessions.add(sess_name)
                target = (project_path, sess_name)
                existing_target = token_targets.get(sess_name)
                if existing_target is not None and existing_target != target:
                    raise ValueError(
                        f"Routing token '{sess_name}' collides across aliases and sessions on "
                        f"Slack channel {channel}; give every project on that channel distinct "
                        "aliases and session names in slack.toml."
                    )
                token_targets[sess_name] = target
            alias_target = (project_path, sessions[0])
            existing_target = token_targets.get(alias)
            if existing_target is not None and existing_target != alias_target:
                raise ValueError(
                    f"Routing token '{alias}' collides across aliases and sessions on "
                    f"Slack channel {channel}; give every project on that channel distinct "
                    "aliases and session names in slack.toml."
                )
            token_targets[alias] = alias_target
        if main_count > 1:
            raise ValueError(
                f"Multiple projects on shared Slack channel {channel} have main = true; "
                "set main = false (or pass --secondary) on secondary projects in slack.toml."
            )
    return data


def channel_routing(data: dict) -> tuple[
    dict[str, list[str]],
    dict[str, dict[str, str]],
    dict[str, str | None],
    dict[tuple[str, str], str],
]:
    """Build per-channel session lists, token-to-session maps, main sessions, and checkout owners."""
    all_sessions: dict[str, list[str]] = {}
    token_to_session: dict[str, dict[str, str]] = {}
    main_session: dict[str, str | None] = {}
    session_checkouts: dict[tuple[str, str], str] = {}
    for project_path, project in data["projects"].items():
        channel = project["channel"]
        sessions = project["sessions"]
        all_sessions.setdefault(channel, []).extend(sessions)
        tokens = token_to_session.setdefault(channel, {})
        for sess_name in sessions:
            tokens[sess_name] = sess_name
            session_checkouts[(channel, sess_name)] = project_path
        alias = project.get("alias")
        if isinstance(alias, str) and alias:
            tokens.setdefault(alias, sessions[0])
        if project.get("main", True):
            main_session[channel] = sessions[0]
        else:
            main_session.setdefault(channel, None)
    return all_sessions, token_to_session, main_session, session_checkouts


def _sanitize_log_text(text: str, data: dict) -> str:
    sanitized = text
    for key in ("app_token", "bot_token"):
        secret = data.get(key)
        if isinstance(secret, str) and secret:
            sanitized = sanitized.replace(secret, "[redacted]")
    return _TOKEN_REDACT_PATTERN.sub("[redacted]", sanitized)

