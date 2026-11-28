"""Read dispositions and carry the checks a plan assigns to its builders."""
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge import score

DISPOSITION = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\**disposition:\**[ \t]*(cut|defer|keep)\b"
                         r"[ \t:\u2014\u2013-]*([^\r\n]*)", re.I | re.M)
MUST_PROVE = re.compile(r"^must prove\b", re.I)
ASSIGNED = re.compile(r"^must prove(?: (after merge))? ([\w-]+)(?: \(owner ([^)]*)\))?:[ \t]*(.*)$", re.I)
PLAN_CHECK = re.compile(r"^Not done\s*:\s*Plan check (\d+)\b", re.I)
RECORD = ("reader", "read_at", "seconds", "read_hash", "round", "passed", "doc_seen", "spec_seen", "notes_seen",
          "answers_seen", "conversation", "session", "loop_choice", "loop_reason")
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)
FINDING = re.compile(r"^(\d+)\.[ \t]", re.M)


@dataclass
class Note:
    number: str
    title: str
    check: str
    owner: str
    later: str = ""

    def render(self) -> str:
        prefix = f"Plan read note {self.number}: {self.title.rstrip('.')}."
        if self.owner:
            return f"{prefix} After merge: {self.check} (owner {self.owner})"
        later = f" If this part cannot reach the check, {self.later} must still prove it." if self.later else ""
        return f"{prefix} You must prove: {self.check}{later}"


def assigned(block: str) -> re.Match[str] | None:
    disposition = DISPOSITION.search(block)
    if disposition and disposition[1].lower() == "keep" and MUST_PROVE.match(disposition[2].lstrip()):
        return disposition
    return None


def _assignment(block: str) -> re.Match[str] | None:
    disposition = assigned(block)
    return ASSIGNED.fullmatch(disposition[2].strip()) if disposition else None


def invalid(findings: str, text: str | None) -> tuple[int, str] | None:
    from forge import task

    rows = task.rows(task.sections(text)) if text is not None else None
    for number, block in _findings(findings).items():
        if not assigned(block):
            continue
        found = _assignment(block)
        if not found or (found[1] and not (found[3] or "").strip()):
            return number, "name a part and a check, plus an owner for an after-merge check"
        if rows is not None and (not rows if found[2] == "all" else found[2] not in rows):
            return number, f"{found[2]} is not in the Tasks table"
        if not found[4].strip():
            return number, "the check is empty"
        if not found[1] and found[3] is not None:
            return number, "only an after-merge check names an owner"
    return None


def undisposed(findings: str, text: str | None = None) -> str:
    """The first blocking finding without a disposition."""
    if problem := invalid(findings, text):
        return str(problem[0])
    parts = FINDING.split(findings)
    for number, finding in zip(parts[1::2], parts[2::2]):
        if score.note_holds(finding):
            found = DISPOSITION.search(finding)
            if not found or (found[1].lower() == "keep" and not found[2].strip()):
                return number
    return ""


def _plan_file(top: Path, key: str, suffix: str, head: str | None) -> str:
    from forge import story

    path = f"plans/{key}{suffix}"
    text = story.show(top, head or f"story/{key}", path)
    if text or head:
        return text or ""
    return story._text(top / path)  # pyright: ignore[reportPrivateUsage]


def blocks(top: Path, key: str, head: str | None = None) -> dict[int, str]:
    return _findings(_record(_plan_file(top, key, ".read.md", head))[1])


def owed(top: Path, item: str, head: str | None = None) -> list[Note]:
    key, _, part = item.partition("/")
    if not part:
        return []
    notes = blocks(top, key, head)
    if not notes:
        return []
    from forge import task

    rows = task.rows(task.sections(_plan_file(top, key, ".md", head)))
    waiting = {dep.removeprefix(f"{key}/") for row in rows.values()
               for dep in task.cell_list(row.get("After", ""))}
    leaves = [name for name in rows if name not in waiting]
    found = []
    for number, block in notes.items():
        if match := _assignment(block):
            after_merge, target, owner, check = match.groups()
            if target == part or (target == "all" and part in leaves):
                if check.strip() and (not after_merge or (owner or "").strip()):
                    later = leaves[-1] if target == "all" and part != leaves[-1] else ""
                    found.append(Note(str(number), block.splitlines()[0].partition(". ")[2],
                                      check.strip(), (owner or "").strip(), later))
    return found


def brief(top: Path, item: str) -> str:
    notes = owed(top, item)
    if not notes:
        return ""
    entries = "\n".join(f"- {note.render()}" for note in notes)
    return (f"### Checks the plan owes\n\n{entries}\n\n"
            'For each check due before merge, add a line to the commit’s Proof list: '
            '"- note <n>: `<test>`" or "- note <n>: check: <what you ran and saw>". '
            "When a later part is named above, you may write "
            '"- note <n>: check: not reachable in this part - <why>". '
            "Checks due after merge need no proof line.")


