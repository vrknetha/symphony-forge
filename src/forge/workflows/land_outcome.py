"""Private result of one named runner child, kept beside its output log."""
from __future__ import annotations

import errno
import json
import os
from dataclasses import dataclass
from pathlib import Path

from forge.state import Refused

REQUEST = "_FORGE_LAND_RESULT"
REASONS = {
    "wait": {"checks", "dependency", "evidence", "full_run", "human", "lock", "network", "progress", "queue", "repair"},
    "owner": {"question", "refusal"},
    "merged": {"verified"},
    "cleanup": {"already_merged"},
}


@dataclass(frozen=True)
class Outcome:
    kind: str
    reason: str
    detail: str
    message: str


def requested(item: str) -> Path | None:
    if not os.environ.get("FORGE_RUNNER"):
        return None
    try:
        filename, expected = json.loads(os.environ.get(REQUEST, "[]"))
        path = Path(filename)
        if item == expected and path.is_absolute():
            return path
    except (TypeError, ValueError):
        pass
    return None


def publish(item: str, kind: str, reason: str, detail: str = "", *,
            message: str = "", code: int = 0) -> int:
    if path := requested(item):
        # The runner reads after the child exits. An interrupted write is an absent result.
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump([path.name, item, kind, reason, detail, message], output)
        except OSError:
            # Losing the result must preserve land's exit status and normal output.
            pass
    return code


def consume(log: Path, item: str) -> Outcome | None:
    path = log.with_suffix(".result")
    try:
        run, name, kind, reason, detail, message = json.loads(path.read_text(encoding="utf-8"))
        if (run == path.name and name == item
                and all(isinstance(value, str) for value in (kind, reason, detail, message))
                and reason in REASONS.get(kind, ())
                and (detail or reason not in ("dependency", "human", "repair"))
                and (message or reason not in ("evidence", "full_run", "question", "refusal"))):
            return Outcome(kind, reason, detail, message)
    except (OSError, ValueError, TypeError) as error:
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            raise
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return None


def refused(item: str, error: Refused) -> None:
    if not requested(item):
        return
    from forge.workflows import repo_runtime as repo
    from forge.workflows import refusals, runner_log as runner
    from forge.workflows import codex_records as codex
    from forge.workflows import close_remote, merge_checks

    for entry, reason in (
        (merge_checks.REFUSALS["item_locked"], "lock"),
        (codex.REFUSALS["busy"], "lock"),
        (merge_checks.REFUSALS["red_default"], "full_run"),
        (merge_checks.REFUSALS["pending"], "queue"),
        (merge_checks.REFUSALS["evidence_pending"], "evidence"),
        (merge_checks.REFUSALS["wait_ended"], "checks"),
        (merge_checks.REFUSALS["connection"], "network"),
        (repo.REFUSALS["no_github"], "network"),
        (repo.REFUSALS["land_fetch_failed"], "network"),
    ):
        if error.entry is entry:
            publish(item, "wait", reason, message=str(error))
            return
    if runner._transient(str(error)):
        publish(item, "wait", "network", message=str(error))
    elif error.entry in (close_remote.REFUSALS["question"], refusals.WORKER["question"]):
        saved = codex.record(Path.cwd(), item)
        publish(item, "owner", "question", saved.get("question_id") or "",
                message=saved.get("question") or str(error))
    else:
        publish(item, "owner", "refusal", message=str(error))
