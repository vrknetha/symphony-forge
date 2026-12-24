"""Post project updates, threaded replies and confirmed Git claim notices to Slack."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import http.client
import json
import logging
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit

from forge.git import item_records as git_item_records, transport
from forge.state import Refused, item_records as state_item_records, slack_format, slack_inbox, slack_platform
from forge.workflows import run_records

ADDRESS = re.compile(r"^(?:forge-all|<@[UW][A-Za-z0-9]+>(?:[ \t]+[^\s:]+:)?)$")
_NAME_ADDRESS = re.compile(r"^@?([^\s:]+)(?: ([^\s:]+):)?$")
_TARGET_ADDRESS = re.compile(r"^<@([UW][A-Za-z0-9]+)>(?: ([^\s:]+):)?$")


def _validate_single_address(
    raw: str,
    people: Mapping[str, str] | None = None,
) -> str:
    address = re.sub(r"[ \t]+", " ", raw.strip())
    if ADDRESS.fullmatch(address):
        return address
    if not address.startswith("<@"):
        match = _NAME_ADDRESS.fullmatch(address)
        if match:
            raw_name, session = match.groups()
            lookup = {
                key.lower(): uid
                for key, uid in (people or {}).items()
                if isinstance(key, str) and isinstance(uid, str)
            }
            uid = lookup.get(raw_name.lower())
            if uid is not None:
                return f"<@{uid}> {session}:" if session else f"<@{uid}>"
            if people:
                configured = ", ".join(sorted(str(key) for key in people))
                raise ValueError(
                    f"Unknown Slack person '{raw_name}'. Configured [people]: {configured}. "
                    "Use one of those names, <@USER_ID>, <@USER_ID> <session>:, or forge-all."
                )
            raise ValueError(
                f"Unknown Slack person '{raw_name}'. Add names under [people] in slack.toml, "
                "or use <@USER_ID>, <@USER_ID> <session>:, or forge-all."
            )
    raise ValueError(
        "Address Slack sends with <@USER_ID>, <@USER_ID> <session>:, "
        "a configured [people] name, or forge-all."
    )


def _validate_address(
    to: str | Sequence[str] | None,
    people: Mapping[str, str] | None = None,
) -> str | None:
    if to is None:
        return None
    raw_items = [to] if isinstance(to, str) else list(to)
    if not raw_items:
        return None
    parts: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            raise ValueError(
                "Address Slack sends with <@USER_ID>, <@USER_ID> <session>:, "
                "a configured [people] name, or forge-all."
            )
        for piece in item.split(","):
            if not piece.strip():
                raise ValueError(
                    "Address Slack sends with <@USER_ID>, <@USER_ID> <session>:, "
                    "a configured [people] name, or forge-all."
                )
            parts.append(piece)
    resolved: list[str] = []
    seen: set[str] = set()
    for part in parts:
        addr = _validate_single_address(part, people)
        if addr not in seen:
            seen.add(addr)
            resolved.append(addr)
    if "forge-all" in seen and len(resolved) > 1:
        raise ValueError(
            "Use forge-all by itself rather than combining it with other --to recipients."
        )
    return " ".join(resolved)


def _resolve_send_kind(kind: str | None, text: str) -> tuple[str, str]:
    if kind is not None:
        return slack_format.normalize_kind(kind), text
    default_kind = slack_format.normalize_kind(None)
    parsed, stripped = slack_format.parse_kind(text, default=default_kind)
    if parsed == "ask":
        return parsed, stripped if stripped.strip() else text
    return default_kind, text


def format_send(
    user_id: str,
    session: str,
    text: str,
    *,
    to: str | Sequence[str] | None = None,
    kind: str | None = None,
    people: Mapping[str, str] | None = None,
) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Provide a non-empty message to send.")
    address = _validate_address(to, people)
    normalized_kind, message_text = _resolve_send_kind(kind, text)
    return slack_format.format_envelope(
        user_id, session, message_text, kind=normalized_kind, address=address,
    )


CHANNEL_ERRORS = frozenset({"channel_not_found", "not_in_channel", "is_archived"})
AUTH_ERRORS = frozenset({"invalid_auth", "not_authed", "token_revoked", "account_inactive", "missing_scope"})


def _rejection_message(code: Any) -> str:
    detail = f" ({code})" if isinstance(code, str) and code else ""
    if isinstance(code, str) and code in CHANNEL_ERRORS:
        action = "Check the configured channel in slack.toml and invite your Slack app to that channel, then retry."
    elif isinstance(code, str) and code in AUTH_ERRORS:
        action = "Check bot_token and chat:write permissions in slack.toml, then retry."
    else:
        action = "Check your Slack app, channel invite, and slack.toml settings, then retry."
    return f"Slack rejected the post{detail}. {action}"


REACTION_TIMEOUT = 3
_DISCOVERY_MAX_PAGES = 20
_VALID_PERSON_ID = re.compile(r"^[UW][A-Za-z0-9]+$")


def _scope_tip(channel: str, needed: Any = None) -> str:
    read_scope = "groups:read" if channel.startswith("G") else "channels:read"
    detail = f" ({needed})" if isinstance(needed, str) and needed else ""
    return (
        f"Tip: Slack app is missing scope{detail}; add {read_scope} and users:read "
        "(or groups:read for private channels) in Slack app settings and reinstall "
        "to auto-discover channel members."
    )


def _valid_person_name(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lstrip("@")
    if not cleaned or cleaned.split() != [cleaned] or ":" in cleaned or cleaned.lower() == "forge-all":
        return None
    return cleaned


def _candidate_person_names(user: Mapping[str, Any]) -> list[str]:
    profile = user.get("profile") if isinstance(user.get("profile"), Mapping) else {}
    candidates: list[str] = []
    seen: set[str] = set()

    def add(raw: Any) -> None:
        cleaned = _valid_person_name(raw)
        if cleaned is not None and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            candidates.append(cleaned)

    display = profile.get("display_name")
    add(display)
    add(profile.get("first_name"))
    for full in (display, profile.get("real_name"), user.get("real_name")):
        if isinstance(full, str) and full.strip():
            add(full.strip().split()[0])
    add(user.get("name"))
    return candidates


def merge_discovered_people(
    explicit: Mapping[str, str] | None,
    discovered: Mapping[str, str] | None,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    seen_lower: set[str] = set()
    for name, uid in (explicit or {}).items():
        if isinstance(name, str) and isinstance(uid, str):
            merged[name] = uid
            seen_lower.add(name.lower())
    for name, uid in (discovered or {}).items():
        if isinstance(name, str) and isinstance(uid, str) and name.lower() not in seen_lower:
            merged[name] = uid
            seen_lower.add(name.lower())
    return merged


def discover_channel_roster(
    client: Any,
    channel: str,
) -> tuple[dict[str, str], list[dict[str, str]], str | None]:
    """Discover channel human members (name -> U...) and bot IDs (B0...) via Slack Web API."""
    from slack_sdk.errors import SlackApiError, SlackClientError

    members_fn = getattr(client, "conversations_members", None)
    users_info_fn = getattr(client, "users_info", None)
    if not callable(members_fn) or not callable(users_info_fn):
        return {}, [], None

    member_ids: list[str] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    for _ in range(_DISCOVERY_MAX_PAGES):
        kwargs: dict[str, Any] = {"channel": channel, "limit": 200}
        if cursor:
            kwargs["cursor"] = cursor
        try:
            resp = members_fn(**kwargs)
        except SlackApiError as error:
            if _error_code(error) == "missing_scope":
                needed = error.response.get("needed") if hasattr(error.response, "get") else None
                return {}, [], _scope_tip(channel, needed)
            return {}, [], None
        except (SlackClientError, OSError, http.client.HTTPException, ValueError):
            return {}, [], None
        if not hasattr(resp, "get") or not resp.get("ok", True):
            code = resp.get("error") if hasattr(resp, "get") else None
            if code == "missing_scope":
                needed = resp.get("needed") if hasattr(resp, "get") else None
                return {}, [], _scope_tip(channel, needed)
            return {}, [], None
        raw_members = resp.get("members")
        if isinstance(raw_members, list):
            for uid in raw_members:
                if (isinstance(uid, str) and _VALID_PERSON_ID.fullmatch(uid)
                        and uid != "USLACKBOT" and uid not in member_ids):
                    member_ids.append(uid)
        meta = resp.get("response_metadata")
        next_cursor = meta.get("next_cursor") if isinstance(meta, Mapping) else None
        if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
            break
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    human_candidates: list[tuple[str, list[str]]] = []
    bots: list[dict[str, str]] = []
    seen_bots: set[str] = set()
    for uid in member_ids:
        try:
            resp = users_info_fn(user=uid)
        except SlackApiError as error:
            if _error_code(error) == "missing_scope":
                needed = error.response.get("needed") if hasattr(error.response, "get") else None
                return {}, [], _scope_tip(channel, needed)
            continue
        except (SlackClientError, OSError, http.client.HTTPException, ValueError):
            continue
        if not hasattr(resp, "get") or not resp.get("ok", True):
            code = resp.get("error") if hasattr(resp, "get") else None
            if code == "missing_scope":
                needed = resp.get("needed") if hasattr(resp, "get") else None
                return {}, [], _scope_tip(channel, needed)
            continue
        user = resp.get("user")
        if not isinstance(user, Mapping) or user.get("deleted"):
            continue
        profile = user.get("profile") if isinstance(user.get("profile"), Mapping) else {}
        if user.get("is_bot"):
            bid = profile.get("bot_id") or user.get("bot_id")
            if isinstance(bid, str) and bid.startswith("B") and bid not in seen_bots:
                seen_bots.add(bid)
                bname = str(
                    profile.get("display_name") or user.get("real_name") or user.get("name") or bid
                ).strip()
                bots.append({"bot_id": bid, "user_id": uid, "name": bname or bid})
            continue
        cands = _candidate_person_names(user)
        if cands:
            human_candidates.append((uid, cands))

    first_counts: dict[str, int] = {}
    for _uid, cands in human_candidates:
        first = cands[0].lower()
        first_counts[first] = first_counts.get(first, 0) + 1

    people: dict[str, str] = {}
    used_lower: set[str] = set()
    for uid, cands in human_candidates:
        chosen: str | None = None
        for idx, cand in enumerate(cands):
            lower = cand.lower()
            if lower in used_lower:
                continue
            if idx == 0 and first_counts.get(lower, 0) > 1:
                continue
            chosen = cand
            break
        if chosen is not None:
            people[chosen] = uid
            used_lower.add(chosen.lower())
    return people, bots, None


def _web_client(bot_token: str, *, timeout: int | None = None) -> Any:
    from slack_sdk import WebClient

    sdk_log = logging.Logger("forge.slack.sdk")
    sdk_log.disabled = True
    kwargs: dict[str, Any] = {"token": bot_token, "logger": sdk_log}
    if timeout is not None:
        kwargs["timeout"] = timeout
    return WebClient(**kwargs)


def reaction_client(bot_token: str) -> Any:
    return _web_client(bot_token, timeout=REACTION_TIMEOUT)


def _error_code(error: Any) -> str | None:
    response = getattr(error, "response", None)
    code = response.get("error") if hasattr(response, "get") else None
    return code if isinstance(code, str) and code else None


def add_reaction(
    client: Any,
    channel: str,
    timestamp: str,
    name: str,
    logger: logging.Logger | None = None,
) -> bool:
    from slack_sdk.errors import SlackApiError, SlackClientError

    log = logger or logging.getLogger("forge.slack")
    try:
        response = client.reactions_add(channel=channel, timestamp=timestamp, name=name)
    except SlackApiError as error:
        code = _error_code(error)
        if code != "already_reacted":
            detail = f" ({code})" if code else ""
            log.warning("Slack reaction add (%s) failed%s.", name, detail)
        return False
    except (SlackClientError, OSError, http.client.HTTPException, ValueError):
        log.warning("Slack reaction add (%s) failed.", name)
        return False
    if hasattr(response, "get") and response.get("ok"):
        return True
    code = response.get("error") if hasattr(response, "get") else None
    if code != "already_reacted":
        detail = f" ({code})" if isinstance(code, str) and code else ""
        log.warning("Slack reaction add (%s) failed%s.", name, detail)
    return False


def _try_remove_reaction(
    client: Any,
    channel: str,
    timestamp: str,
    name: str,
    logger: logging.Logger | None = None,
) -> str:
    from slack_sdk.errors import SlackApiError, SlackClientError

    log = logger or logging.getLogger("forge.slack")
    try:
        response = client.reactions_remove(channel=channel, timestamp=timestamp, name=name)
    except SlackApiError as error:
        code = _error_code(error)
        if code == "no_reaction":
            return "absent"
        detail = f" ({code})" if code else ""
        log.warning("Slack reaction remove (%s) failed%s.", name, detail)
        return "error"
    except (SlackClientError, OSError, http.client.HTTPException, ValueError):
        log.warning("Slack reaction remove (%s) failed.", name)
        return "error"
    if hasattr(response, "get") and response.get("ok"):
        return "removed"
    code = response.get("error") if hasattr(response, "get") else None
    if code == "no_reaction":
        return "absent"
    detail = f" ({code})" if isinstance(code, str) and code else ""
    log.warning("Slack reaction remove (%s) failed%s.", name, detail)
    return "error"


def remove_reaction(
    client: Any,
    channel: str,
    timestamp: str,
    name: str,
    logger: logging.Logger | None = None,
) -> bool:
    return _try_remove_reaction(client, channel, timestamp, name, logger) == "removed"


def acknowledge_reply(
    bot_token: str,
    channel: str,
    ack_ts: str,
    logger: logging.Logger | None = None,
) -> bool:
    log = logger or logging.getLogger("forge.slack")
    client = reaction_client(bot_token)
    eyes_status = _try_remove_reaction(client, channel, ack_ts, "eyes", log)
    if eyes_status == "error":
        return False
    warning_status = _try_remove_reaction(client, channel, ack_ts, "warning", log)
    if eyes_status == "removed" or warning_status == "removed":
        return add_reaction(client, channel, ack_ts, "white_check_mark", log)
    return False


def post_message(bot_token: str, channel: str, text: str, *,
                 thread_ts: str | None = None,
                 blocks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from slack_sdk.errors import SlackApiError, SlackClientError

    client = _web_client(bot_token)
    kwargs: dict[str, Any] = {"channel": channel, "text": text}
    if thread_ts is not None:
        kwargs["thread_ts"] = thread_ts
    if blocks is not None:
        kwargs["blocks"] = blocks
    try:
        response = client.chat_postMessage(**kwargs)
    except SlackApiError as error:
        code = error.response.get("error") if hasattr(error.response, "get") else None
        raise ValueError(_rejection_message(code)) from None
    except (SlackClientError, OSError):
        raise ValueError(
            "Could not reach Slack to post the message. Check your network connection and retry."
        ) from None
    if not hasattr(response, "get") or not response.get("ok"):
        code = response.get("error") if hasattr(response, "get") else None
        raise ValueError(_rejection_message(code))
    ts = response.get("ts")
    if not isinstance(ts, str) or not ts:
        raise ValueError("Slack did not confirm the post timestamp. Check the Slack channel before retrying.")
    return {"ok": True, "channel": channel, "ts": ts, "thread_ts": thread_ts or ts}


def _clean_optional(value: str | None, flag: str, label: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Pass a non-empty {label} for {flag}.")
    return cleaned


def _project_bots(data: dict[str, Any], project: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(project, dict) and isinstance(project.get("bots"), dict):
        return project["bots"]
    return data.get("bots") if isinstance(data.get("bots"), dict) else {}


def _project_people(data: dict[str, Any], project: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if isinstance(project, dict) and isinstance(project.get("people"), dict):
        return project["people"]
    return data.get("people") if isinstance(data.get("people"), dict) else None


def _resolve_person(
    data: dict[str, Any],
    *,
    project: dict[str, Any] | None = None,
    cwd: Path | None = None,
    person: str | None = None,
) -> str:
    if isinstance(person, str) and person.strip():
        return person.strip()
    people = _project_people(data, project)
    mapped = slack_format.resolve_person_name(
        {"user_id": data.get("user_id"), "people": people} if people is not None else data,
    )
    if mapped:
        return mapped
    try:
        proc = subprocess.run(
            ["git", "config", "user.name"],
            cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        )
    except OSError:
        proc = None
    if proc is not None and proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return str(data["user_id"]).strip()


def _should_track_outgoing(
    data: dict[str, Any],
    project: dict[str, Any],
    chosen_session: str,
    address: str | None,
    normalized_kind: str,
) -> bool:
    if address is None:
        return True
    if address == "forge-all":
        return False
    match = _TARGET_ADDRESS.fullmatch(address)
    if not match:
        return False
    target_id, target_token = match.groups()
    my_user = data["user_id"]
    my_bot_user = data.get("bot_user_id")
    my_targets = {my_user, my_bot_user} if isinstance(my_bot_user, str) and my_bot_user else {my_user}
    if target_id in my_targets:
        _, channel_tokens, channel_main, _ = slack_format.channel_routing(data)
        channel = project["channel"]
        if target_token is None:
            main_session = channel_main.get(channel)
            return main_session is None or main_session == chosen_session
        resolved = channel_tokens.get(channel, {}).get(target_token)
        return resolved == chosen_session
    if target_token is not None or normalized_kind == "handoff":
        return False
    other_bot_owners = {
        owner for owner in _project_bots(data, project).values()
        if isinstance(owner, str) and owner != my_user
    }
    if target_id in other_bot_owners:
        return False
    people_uids = {
        uid for uid in (_project_people(data, project) or {}).values()
        if isinstance(uid, str)
    }
    return target_id in people_uids


def _sync_thread_tracking(
    data: dict[str, Any],
    project: dict[str, Any],
    chosen_session: str,
    address: str | None,
    normalized_kind: str,
    clean_thread: str | None,
    thread_ts: str,
    item: str | None = None,
) -> None:
    directory = slack_platform.config_dir()
    if not (directory / "slack").exists():
        return
    try:
        inbox_path = slack_inbox.inbox(directory, data["user_id"])
    except (OSError, ValueError):
        return
    if address == "forge-all":
        slack_inbox.notify_thread(
            inbox_path, "mark_thread_ambiguous", project["channel"], thread_ts,
        )
    elif _should_track_outgoing(data, project, chosen_session, address, normalized_kind):
        slack_inbox.notify_thread(
            inbox_path, "track_thread", project["channel"], thread_ts,
            session=chosen_session, item=item if normalized_kind == "ask" else None,
        )
    elif clean_thread is not None:
        slack_inbox.notify_thread(
            inbox_path, "untrack_thread", project["channel"], clean_thread, session=chosen_session,
        )


def _origin_pr_url(top: Path, number: int) -> str | None:
    done = run_records.run("git", "remote", "get-url", "origin", cwd=top)
    if done.returncode != 0:
        return None
    origin = done.stdout.strip()
    if not origin or Path(origin).is_absolute():
        return None
    if "://" not in origin:
        host, colon, path = origin.partition(":")
        if not colon:
            return None
        origin = f"ssh://{host}/{path}"
    parsed = urlsplit(origin)
    if parsed.scheme not in ("https", "http", "ssh", "git"):
        return None
    host = parsed.hostname or ""
    if not host:
        return None
    parts = [part for part in parsed.path.strip("/").removesuffix(".git").split("/") if part]
    if len(parts) < 2:
        return None
    scheme = "http" if parsed.scheme == "http" else "https"
    port = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443, 22, 9418) else ""
    return f"{scheme}://{host}{port}/{'/'.join(parts)}/pull/{number}"


def _cached_pr_records(top: Path) -> list[dict[str, Any]]:
    from forge.workflows import board_facts

    records: list[dict[str, Any]] = []

    def extend_valid(rows: Any) -> None:
        if isinstance(rows, list):
            records.extend(row for row in rows if isinstance(row, dict))

    extend_valid(board_facts.cached_open_prs(top))
    cache = transport._common_path(top) / "forge" / "prs-cache.json"
    try:
        saved = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = None
    if isinstance(saved, dict):
        data = saved.get("data")
        if isinstance(data, dict):
            extend_valid(data.get("open"))
            weeks = data.get("weeks")
            if isinstance(weeks, list):
                for week in weeks:
                    if isinstance(week, dict):
                        extend_valid(week.get("prs"))
    return records


def _local_pr_link(cwd: Path | None, item: str | None) -> tuple[int, str | None] | None:
    if cwd is None or not item:
        return None
    from forge.workflows import time_records

    match = state_item_records.ITEM.fullmatch(item)
    if not match:
        return None
    try:
        top = transport.root(cwd)
    except (OSError, ValueError, Refused, subprocess.CalledProcessError):
        return None

    published_number: int | None = None
    try:
        events = time_records.read(top, "events")
    except (OSError, ValueError, Refused, subprocess.CalledProcessError):
        events = []
    for event in reversed(events):
        num = event.get("number")
        if (
            event.get("item") == item
            and event.get("event") == "pull request published"
            and isinstance(num, int)
            and not isinstance(num, bool)
            and num > 0
        ):
            published_number = num
            break

    try:
        records = _cached_pr_records(top)
    except (OSError, ValueError, Refused, subprocess.CalledProcessError):
        records = []

    if published_number is not None:
        for row in records:
            if row.get("number") == published_number and slack_format._valid_pr_url(row.get("url")):
                return published_number, str(row["url"])
        return published_number, _origin_pr_url(top, published_number)

    if match["task"]:
        branches = {f"task/{match['key']}-{match['task']}"}
    elif match["fix"]:
        branches = {f"fix/{item}", f"forge/{item}"}
    else:
        branches = {f"story/{item}"}
    try:
        state = git_item_records.read_state(item, top)
    except (OSError, ValueError, Refused):
        state = None
    if isinstance(state, dict) and isinstance(state.get("branch"), str) and state["branch"].strip():
        branches.add(state["branch"].strip())

    best_num: int | None = None
    best_url: str | None = None
    for row in records:
        if row.get("headRefName") not in branches:
            continue
        num = row.get("number")
        if not isinstance(num, int) or isinstance(num, bool) or num <= 0:
            continue
        url = str(row["url"]) if slack_format._valid_pr_url(row.get("url")) else None
        if best_num is None or num > best_num or (num == best_num and url and not best_url):
            best_num = num
            best_url = url
    if best_num is not None:
        return best_num, best_url or _origin_pr_url(top, best_num)
    return None


def _verified_unblocks(cwd: Path | None, item: str | None) -> list[str]:
    if cwd is None or not item:
        return []
    from forge.workflows import plan_records as story

    match = state_item_records.ITEM.fullmatch(item)
    if not match or not match["task"]:
        return []
    key = match["key"]
    try:
        top = transport.root(cwd)
        ref = story.landed_ref(top)
    except (OSError, ValueError, Refused, subprocess.CalledProcessError):
        return []
    if run_records.run("git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", cwd=top).returncode != 0:
        return []
    try:
        if not git_item_records.merged(ref, item, top):
            return []
        shipped_path = state_item_records.state_path(item)
        shipped_at = story.merged_at(top, ref, shipped_path)
        if not shipped_at:
            return []
        shipped_commit = transport.git(
            "log", "--first-parent", "--diff-filter=A", "-1", "--format=%H", ref, "--", shipped_path,
            cwd=top,
        ).strip()
        own_plan = story.show(top, ref, f"plans/{key}.md")
        if not own_plan:
            return []
        own_parsed = story.parse(own_plan, top=top, ref=ref, key=key)
    except (OSError, ValueError, Refused, subprocess.CalledProcessError):
        return []

    candidate_stories: list[tuple[str, list[dict[str, Any]]]] = [(key, own_parsed["tasks"])]
    ls_plans = run_records.run("git", "ls-tree", "--name-only", ref, "plans/", cwd=top)
    if ls_plans.returncode == 0:
        for entry in sorted(ls_plans.stdout.splitlines()):
            name = entry.strip().removeprefix("plans/")
            if not name.endswith(".md"):
                continue
            other_key = name.removesuffix(".md")
            if other_key == key or not story.KEY.fullmatch(other_key):
                continue
            other_text = story.show(top, ref, f"plans/{other_key}.md")
            if not other_text or key not in other_text:
                continue
            try:
                other_parsed = story.parse(other_text, top=top, ref=ref, key=other_key)
            except (OSError, ValueError, Refused, subprocess.CalledProcessError):
                continue
            candidate_stories.append((other_key, other_parsed["tasks"]))

    merged_cache: dict[str, bool] = {item: True}
    merged_at_cache: dict[str, str] = {item: shipped_at}
    commit_cache: dict[str, str] = {item: shipped_commit}

    def is_merged(target: str) -> bool:
        if target not in merged_cache:
            try:
                merged_cache[target] = git_item_records.merged(ref, target, top)
            except (OSError, ValueError, Refused, subprocess.CalledProcessError):
                merged_cache[target] = False
        return merged_cache[target]

    def merged_after_shipped(dep: str) -> bool:
        if dep == item:
            return False
        if dep not in merged_at_cache:
            try:
                dep_path = state_item_records.state_path(dep)
                merged_at_cache[dep] = story.merged_at(top, ref, dep_path)
            except (OSError, ValueError, Refused, subprocess.CalledProcessError):
                merged_at_cache[dep] = ""
        dep_at = merged_at_cache[dep]
        if not dep_at:
            return True
        if dep_at > shipped_at:
            return True
        if dep_at < shipped_at:
            return False
        if dep not in commit_cache:
            try:
                dep_path = state_item_records.state_path(dep)
                commit_cache[dep] = transport.git(
                    "log", "--first-parent", "--diff-filter=A", "-1", "--format=%H", ref, "--", dep_path,
                    cwd=top,
                ).strip()
            except (OSError, ValueError, Refused, subprocess.CalledProcessError):
                commit_cache[dep] = ""
        dep_commit = commit_cache[dep]
        if not dep_commit or not shipped_commit:
            return True
        if dep_commit == shipped_commit:
            return False
        return run_records.run(
            "git", "merge-base", "--is-ancestor", shipped_commit, dep_commit, cwd=top,
        ).returncode == 0

    unblocked: list[str] = []
    seen: set[str] = set()
    for story_key, tasks in candidate_stories:
        for row in tasks:
            downstream = f"{story_key}/{row['id']}"
            if downstream in seen:
                continue
            after = row["after"]
            if item not in after:
                continue
            if is_merged(downstream):
                continue
            if not all(is_merged(dep) for dep in after):
                continue
            if any(merged_after_shipped(dep) for dep in after):
                continue
            seen.add(downstream)
            unblocked.append(downstream)
    return unblocked


def send(data: dict[str, Any], project: dict[str, Any], text: str, *,
         to: str | Sequence[str] | None = None, session: str | None = None,
         thread_ts: str | None = None, ack_ts: str | None = None,
         kind: str | None = None, item: str | None = None,
         host: str | None = None, name: str | None = None,
         person: str | None = None, cwd: Path | None = None) -> dict[str, Any]:
    chosen_session = session or project["sessions"][0]
    if chosen_session not in project["sessions"]:
        raise ValueError("Choose a session listed for this project in slack.toml.")
    clean_thread = _clean_optional(thread_ts, "--thread", "Slack timestamp")
    clean_ack = _clean_optional(ack_ts, "--ack-ts", "Slack timestamp")
    clean_item = _clean_optional(item, "--item", "item key")
    clean_host = _clean_optional(host, "--host", "host label")
    clean_name = _clean_optional(name, "--name", "coordinator name")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Provide a non-empty message to send.")
    explicit_people = _project_people(data, project)
    discovery_client = _web_client(data["bot_token"], timeout=REACTION_TIMEOUT)
    discovered_people, _discovered_bots, scope_tip = discover_channel_roster(
        discovery_client, project["channel"],
    )
    if scope_tip:
        print(scope_tip, file=sys.stderr)
    effective_people = merge_discovered_people(explicit_people, discovered_people)
    effective_project = {**project, "people": effective_people} if effective_people else project
    address = _validate_address(to, effective_people or None)
    normalized_kind, message_text = _resolve_send_kind(kind, text)
    body = slack_format.format_envelope(
        data["user_id"], chosen_session, message_text, kind=normalized_kind, address=address,
    )
    resolved_host = clean_host if clean_host is not None else slack_format.detect_host()
    resolved_machine = slack_format.resolve_machine(data)
    resolved_name = slack_format.resolve_coordinator_name(
        data, project, chosen_session, override=clean_name,
    )
    resolved_person = _resolve_person(data, project=effective_project, cwd=cwd, person=person)
    signature = slack_format.format_signature(
        app_name=slack_format.resolve_app_name(project),
        person=resolved_person,
        session=chosen_session,
        coordinator_name=resolved_name,
        host=resolved_host,
        machine=resolved_machine,
        item=clean_item,
        body=message_text,
    )
    pr_link = _local_pr_link(cwd, clean_item) if clean_item else None
    unblocks = (
        _verified_unblocks(cwd, clean_item)
        if clean_item and normalized_kind == "shipped"
        else []
    )
    meta = slack_format.format_item_meta(
        message_text,
        pr_number=pr_link[0] if pr_link else None,
        pr_url=pr_link[1] if pr_link else None,
        unblocks=unblocks,
    )
    blocks = slack_format.format_blocks(
        message_text,
        kind=normalized_kind,
        address=address,
        signature=signature,
        meta=meta,
        sender_user=data["user_id"],
        sender_session=chosen_session,
    )
    result = post_message(
        data["bot_token"], project["channel"], body, thread_ts=clean_thread, blocks=blocks,
    )
    _sync_thread_tracking(
        data, effective_project, chosen_session, address, normalized_kind, clean_thread, result["thread_ts"],
        item=clean_item,
    )
    result["kind"] = normalized_kind
    if clean_ack is not None:
        result["ack_ts"] = clean_ack
        acknowledge_reply(data["bot_token"], project["channel"], clean_ack)
    return result


def branch_created(porcelain: str, branch: str) -> bool:
    """True when `git push --porcelain` confirmed creating refs/heads/<branch>."""
    target = f"refs/heads/{branch}"
    for line in porcelain.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0] == "*":
            dest = parts[1].partition(":")[2] or parts[1]
            if dest == target:
                return True
    return False


def _starters(top: Path, ref: str = "--all") -> dict[str, str]:
    log = transport.git(
        "log", ref, "--reverse", "--diff-filter=A", "--no-renames", "--grep=^Start ",
        "--format=%x00%an%x00", "--name-only", "--", ".factory/stories", ".factory/fixes",
        cwd=top,
    ).split("\0")[1:]
    found: dict[str, str] = {}
    for name, paths in zip(log[::2], log[1::2]):
        for rel in paths.splitlines():
            if rel.endswith(".json"):
                found.setdefault(rel, name)
    return found


def _claim_details(top: Path, branch: str) -> tuple[str, str, str | None] | None:
    if not branch.startswith("task/"):
        return None
    from forge.workflows import review_records as review

    found = review.branch_item(branch, top)
    if found is None:
        return None
    item, _ = found
    state_rel = state_item_records.state_path(item)
    starter = _starters(top, branch).get(state_rel)
    if not starter:
        tag = f"refs/tags/forge-start/{branch}"
        if run_records.run("git", "show-ref", "--verify", "--quiet", tag, cwd=top).returncode == 0:
            starter = _starters(top, tag).get(state_rel)
    notice = slack_format.format_claim_text(item, branch, starter)
    return item, notice, starter


def claim_notice(top: Path, branch: str) -> tuple[str, str] | None:
    details = _claim_details(top, branch)
    if details is None:
        return None
    item, notice, _starter = details
    return item, notice


def announce_claim(top: Path, branch: str) -> None:
    details = _claim_details(top, branch)
    if details is None:
        return
    item, notice, starter = details
    directory = slack_platform.config_dir()
    if not (directory / "slack.toml").exists():
        return
    from forge.workflows import lane_state as machine

    try:
        data = slack_format.config(directory)
        checkout = machine.main_checkout(top)
        matched = slack_platform.find_project(data["projects"], checkout)
        if matched is None:
            return
        _key, project = matched
        send(data, project, notice, kind="claimed", item=item, person=starter, cwd=top)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        manual = f"forge-slack send --kind claimed --item {transport.quote(item)} {transport.quote(notice)}"
        print(
            f"Git claimed {item} on {branch}, but Slack did not accept the claim notice ({error}). "
            f"Share it manually with: {manual}",
            file=sys.stderr,
        )


def announce_if_created(top: Path, branch: str, porcelain: str) -> None:
    if branch.startswith("task/") and branch_created(porcelain, branch):
        announce_claim(top, branch)


def publish_start(top: Path, branch: str) -> None:
    """Create the remote claim only if nobody else has made it."""
    # Keep the original commit reachable after squash merges and branch cleanup.
    tag = f"refs/tags/forge-start/{branch}"
    transport.git("update-ref", tag, "HEAD", "", cwd=top)
    pushed = transport.run("git", "push", "--no-progress", "--porcelain", "--atomic", "--set-upstream",
                           f"--force-with-lease=refs/heads/{branch}:", f"--force-with-lease={tag}:",
                           "origin", branch, tag, cwd=top)
    if pushed.returncode:
        detail = "\n".join(part for part in (pushed.stdout.strip(), pushed.stderr.strip()) if part)
        print(f"Could not push {branch} to GitHub; the work stays local.\n{detail}", file=sys.stderr)
    else:
        announce_if_created(top, branch, pushed.stdout)
