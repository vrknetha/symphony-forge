"""Gain, Work and Harm: the reviewer's and reader's scores on each note, the Harm floor and the bar.

The score line is `Gain <g>, Work <w>, Harm <h>`, each 1 to 5: a review finding's body carries it
as its first line, a cold-read note as its last. A note without one has no scores: a saved review
is judged by priority and a saved read note by its label, as before scores.
"""
from __future__ import annotations

import re
from typing import Any

# Each score is one integer 1 to 5; "Harm 1.5" or "Harm 12" is no score line.
LINE = re.compile(r"^([ \t]*)Gain ([1-5]), Work ([1-5]), Harm ([1-5])(?:[ \t].*)?$", re.M)
FLOORS = ((re.compile(r"^[ \t]*Raise:[ \t]*Security\b", re.I | re.M), "security"),
          (re.compile(r"^[ \t]*Raise:[ \t]*Data loss\b", re.I | re.M), "data loss"),
          (re.compile(r"\bmigrations?\b", re.I), "migration"))
ADVISORY = re.compile(r"^[ \t]*Advisory:[ \t]*\S", re.I)
RARE = re.compile(r"^[ \t]*Case:[ \t]*rare\b", re.I | re.M)
ADDS_WORK = re.compile(r"^[ \t]*Adds work:[ \t]*\S", re.I | re.M)
ADDED_WORK_EXPLICIT = re.compile(
    r"^[ \t]*Adds work:[ \t]*(?:[^\r\n]*;[ \t]*)?"
    r"F[ \t]+([1-3])[ \t]*[x×][ \t]*H[ \t]+([1-3])[ \t]*=[ \t]*\d+(?!\.\d)\b[ \t]*;[ \t]*"
    r"2[ \t]*[x×][ \t]*C[ \t]+([1-3])[ \t]*=[ \t]*\d+(?!\.\d)\b",
    re.I | re.M,
)
ADDED_WORK_LEGACY = re.compile(
    r"^[ \t]*Adds work:[ \t]*(?:[^\r\n]*;[ \t]*)?"
    r"F[ \t]+([1-3])[ \t]*[x×][ \t]*H[ \t]+([1-3])[ \t]*=[ \t]*\d+(?!\.\d)\b[ \t]*;[ \t]*"
    r"2[ \t]*[x×][ \t]*C[ \t]*=[ \t]*(2|4|6)(?!\.\d)\b",
    re.I | re.M,
)
RARE_WORK = re.compile(r"^[ \t]*Adds work:[ \t]*(?:[^\r\n]*;[ \t]*)?F 1 x\b", re.I | re.M)
READ_REPEAT = re.compile(r"^[ \t]*(?:Blocking:[ \t]*)?(?:Not fixed|Disputed keep) \d+:", re.I)
MUST = re.compile(r"^Must:[ \t]*([^:]+):[ \t]*\S", re.I)
RARE_REASON = "Rare case outside normal use"
ADDED_WORK_REASON = "Adds work below this repo's minimum Gain "
ADDED_WORK_VALUE_REASON = "Adds work below F x H >= 2 x C bar."
ADDED_WORK_REASONS = (ADDED_WORK_REASON, ADDED_WORK_VALUE_REASON)
DECLINED = "Declined as not worth the code: "
PENDING = "Pending after merge"
HOLD = ("block", "fix now")
Scores = tuple[int, int, int]


def parse(text: str) -> Scores | None:
    """The (gain, work, harm) on a text's score line, or None when it has none in range."""
    found = LINE.search(text)
    return (int(found[2]), int(found[3]), int(found[4])) if found else None


