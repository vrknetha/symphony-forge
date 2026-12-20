"""Findings the builder never needs: a story task's `Not done` on builder guidance, and repeats."""
import re
from pathlib import Path
from typing import Any


def sentence(text: str) -> str:
    text = re.sub(r"^\d+[.)]\s*", "", text.replace("**", "").replace("`", "").strip())
    return " ".join(text.casefold().split()).rstrip(".").strip('"\u201c\u201d\u2018\u2019\'').rstrip(".")


def approved(top: Path, item: str, commit: str | None = None, *,
             task_info: tuple[str, dict[str, str]] | None = None) -> set[str]:
    """The task's covered, owner-approved Done-when sentences; empty for a fix."""
    from forge.workflows import read_notes
    from forge.workflows import plan_records as story

    if "/" not in item:
        return set()
    if task_info is None:
        raise ValueError("task_info is required for story task approved Done-when lookup")
    text, row = task_info
    doc = story.parse(text)
    covers = {int(n) for n in re.findall(r"\d+", row.get("covers", ""))}
    return ({sentence(doc["done"][n]) for n in covers if n in doc["done"]}
            | {f"plan check {note.number}" for note in read_notes.owed(top, item, commit) if not note.owner})


def covers(approved: str, said: str) -> bool:
    if approved.startswith("plan check "):
        return said == approved or said.startswith(approved + ":")
    return bool(approved and said.startswith(approved))


def drop(top: Path, item: str, findings: list[dict[str, Any]],
         previous: dict[str, Any] | None = None, *,
         owned: set[str] | None = None) -> list[dict[str, Any]]:
    """Drop a story task's `Not done` note on builder guidance (never a security or data-loss one)
    and exact repeats in one round, keeping the higher priority of two repeats. Mark `After merge:`
    findings as pending and carry earlier pending checks forward."""
    from forge.state import score

    if owned is None:
        owned = approved(top, item) if "/" not in item else set()
    kept = {}
    for finding in findings:
        if score.identity("", finding["title"])[1].startswith("after merge:"):
            finding = {**finding, "priority": "P2", "follow_up": score.PENDING}
        title = re.sub(r"^\[P[0-3]\]\s*", "", finding["title"].strip())
        missed = re.match(r"Not done\s*:\s*(.*)", title, re.I)
        normalized = score.identity("", title)[1]
        if normalized.startswith("not done: plan check "):
            missed = re.match(r"Not done\s*:\s*(.*)", normalized, re.I)
        said = sentence(missed[1]) if missed else ""
        if (not score.holds(finding, "P0") and "/" in item and missed and not finding.get("follow_up")
                and not any(covers(a, said) if a.startswith("plan check ") else said in a or a in said
                            for a in owned if a)
                and not any(p.search(finding["body"]) for p, _ in score.FLOORS[:2])):
            continue
        key = tuple(str(finding.get(k, "")).strip() for k in ("title", "file", "line", "body"))
        if key not in kept or finding["priority"] < kept[key]["priority"]:
            kept[key] = finding
    result = list(kept.values())
    if previous:
        seen = {score.identity(f["file"], f["title"]) for f in result}
        for old in previous.get("findings", []):
            if score.pending(old) and (key := score.identity(old["file"], old["title"])) not in seen:
                seen.add(key)
                result.append(dict(old))
    return result
