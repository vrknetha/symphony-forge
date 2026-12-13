"""Recover local stops and publish their display record on an existing pull request."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from forge import close, repo


def classify(message: str, tree: Path) -> str:
    from forge import runner

    if (repo.git("ls-files", "-u", cwd=tree) or "conflicts in " in message
            or "Resolve the merge conflicts" in message):
        return "conflict"
    if repo.git("status", "--porcelain", cwd=tree):
        return "dirty"
    if runner._transient(message) or "Uncommitted files block the merge" in message:
        return "routine"
    if ("pins Forge " in message and "the default branch pins Forge " in message
            or "checks need a new run after merging" in message):
        return "routine"
    return "owner"


def update_branch(tree: Path, item: str, branch: str, head: str) -> None:
    """Use close's clean update before selecting the release for this checkout."""
    default = repo.default_branch(tree)
    repo.git("fetch", "-q", "origin", default, cwd=tree)
    pr = close._pull_request(tree, branch) or {}
    if repo.current_branch(tree) != branch or repo.git("rev-parse", "HEAD", cwd=tree) != head:
        raise repo.Refused("The work branch changed during recovery.", f"Run forge land {item}")
    if repo.git("status", "--porcelain", cwd=tree):
        raise repo.Refused("Uncommitted files block the merge from the default branch.",
                           f"Commit or hand back the changes, then run forge land {item}")
    trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages", "HEAD", f"origin/{default}", cwd=tree)
    if trial.returncode == 1:
        raise repo.Refused("Resolve the merge conflicts before Forge can continue.",
                           f"Merge the default branch, resolve the conflicts, then run forge land {item}")
    trial.check_returncode()
    close._merge_default(tree, item, branch, default, {**pr, "mergeStateStatus": "BEHIND"},
                         repo.config(tree), refreshed=True, publish=False)


_MARKER = re.compile(r"(?m)^<!-- forge:runner-stop (\{[^\n]*\}) -->\n")


def stop_body(body: str, stop: dict[str, Any] | None) -> str:
    def update(block: re.Match[str]) -> str:
        current = _MARKER.sub("", block[0])
        if stop is None:
            return current
        encoded = json.dumps(stop, ensure_ascii=True).replace("<", r"\u003c").replace(">", r"\u003e")
        return current.removesuffix("<!-- forge:end -->") + f"<!-- forge:runner-stop {encoded} -->\n<!-- forge:end -->"

    return re.sub(r"<!-- forge:begin -->.*?<!-- forge:end -->", update, body, count=1, flags=re.S)


def payload(record: dict[str, Any]) -> dict[str, Any]:
    payload = {key: record[key] for key in ("head", "kind", "reason", "next_step", "recipient_login")}
    if question := record.get("question"):
        # Delivery times and checkout paths belong only to the sending machine.
        text = re.sub(r"""(?<!\w)(?:[A-Za-z]:[\\/]|/|~/|\\\\)[^\s"'<>]+""",
                      "[local path]", question["text"])
        payload["question"] = {"text": text, "accepted": question["first_accepted_at"] is not None}
    return payload


def share(top: Path, item: str, record: dict[str, Any], *, clear: bool = False) -> bool:
    """An older local checkout can only clear its own published stop."""
    pr = close._pull_request(top, record["branch"])
    if not pr or pr["state"] != "OPEN":
        return False
    body = pr.get("body") or ""
    public = payload(record)
    if clear:
        if stop_body(body, public) != body:
            return False  # Another runner changed the published record.
    else:
        if pr.get("headRefOid") != record["head"]:
            return False
    updated = close._refresh_record(top, item, {}, pr, runner_stop=None if clear else public)
    return not clear and bool(_MARKER.search(updated))