def normalise(title: str, body: str, *, migration: bool = True) -> tuple[Scores | None, str]:
    """Apply the Harm, constitution, shadcn, module tables, database and agents floors, except to work marked Later."""
    scores = parse(body)
    if not scores or title.startswith("Later:"):
        return scores, body
    gain, work, harm = scores
    constitution = re.match(r"^(?:\d+\.[ \t]*)?(?:(?:Blocking|Advisory):[ \t]*)?Constitution: ", title.strip())
    shadcn = title.startswith("shadcn: ")
    module_tables = re.match(r"^(?:\d+\.[ \t]*)?(?:(?:Blocking|Advisory):[ \t]*)?Module tables: ", title.strip())
    database = re.match(r"^(?:\d+\.[ \t]*)?(?:(?:Blocking|Advisory):[ \t]*)?Database: ", title.strip())
    agents = re.match(r"^(?:\d+\.[ \t]*)?(?:(?:Blocking|Advisory):[ \t]*)?Agents: ", title.strip())
    if constitution or shadcn or module_tables or database or agents:
        gain, work = max(gain, 4), min(work, 2)
    floors = FLOORS if migration else FLOORS[:-1]
    why = next((name for pattern, name in floors
                if pattern.search(body if name != "migration" else f"{title}\n{body}")), "")
    line = f"Gain {gain}, Work {work}, Harm {harm}"
    if why and harm < 4:
        harm, line = 4, f"Gain {gain}, Work {work}, Harm 4 (floor: {why})"
    if constitution:
        line += " (floor: constitution)"
    if shadcn:
        line += " (floor: shadcn)"
    if module_tables:
        line += " (floor: module tables)"
    if database:
        line += " (floor: database)"
    if agents:
        line += " (floor: agents)"
    return (gain, work, harm), LINE.sub(lambda match: match[1] + line, body, count=1)


def strip(body: str) -> str:
    """A body without its score line, for names, slugs and one-line summaries."""
    return LINE.sub("", body, count=1).strip("\n")


def notes(said: str) -> str:
    """A reader's numbered notes, Harm floor applied and below-bar ones given their disposition."""
    def one(block: str) -> str:
        title, _, body = block.partition("\n")
        if not body:
            return block
        scores, body = normalise(title, body)
        note = re.sub(r"^\d+\.[ \t]+", "", f"{title}\n{body}")
        if (not READ_REPEAT.match(note) and not ADVISORY.match(note)
                and (outcome := read_bar(note, scores)) not in (None, *HOLD)):
            kept = body.rstrip("\n")
            body = f"{kept}\n   Disposition: keep - below the bar ({outcome})" + body[len(kept):]
        return f"{title}\n{body}"
    return "".join(one(block) for block in re.split(r"(?=^\d+\.[ \t])", said, flags=re.M))


def bar(scores: Scores | None) -> str | None:
    """What a scored note does: `block` and `fix now` hold the work; `follow-up` and `live with`
    don't. None for a note with no scores."""
    if not scores:
        return None
    gain, work, harm = scores
    if harm >= 4 or gain == 5:
        return "block"
    if gain == 4 or (gain == 3 and harm == 3):
        return "fix now" if work <= 2 else "follow-up"
    if gain == 3:
        return "follow-up"
    return "live with"


def added_work_value(body: str) -> tuple[int, int] | None:
    """Parsed (F * H, 2 * C) from an Adds work line, recomputed from parsed integers."""
    if explicit := ADDED_WORK_EXPLICIT.search(body):
        return int(explicit[1]) * int(explicit[2]), 2 * int(explicit[3])
    if legacy := ADDED_WORK_LEGACY.search(body):
        return int(legacy[1]) * int(legacy[2]), int(legacy[3])
    return None


def floored(finding: dict[str, Any], *, migration: bool = False) -> bool:
    """Whether a finding carries a Security, Data loss, Migration or score-line floor."""
    title = finding.get("title", "")
    body = finding.get("body", "")
    line = LINE.search(body)
    return bool(
        any(pattern.search(body) for pattern, _ in FLOORS[:2])
        or finding.get("migration_floor")
        or (line and "(floor:" in line[0])
        or (migration and FLOORS[2][0].search(f"{title}\n{body}"))
    )


def below_added_work_minimum(finding: dict[str, Any], minimum: int) -> bool:
    """Only an unfloored fix-now finding marked as added work can use the repo's minimum."""
    scores, body = normalise(finding["title"], finding["body"], migration=False)
    line = LINE.search(body)
    return bool(scores and scores[0] < minimum and bar(scores) == "fix now"
                and ADDS_WORK.search(body) and line and "(floor:" not in line[0])


def below_added_work_value(finding: dict[str, Any], *, migration: bool = False) -> bool:
    """Only an unfloored fix-now Adds work finding with F x H < 2 x C becomes a follow-up."""
    scores, body = normalise(finding.get("title", ""), finding.get("body", ""), migration=migration)
    if not scores or bar(scores) != "fix now" or holds(finding, "P0"):
        return False
    if floored({**finding, "body": body}, migration=migration):
        return False
    value = added_work_value(body)
    return bool(value and value[0] < value[1])


