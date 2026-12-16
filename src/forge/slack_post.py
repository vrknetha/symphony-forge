"""Post project updates, threaded replies and confirmed Git claim notices to Slack."""
from __future__ import annotations

from collections.abc import Mapping
import http.client
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

from forge import slack_format

ADDRESS = re.compile(r"^(?:forge-all|<@[UW][A-Za-z0-9]+>(?:[ \t]+[^\s:]+:)?)$")
_NAME_ADDRESS = re.compile(r"^@?([^\s:]+)(?: ([^\s:]+):)?$")
_TARGET_ADDRESS = re.compile(r"^<@([UW][A-Za-z0-9]+)>(?: ([^\s:]+):)?$")


def _validate_address(
    to: str | None,
    people: Mapping[str, str] | None = None,
) -> str | None:
    if to is None:
        return None
    address = re.sub(r"[ \t]+", " ", to.strip())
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


def format_send(
    user_id: str,
    session: str,
    text: str,
    *,
    to: str | None = None,
    kind: str | None = None,
    people: Mapping[str, str] | None = None,
) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Provide a non-empty message to send.")
    address = _validate_address(to, people)
    normalized_kind = slack_format.normalize_kind(kind, addressed=address is not None)
    return slack_format.format_envelope(
        user_id, session, text, kind=normalized_kind, address=address,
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


def _resolve_person(
    data: dict[str, Any],
    *,
    cwd: Path | None = None,
    person: str | None = None,
) -> str:
    if isinstance(person, str) and person.strip():
        return person.strip()
    mapped = slack_format.resolve_person_name(data)
    if mapped:
        return mapped
    try:
        proc = subprocess.run(
            ["git", "config", "user.name"],
            cwd=cwd, capture_output=True, text=True, check=False,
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
        from forge import slack

        _, channel_tokens, channel_main, _ = slack.channel_routing(data)
        channel = project["channel"]
        if target_token is None:
            main_session = channel_main.get(channel)
            return main_session is None or main_session == chosen_session
        resolved = channel_tokens.get(channel, {}).get(target_token)
        return resolved == chosen_session
    if target_token is not None or normalized_kind == "handoff":
        return False
    other_bot_owners = {
        owner for owner in (data.get("bots") or {}).values()
        if isinstance(owner, str) and owner != my_user
    }
    if target_id in other_bot_owners:
        return False
    people_uids = {
        uid for uid in (data.get("people") or {}).values()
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
) -> None:
    if os.name != "posix":
        return
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "forge"
    if not (directory / "slack").exists():
        return
    from forge import slack_inbox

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
            inbox_path, "track_thread", project["channel"], thread_ts, session=chosen_session,
        )
    elif clean_thread is not None:
        slack_inbox.notify_thread(
            inbox_path, "untrack_thread", project["channel"], clean_thread, session=chosen_session,
        )


def send(data: dict[str, Any], project: dict[str, Any], text: str, *,
         to: str | None = None, session: str | None = None,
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
    address = _validate_address(to, data.get("people"))
    normalized_kind = slack_format.normalize_kind(kind, addressed=address is not None)
    body = slack_format.format_envelope(
        data["user_id"], chosen_session, text, kind=normalized_kind, address=address,
    )
    resolved_host = clean_host if clean_host is not None else slack_format.detect_host()
    resolved_machine = slack_format.resolve_machine(data)
    resolved_name = slack_format.resolve_coordinator_name(
        data, project, chosen_session, override=clean_name,
    )
    resolved_person = _resolve_person(data, cwd=cwd, person=person)
    signature = slack_format.format_signature(
        person=resolved_person,
        session=chosen_session,
        coordinator_name=resolved_name,
        host=resolved_host,
        machine=resolved_machine,
        item=clean_item,
    )
    blocks = slack_format.format_blocks(
        text, kind=normalized_kind, address=address, signature=signature,
    )
    result = post_message(
        data["bot_token"], project["channel"], body, thread_ts=clean_thread, blocks=blocks,
    )
    _sync_thread_tracking(
        data, project, chosen_session, address, normalized_kind, clean_thread, result["thread_ts"],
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


def _claim_details(top: Path, branch: str) -> tuple[str, str, str | None] | None:
    if not branch.startswith("task/"):
        return None
    from forge import repo, review, task

    found = review.branch_item(branch, top)
    if found is None:
        return None
    item, _ = found
    state_rel = repo.state_path(item)
    starter = task.starters(top, branch).get(state_rel)
    if not starter:
        tag = f"refs/tags/forge-start/{branch}"
        if repo.run("git", "show-ref", "--verify", "--quiet", tag, cwd=top).returncode == 0:
            starter = task.starters(top, tag).get(state_rel)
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
    if details is None or os.name != "posix":
        return
    item, notice, starter = details
    directory = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "forge"
    if not (directory / "slack.toml").exists():
        return
    from forge import machine, repo, slack

    try:
        data = slack.config(directory)
        checkout = machine.main_checkout(top)
        project = data["projects"].get(str(checkout))
        if project is None:
            return
        send(data, project, notice, kind="claimed", item=item, person=starter, cwd=top)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        manual = f"forge-slack send --kind claimed --item {repo.quote(item)} {repo.quote(notice)}"
        print(
            f"Git claimed {item} on {branch}, but Slack did not accept the claim notice ({error}). "
            f"Share it manually with: {manual}",
            file=sys.stderr,
        )


def announce_if_created(top: Path, branch: str, porcelain: str) -> None:
    if branch.startswith("task/") and branch_created(porcelain, branch):
        announce_claim(top, branch)
