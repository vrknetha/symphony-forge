"""Stable owner action identities in the local and published item history."""

import hashlib
import re
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo


def begin(state: dict[str, Any]) -> dict[str, Any]:
    state["touch_tracking"] = True
    state["human_touches"] = 0
    return state


def capture(top: Path, item: str, state: dict[str, Any], action_id: str) -> bool:
    """Record one accepted action and carry its identity in the item's saved state."""
    complete, before = evidence(top, item, state)
    identity = hashlib.blake2s(action_id.encode(), digest_size=12).hexdigest()
    if identity in before:
        return False
    repo.record_event(top, item, "owner touch", id=identity)
    _, after = evidence(top, item, state)
    after.add(identity)
    state["touch_ids"] = sorted(after)
    old = state.get("touches", 0)
    if type(old) is int and old >= 0:
        state["touches"] = old + 1
    if complete:
        state["human_touches"] = len(after)
    return True


def evidence(top: Path, item: str, state: dict[str, Any], *,
             events: list[dict[str, Any]] | None = None) -> tuple[bool, set[str]]:
    if events is None:
        from forge.workflows import event_log
        events = event_log.read(top)
    return state.get("touch_tracking") is True, {
        *identities(state.get("touch_ids")),
        *(row["id"] for row in events if row.get("event") == "owner touch"
          and row.get("item") in (item, state.get("from_fix"))),
    }


def identities(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {identity for identity in value if isinstance(identity, str)
            and re.fullmatch(r"[0-9a-f]{24}", identity)}


def merge_status(top: Path, item: str, pr: dict[str, Any]) -> str | None:
    """Classify GitHub's confirmed merge using the actual commit, not the current account."""
    commit = pr.get("mergeCommit")
    oid = commit.get("oid") if isinstance(commit, dict) else None
    if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{40}", oid):
        return None
    message = commit.get("message")
    if not isinstance(message, str):
        shown = repo.run("git", "show", "-s", "--format=%B", oid, cwd=top)
        if shown.returncode:
            shown = repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/git/commits/{oid}",
                             "--jq", ".message", cwd=top, timeout=10)
        if shown.returncode:
            return None
        message = shown.stdout
    if not message.strip():
        return None
    if f"Forge-merged: {item}" in message.splitlines():
        return "automated"
    actor = pr.get("mergedBy")
    login = actor.get("login") if isinstance(actor, dict) else None
    if not isinstance(login, str) or not login:
        return None
    if actor.get("__typename") == "Bot" or login.endswith("[bot]"):
        return "automated"
    if actor.get("__typename", "User") == "User" and type(pr.get("number")) is int:
        return hashlib.blake2s(f"merge:{pr['number']}".encode(), digest_size=12).hexdigest()
    return None