def follow_up_reason(finding: dict[str, Any], *, missed: bool, approved_missed: bool, minimum: int) -> str:
    """Automatic follow-up reason for an unrequired, non-P0 finding, or empty when it holds."""
    if RARE.search(finding["body"]) and not floored(finding):
        return RARE_REASON
    if missed and not approved_missed:
        return "Not done names no owner-approved Done-when item; builder details are guidance."
    if below_added_work_minimum(finding, minimum):
        return f"{ADDED_WORK_REASON}{minimum}."
    if below_added_work_value(finding):
        return ADDED_WORK_VALUE_REASON
    return ""


def clear_dismissal(dismissal: dict[str, Any], finding: dict[str, Any]) -> bool:
    """Whether bound_review should clear an earlier carried or known dismissal for a finding."""
    because = dismissal["because"]
    if (dismissal.get("accepted")
            or (because.startswith(("known: Split into", "accepted by the owner:"))
                and finding.get("priority") != "P0")):
        return False
    if dismissal.get("carried") and holds(finding, "P0") and because.startswith((
            "known:", "fixed:", "accepted by the owner:")):
        return True
    if not because.startswith("known:") or because.startswith("known: Split into"):
        return False
    return bool(
        finding.get("required_done_when")
        or (because == f"known: {RARE_REASON}" and floored(finding))
        or (because.startswith(tuple(f"known: {prefix}" for prefix in ADDED_WORK_REASONS))
            and not finding.get("follow_up"))
    )


def who(_rows: list[tuple[int, str, Scores | None]], ask: str) -> str:
    """The owner decides a stopped loop, whatever the scores."""
    return ask


WORDS = {"block": "fix now", "fix now": "fix this round", "follow-up": "follow-up fix", "live with": "live with"}


def table(rows: list[tuple[int, str, Scores | None]]) -> list[str]:
    """The open notes as a stop question lists them, each row (number, problem, scores): one table
    ranked by the bar, then Harm and Gain high first, then Work low first; bullets when any is unscored."""
    if not rows or any(scores is None for *_, scores in rows):
        return [f"- {problem}" for _, problem, _ in rows]
    order = list(WORDS)
    ranked = sorted(rows, key=lambda row: (order.index(bar(row[2])), -row[2][2], -row[2][0], row[2][1]))
    return ["| # | Problem, for whom | Gain | Work | Harm | Proposed |", "|---|---|---|---|---|---|",
            *(f"| {number} | {problem.replace('|', '/')} | {gain} | {work} | {harm} | {WORDS[bar((gain, work, harm))]} |"
              for number, problem, (gain, work, harm) in ranked)]


def of(finding: dict[str, Any]) -> Scores | None:
    return (finding["gain"], finding["work"], finding["harm"]) if "harm" in finding else None


def split(finding: dict[str, Any]) -> bool:
    return str(finding.get("follow_up", "")).startswith("Split into")


def holds(finding: dict[str, Any], level: str | None = "P1") -> bool:
    """P0 always holds; other findings use the bar, or priority when unscored."""
    if split(finding):
        return False
    if finding.get("priority") == "P0":
        return True
    if finding.get("follow_up") or (RARE.search(finding.get("body", "")) and not floored(finding)):
        return False
    outcome = bar(of(finding))
    if outcome is None:
        return finding.get("priority") in (("P0",) if level == "P0" else ("P0", "P1"))
    return outcome == "block" if level == "P0" else outcome in HOLD


def priority(finding: dict[str, Any]) -> str:
    """Treat score-based blockers as P0 for review history and stop rules."""
    return "P0" if holds(finding, "P0") else finding["priority"]


def severity(finding: dict[str, Any]) -> str:
    """The severity reported by the reviewer."""
    return finding["priority"]


def read_bar(note: str, scores: Scores | None) -> str | None:
    """Apply the plan-only exceptions to the shared score bar."""
    if not scores or scores[2] < 4:
        if RARE.search(note) or RARE_WORK.search(note):
            return "follow-up"
        if scores and scores[0] == scores[2] == 3:
            return "follow-up"
    return bar(scores)


def note_holds(note: str, round_number: int = 1) -> bool:
    """A read note is evaluated in the round that raised it."""
    if ADVISORY.match(note):
        return False
    scores = parse(note)
    if round_number >= 2:
        return bool(READ_REPEAT.match(note) or (scores and scores[2] >= 4))
    return read_bar(note, scores) in (None, *HOLD)


def identity(file: Any, title: Any) -> tuple[str, str]:
    title = " ".join(str(title).split()).casefold()
    return " ".join(str(file).split()).casefold(), re.sub(r"^(?:(?:\[p[0-3]\]|not fixed:)\s*)+", "", title)