def pending_findings(top: Path, item: str) -> list[dict[str, Any]]:
    key = item.partition("/")[0]
    return [{"title": f"After merge: Plan check {note.number}", "priority": "P2",
             "file": f"plans/{key}.read.md", "line": 1, "follow_up": score.PENDING, "plan_pending": True,
             "body": f"Check: {note.check}\nOwner: {note.owner}"}
            for note in owed(top, item) if note.owner]


def split(text: str, numbers: set[str], part: str) -> str:
    """Move the selected dispositions with the owner's split."""
    for number, block in _findings(_record(text)[1]).items():
        if str(number) not in numbers or not (match := _assignment(block)):
            continue
        after_merge, _, owner, check = match.groups()
        destination = f"after merge {part} (owner {owner})" if after_merge else part
        changed = DISPOSITION.sub(lambda _: f"   Disposition: keep - must prove {destination}: {check}",
                                  block, count=1)
        text = text.replace(block, changed, 1)
    return text


def _latest(record: dict[str, str], findings: str) -> dict[int, str]:
    heading = re.search(rf"^## Round {re.escape(record.get('round') or '')}[ \t]*$", findings, re.M)
    return _findings(findings[heading.end():] if heading else "")


def _findings(text: str) -> dict[int, str]:
    parts = FINDING.split(text)
    return {int(n): f"{n}. " + re.split(r"^## ", body, flags=re.M)[0].rstrip()
            for n, body in zip(parts[1::2], parts[2::2])}


def _record(notes: str) -> tuple[dict[str, str], str]:
    """A notes file's read record (its frontmatter) and the findings after it."""
    match = FRONTMATTER.match(notes)
    if not match:
        return {}, notes
    fields = {key.strip(): value.strip().strip("\"'")
              for key, colon, value in (line.partition(":") for line in match[1].splitlines()) if colon}
    return fields, notes[match.end():]


def _notes(record: dict[str, str], findings: str) -> str:
    # ponytail: answers_seen came later; leave it out until a read saves it, so older notes keep their record.
    head = "".join(f"{key}: {record.get(key) or ''}".rstrip() + "\n" for key in RECORD
                   if key != "answers_seen" or record.get(key))
    return f"---\n{head}---\n{findings}"


def read_question(doc: str, notes: str) -> str:
    """A stopped cold-read loop's question: the doc's title and promise, and the latest round's
    blocking notes."""
    from forge import review, task

    flagged = []
    for number, block in _latest(*_record(notes)).items():
        title, _, body = block.split(". ", 1)[1].partition("\n")
        if score.note_holds(block.split(". ", 1)[1]) and not DISPOSITION.search(body):  # cut, deferred or kept
            flagged.append((number, review.plain(title, "\n".join(line for line in body.splitlines()
                                                   if not DISPOSITION.match(line))), score.parse(body)))
    title = re.search(r"^# (.+)$", doc, re.M)
    found = task.sections(doc)
    gives = review.plain(found.get("What changes for you") or found.get("Behaviour", ""))
    return review.question(review.plain(title[1]) if title else "", gives, score.table(flagged),
                           "Ask the human to choose one more round, split or accept before another read, "
                           "in these words:",
                           "keep these problems as known and mark the read accepted; approving or "
                           "confirming the doc is still a separate step.",
                           "Done when" if "What changes for you" in found else
                           "Behaviour and Acceptance criteria")


def add_pending(top: Path, item: str, result: dict[str, Any]) -> bool:
    """Carry plan-owned pending checks even when close skips the reviewer."""
    findings = result["findings"]
    planned = pending_findings(top, item)
    titles = {pending["title"] for pending in planned}
    removed = {i for i, finding in enumerate(findings, 1)
               if finding.get("plan_pending") and finding["title"] not in titles}
    if removed:
        numbers = {old: new for new, old in enumerate(
            (i for i in range(1, len(findings) + 1) if i not in removed), 1)}
        findings[:] = [finding for i, finding in enumerate(findings, 1) if i in numbers]
        result["dismissals"] = [dict(dismissal, finding=numbers[dismissal["finding"]])
                                for dismissal in result["dismissals"] if dismissal["finding"] in numbers]
    changed = bool(removed)
    for pending in planned:
        for i, finding in enumerate(findings):
            if (finding["title"], finding["file"]) == (pending["title"], pending["file"]):
                if finding != pending:
                    findings[i] = pending
                    changed = True
                break
        else:
            findings.append(pending)
            changed = True
    return changed


def finding_number(finding: dict[str, Any]) -> str:
    title = score.identity("", finding["title"])[1]
    match = PLAN_CHECK.match(title)
    return match[1] if match else ""


def split_numbers(top: Path, item: str, findings: list[dict[str, Any]], head: str | None = None) -> set[str]:
    return {note.number for note in owed(top, item, head)} & {finding_number(finding) for finding in findings}
