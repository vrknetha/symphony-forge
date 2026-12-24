"""Paths, reads and lifecycle timestamps for local Forge records."""
import json
import os
import re
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forge.state import Refused
from forge.state.settings import REFUSALS, refuse


def sections(text: str) -> dict[str, str]:
    """A story doc's `## ` sections by heading; "#" holds the title."""
    parts = re.split(r"^## +(.+?) *$", text, flags=re.M)
    found = {parts[i].strip(): parts[i + 1].strip() for i in range(1, len(parts), 2)}
    title = re.search(r"^# +(.+?) *$", parts[0], re.M)
    found["#"] = title[1] if title else ""
    return found


def rows(doc: dict[str, str]) -> dict[str, dict[str, str]]:
    """The Tasks table's rows by ID, each cell under its column name."""
    # ponytail: a `|` inside a cell splits it; story docs keep cells to plain words and paths.
    lines = [line.strip().strip("|") for line in doc.get("Tasks", "").splitlines()
             if line.lstrip().startswith("|")]
    if len(lines) < 2:
        return {}
    header = [cell.strip() for cell in lines[0].split("|")]
    table = (dict(zip(header, (cell.strip() for cell in line.split("|")))) for line in lines[2:])
    return {row.get("ID", "").strip("` "): row for row in table}


def roadmap(top: Path) -> list[dict[str, Any]]:
    """The items of plans/roadmap.json (each has a key), or [] when there is no roadmap yet."""
    path = top / "plans" / "roadmap.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        refuse(REFUSALS["bad_roadmap"], problem=exc)
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(
            isinstance(item, dict) and isinstance(item.get("key"), str) for item in items):
        refuse(REFUSALS["bad_roadmap"], problem="it needs an items list where every item has a key")
    return items


ITEM = re.compile(r"(?P<key>[A-Z][A-Z0-9-]*)(?:/(?P<task>[A-Z0-9][A-Z0-9-]*))?|(?P<fix>[a-z0-9][a-z0-9-]*)")


def state_path(item: str) -> str:
    """The repo-relative state file of a story (KEY), a task (KEY/TASK) or a fix (its name)."""
    match = ITEM.fullmatch(item)
    if not match:
        refuse(REFUSALS["bad_item"], item=item)
    if match["fix"]:
        return f".factory/fixes/{item}.json"
    if match["task"]:
        # Tasks sit in tasks/ so a task named STORY can't collide with story.json on a
        # case-insensitive disk (macOS, Windows).
        return f".factory/stories/{match['key']}/tasks/{match['task']}.json"
    return f".factory/stories/{item}/story.json"


def without_size_stop(data: dict[str, Any]) -> dict[str, Any]:
    """Ignore obsolete size questions without migrating saved state."""
    if (data.get("stop") or {}).get("size"):
        data = {key: value for key, value in data.items() if key != "stop"}
        if data.get("status") == "hotspot":
            data["status"] = "working"
    return data


CONFLICT_STATE = ("{path} has merge conflict markers from an unfinished merge.",
                  "git -C {worktree} merge --abort")


def has_conflict_markers(text: str) -> bool:
    """Whether a file contains Git merge conflict markers."""
    return bool(
        re.search(r"(?m)^<{7}(?: |$)", text)
        and re.search(r"(?m)^={7}$", text)
        and re.search(r"(?m)^>{7}(?: |$)", text)
    )


def is_conflict_refusal(exc: BaseException) -> bool:
    """Whether an exception is a conflicted .factory state refusal."""
    return isinstance(exc, Refused) and exc.entry is CONFLICT_STATE


def read_state(top: Path, rel: str) -> dict[str, Any] | None:
    """An item's state in this checkout, or None when Forge never started it here."""
    path = top / rel
    if not path.is_file():
        return None
    text = ""
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except FileNotFoundError:
        return None  # Merge cleanup can remove the worktree during a scan.
    except ValueError as exc:
        if has_conflict_markers(text):
            refuse(CONFLICT_STATE, path=path, worktree=shlex.quote(str(top)))
        refuse(REFUSALS["bad_state"], path=rel, problem=exc)
    if not isinstance(data, dict):
        refuse(REFUSALS["bad_state"], path=rel, problem="it is not a JSON object")
    return without_size_stop(data)


def now() -> str:
    """The current UTC time. FORGE_NOW overrides it, so tests can drive dated steps."""
    return os.environ.get("FORGE_NOW") or datetime.now(timezone.utc).isoformat()


def add_step(data: dict[str, Any], step: str) -> dict[str, Any]:
    """Add a dated step (start, review, ci-green, ready, merged) to an item's state."""
    data.setdefault("steps", []).append({"step": step, "at": now()})
    return data


def date_transitions(state: dict[str, Any], previous: dict[str, Any]) -> None:
    """Keep lifecycle instants in the committed state, independent of local logs."""
    if not previous:
        return  # Creating or moving a state file is not a worker resume or a new hold.
    stop, old = state.get("stop") or {}, previous.get("stop") or {}
    steps = state.get("steps", [])
    if stop and (not old or stop.get("at") != old.get("at")):
        stop.setdefault("at", now())
        steps.append({"step": "hold", "at": stop["at"], "round": state.get("round")})
    if stop.get("choice") and (stop.get("choice"), stop.get("reason"), stop.get("by")) != (
            old.get("choice"), old.get("reason"), old.get("by")):
        steps.append({"step": "owner decision", "at": now(), "round": state.get("round"),
                      "choice": stop["choice"], "by": stop.get("by")})
    if (isinstance(state.get("round"), int) and state["round"] != previous.get("round")
            and state.get("status") in ("working", "fixing")):
        steps.append({"step": "resume", "at": now(), "round": state.get("round")})
    if steps:
        state["steps"] = steps