ROUND_LIMIT_FOLLOW_UP = "Named follow-up at the round limit"


def pending(finding: dict[str, Any]) -> bool:
    """Whether a finding is a post-merge check that never blocks."""
    return finding.get("follow_up") == PENDING


def open_findings(result: dict[str, Any]) -> list[dict[str, Any]]:
    dismissed = {d.get("finding") for d in result.get("dismissals", []) if isinstance(d, dict)}
    return [f for n, f in enumerate(result.get("findings", []), 1) if n not in dismissed and not pending(f)]


def remember(known: list[dict[str, Any]], result: dict[str, Any], round_number: int,
             areas: dict[tuple[str, str], str], *, repaired: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Add a round to the known findings, never removed; only open or owner-accepted entries change."""
    because = {d["finding"]: d["because"] for d in result.get("dismissals", [])}
    accepted = {d["finding"] for d in result.get("dismissals", []) if d.get("accepted")}
    by = {identity(e["file"], e["title"]): e for e in known}
    raised = set()
    for n, f in enumerate(result.get("findings", []), 1):
        if pending(f):
            continue
        raised.add(key := identity(f["file"], f["title"]))
        reason = because.get(n, f.get("follow_up", ""))
        outcome = ("follow-up" if n in accepted else
                   "lived with" if reason.startswith(("settled area", "known:")) else "accepted" if n in because
                   else "open" if not split(f) and (f.get("required_done_when") or holds(f, result.get("blocking_level")))
                   else "follow-up" if f.get("follow_up") or RARE.search(f.get("body", ""))
                   or bar(of(f)) == "follow-up" else "lived with")
        if key not in by:
            known.append(by.setdefault(key, {
                "title": f["title"], "file": f["file"], "line": f["line"], "gain": f.get("gain"),
                "work": f.get("work"), "harm": f.get("harm"), "outcome": outcome, "reason": reason,
                "round": round_number, "area": areas.get(key, f["file"]), "security": bool(FLOORS[0][0].search(f["body"]))}))
        elif (by[key]["outcome"] == "open" or by[key]["reason"].startswith(ADDED_WORK_REASONS)
              or (by[key]["reason"] in (RARE_REASON, f"known: {RARE_REASON}") and floored(f))
              or any(d.get("accepted") and d["finding"] == n for d in result["dismissals"])):
            by[key].update(outcome=outcome, reason=reason)
    # A repair review rechecks its previous open findings. Other known entries
    # were outside that review, so their absence says nothing about a repair.
    checked = {identity(f["file"], f["title"]) for f in open_findings(repaired or {})}
    for key, entry in by.items():
        if entry["outcome"] == "open" and key in checked and key not in raised:
            entry["outcome"] = f"fixed in round {round_number}"
    return known


def event_findings(result: dict[str, Any], blocking_numbers: set[int]) -> list[dict[str, Any]]:
    """Serialize findings with their scores and final dispositions for review events."""
    dismissals = {d["finding"]: d for d in result.get("dismissals", [])
                  if isinstance(d, dict) and "finding" in d}
    rows = []
    for n, f in enumerate(result.get("findings", []), 1):
        dismissal = dismissals.get(n)
        scores = of(f)
        disposition = (
            "pending" if pending(f) else
            "split" if split(f) else
            "accepted" if dismissal and dismissal.get("accepted") else
            "dismissed" if dismissal else
            "blocked" if n in blocking_numbers else
            "follow_up" if f.get("follow_up") or RARE.search(f.get("body", "")) or bar(scores) == "follow-up" else
            "lived_with"
        )
        rows.append({
            "title": f["title"], "priority": f["priority"], "file": f["file"],
            **({"gain": scores[0], "work": scores[1], "harm": scores[2]} if scores else {}),
            "disposition": disposition,
            **({"follow_up_reason": f["follow_up"]} if f.get("follow_up") else {}),
        })
    return rows


def review_event(result: dict[str, Any], blocking_numbers: set[int],
                 *, deferred: tuple[int | None, dict[str, Any]] | None = None) -> tuple[str, dict[str, Any]]:
    """Build the event name and fields for a finalized review result or disposition update."""
    fields: dict[str, Any] = {
        "commit": result.get("commit"),
        "outcome": "blocked" if blocking_numbers else "clean",
        "findings": event_findings(result, blocking_numbers),
    }
    if deferred is not None:
        return "review result", {"id": result["id"], "review_round": deferred[0], **fields, **deferred[1]}
    return "review disposition", {"review_id": result.get("id"), **fields}
