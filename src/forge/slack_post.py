"""Post project updates, threaded replies and confirmed Git claim notices to Slack."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

ADDRESS = re.compile(r"^(?:forge-all|<@[UW][A-Za-z0-9]+>(?:[ \t]+[^\s:]+:)?)$")


def format_send(user_id: str, session: str, text: str, *, to: str | None = None) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Provide a non-empty message to send.")
    if to is None:
        return text
    address = re.sub(r"[ \t]+", " ", to.strip())
    if not ADDRESS.fullmatch(address):
        raise ValueError("Address Slack sends with <@USER_ID>, <@USER_ID> <session>:, or forge-all.")
    return f"{address}\nFrom {user_id} {session}\n{text}"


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


def post_message(bot_token: str, channel: str, text: str, *,
                 thread_ts: str | None = None) -> dict[str, Any]:
    from slack_sdk import WebClient
    from slack_sdk.errors import SlackApiError, SlackClientError

    sdk_log = logging.Logger("forge.slack.sdk")
    sdk_log.disabled = True
    client = WebClient(token=bot_token, logger=sdk_log)
    kwargs: dict[str, str] = {"channel": channel, "text": text}
    if thread_ts is not None:
        kwargs["thread_ts"] = thread_ts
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


def send(data: dict[str, Any], project: dict[str, Any], text: str, *,
         to: str | None = None, session: str | None = None,
         thread_ts: str | None = None) -> dict[str, Any]:
    chosen_session = session or project["sessions"][0]
    if chosen_session not in project["sessions"]:
        raise ValueError("Choose a session listed for this project in slack.toml.")
    if thread_ts is not None:
        thread_ts = thread_ts.strip()
        if not thread_ts:
            raise ValueError("Pass a non-empty Slack timestamp for --thread.")
    body = format_send(data["user_id"], chosen_session, text, to=to)
    return post_message(data["bot_token"], project["channel"], body, thread_ts=thread_ts)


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


def claim_notice(top: Path, branch: str) -> tuple[str, str] | None:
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
    notice = f"Claimed {item} on {branch} by {starter}." if starter else f"Claimed {item} on {branch}."
    return item, notice


def announce_claim(top: Path, branch: str) -> None:
    info = claim_notice(top, branch)
    if info is None or os.name != "posix":
        return
    item, notice = info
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
        post_message(data["bot_token"], project["channel"], notice)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        manual = f"forge-slack send {repo.quote(notice)}"
        print(
            f"Git claimed {item} on {branch}, but Slack did not accept the claim notice ({error}). "
            f"Share it manually with: {manual}",
            file=sys.stderr,
        )


def announce_if_created(top: Path, branch: str, porcelain: str) -> None:
    if branch.startswith("task/") and branch_created(porcelain, branch):
        announce_claim(top, branch)
