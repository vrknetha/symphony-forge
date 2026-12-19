"""Read dispositions and carry the checks a plan assigns to its builders."""
import re
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge import repo
from forge.state import score
from forge.state.item_records import rows as table_rows, sections as record_sections
from forge.workflows import plan_records

DISPOSITION = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\**disposition:\**[ \t]*(cut|defer|keep)\b"
                         r"[ \t:\u2014\u2013-]*([^\r\n]*)", re.I | re.M)
MUST_PROVE = re.compile(r"^must prove\b", re.I)
ASSIGNED = re.compile(r"^must prove(?: (after merge))? ([\w-]+)(?: \(owner ([^)]*)\))?:[ \t]*(.*)$", re.I)
PLAN_CHECK = re.compile(r"^Not done\s*:\s*Plan check (\d+)\b", re.I)
RECORD = ("reader", "read_at", "seconds", "read_hash", "round", "passed", "doc_seen", "spec_seen", "notes_seen",
          "answers_seen", "conversation", "session", "loop_choice", "loop_reason", "read_bar",
          "run_started_at", "run_ended_at")
FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.S)
FINDING = re.compile(r"^(\d+)\.[ \t]", re.M)
ROUND = re.compile(r"^## Round (\d+)[ \t]*$", re.M)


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
    rows = table_rows(record_sections(text)) if text is not None else None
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
    return str(next(iter(open_notes(findings)), ""))


def open_notes(findings: str) -> dict[int, str]:
    parts = ROUND.split(findings)
    result = {}
    for number, text in zip(["1", *parts[1::2]], parts[::2]):
        for key, block in _findings(text).items():
            found = DISPOSITION.search(block)
            if (score.note_holds(FINDING.sub("", block, count=1), int(number))
                    and (not found or (found[1].lower() == "keep" and not found[2].strip()))):
                result[key] = block
    return result


def passed(record: dict[str, str], findings: str) -> bool:
    """The latest round has no blockers or the read was accepted."""
    if record.get("loop_choice") == "accept" and record.get("loop_reason"):
        return True
    number = int(record.get("round") or 0)
    latest = _round_text(number, findings)
    parts = FINDING.split(latest)
    return latest == "No findings." or (
        len(parts) > 1 and parts[0].strip() in ("", "No findings.")
        and not any(score.note_holds(body, number) for body in parts[2::2]))


def _high_harm(number: int, findings: str) -> bool:
    return any(score.note_holds(body, number) and (score.parse(body) or (0, 0, 0))[2] >= 4
               for body in FINDING.split(_round_text(number, findings))[2::2])


def at_limit(record: dict[str, str], findings: str, limit: int) -> bool:
    number = int(record.get("round") or 0)
    return (number >= limit and not record.get("loop_choice") and not passed(record, findings)
            and (not _high_harm(number, findings) or _high_harm(number - 1, findings)))


def legacy_stop(record: dict[str, str], findings: str, limit: int) -> bool:
    number = int(record.get("round") or 0)
    if (record.get("read_bar") or number < limit or record.get("loop_choice")
            or record.get("passed") != "no" or passed(record, findings)):
        return False

    def old_p0(round_number: int) -> bool:
        return any(not score.RARE.search(body) and score.bar(score.parse(body)) == "block"
                   for body in FINDING.split(_round_text(round_number, findings))[2::2])

    return not old_p0(number) or old_p0(number - 1)


def stopped(record: dict[str, str], findings: str, limit: int = 2) -> bool:
    """Keep the owner's choice pending for a high-harm stop made before the upgrade."""
    return legacy_stop(record, findings, limit) and _high_harm(int(record["round"]), findings)


def accept_limit(record: dict[str, str], findings: str, is_story: bool) -> tuple[str, dict[str, str]]:
    reason = "must prove all: add a test that proves it" if is_story else "round limit, no builders"
    for block in open_notes(findings).values():
        settled = DISPOSITION.sub("", block, count=1).rstrip()
        findings = findings.replace(block, settled + f"\n   Disposition: keep - {reason}", 1)
    return findings, dict(record, passed="yes", loop_choice="accept",
                          loop_reason="round limit: builders must prove the open notes")


def _plan_file(top: Path, key: str, suffix: str, head: str | None) -> str:
    path = f"plans/{key}{suffix}"
    text = plan_records.show(top, head or f"story/{key}", path)
    if text or head:
        return text or ""
    return plan_records._text(top / path)  # pyright: ignore[reportPrivateUsage] -- shared internal helper


def blocks(top: Path, key: str, head: str | None = None) -> dict[int, str]:
    return _findings(_record(_plan_file(top, key, ".read.md", head))[1])


def owed(top: Path, item: str, head: str | None = None) -> list[Note]:
    key, _, part = item.partition("/")
    if not part:
        return []
    notes = blocks(top, key, head)
    if not notes:
        return []
    rows = table_rows(record_sections(_plan_file(top, key, ".md", head)))
    waiting = {dep.removeprefix(f"{key}/") for row in rows.values()
               for dep in plan_records.cell_list(row.get("After", ""))}
    leaves = [name for name in rows if name not in waiting]
    found = []
    for number, block in notes.items():
        if match := _assignment(block):
            after_merge, target, owner, check = match.groups()
            if target == part or (target == "all" and part in leaves):
                if check.strip() and (not after_merge or (owner or "").strip()):
                    later = leaves[-1] if target == "all" and part != leaves[-1] else ""
                    title = FINDING.sub("", block.splitlines()[0]).lstrip()
                    found.append(Note(str(number), title,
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
    return _findings(_round_text(int(record.get("round") or 0), findings))


def _round_text(number: int, findings: str) -> str:
    parts = ROUND.split(findings)
    return next((text.strip() for n, text in zip(parts[1::2], parts[2::2]) if int(n) == number), "")


def _findings(text: str) -> dict[int, str]:
    starts = list(FINDING.finditer(text))
    ends = [match.start() for match in starts[1:]] + [len(text)]
    return {int(match[1]): re.split(r"^## ", text[match.start():end], flags=re.M)[0].rstrip()
            for match, end in zip(starts, ends)}


def _record(notes: str) -> tuple[dict[str, str], str]:
    """A notes file's read record (its frontmatter) and the findings after it."""
    match = FRONTMATTER.match(notes)
    if not match:
        return {}, notes
    fields = {key.strip(): value.strip().strip("\"'")
              for key, colon, value in (line.partition(":") for line in match[1].splitlines()) if colon}
    return fields, notes[match.end():]


@contextmanager
def record_run(top: Path, target: str, kind: str, result: dict[str, Any] | None, **fields: Any):
    """Use the same boundaries in the event log and the portable read result."""
    if result is not None:
        result["run_started_at"] = repo.now()
        fields.update(at=result["run_started_at"], round=result["round"], plan_hash=result["read_hash"])
    with repo.record_run(top, target, kind, **fields) as ran:
        yield ran
        if result is not None:
            ran["at"] = result["run_ended_at"] = repo.now()


def _notes(record: dict[str, str], findings: str) -> str:
    # Leave newer fields out of older records until a read saves them.
    head = "".join(f"{key}: {record.get(key) or ''}".rstrip() + "\n" for key in RECORD
                   if key not in ("answers_seen", "read_bar", "run_started_at", "run_ended_at") or record.get(key))
    return f"---\n{head}---\n{findings}"


def read_question(doc: str, notes: str, *, target: str = "") -> str:
    """A stopped cold-read loop's question: the doc's title and promise, and the latest round's
    blocking notes."""
    from forge import review

    flagged = []
    record, findings = _record(notes)
    latest = _latest(record, findings)
    for number, block in open_notes(findings).items():
        title, _, body = FINDING.sub("", block, count=1).partition("\n")
        if number in latest:
            flagged.append((number, review.plain(title, "\n".join(line for line in body.splitlines()
                                                   if not DISPOSITION.match(line))), score.parse(body)))
    title = re.search(r"^# (.+)$", doc, re.M)
    found = record_sections(doc)
    gives = review.plain(found.get("What changes for you") or found.get("Behaviour", ""))
    return review.question(review.plain(title[1]) if title else "", gives, score.table(flagged),
                           "Ask the human to choose one more round, split or accept before another read, "
                           "in these words:",
                           "keep these problems as known and mark the read accepted; approving or "
                           "confirming the doc is still a separate step.",
                           "Done when" if "What changes for you" in found else
                           "Behaviour and Acceptance criteria", target=target)


def read_loop(target: str, doc: str, notes: str, where: Path | None = None) -> list[str]:
    """The owner question and command for a read stopped before the upgrade."""
    cd = f"cd {repo.quote(str(where))} && " if where else ""
    record, _ = _record(notes)
    stop, command = plan_records.READ_LOOP_REFUSAL
    return [line.format(target=target, round=record["round"], question=read_question(doc, notes, target=target))
            for line in (stop, "Next: " + cd + command)]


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


def rounds(notes: str | None, state: str | None = None) -> bool:
    """A story read in rounds: its notes have rounds, or its approval names the round it passed,
    so notes deleted later still need a round. A story approved on older notes keeps its rules."""
    return bool(_record(notes or "")[0].get("round")
                or (plan_records.json_of(state).get("approval") or {}).get("round"))


def gate(target: str, rel: str, notes: str, doc_hash: str, text: str | None = None,
         top: Path | None = None) -> None:
    """check_read on a doc's notes text and the doc's git hash (a worktree file or a commit's).
    With the doc's `text`, an edit only below `## For the builders` needs no round."""
    record, findings = _record(notes)
    if not record.get("read_hash"):
        repo.refuse(plan_records.STORY_REFUSALS["no_read"], doc=rel, target=target)
    if problem := invalid(findings, text or ""):
        repo.refuse(plan_records.STORY_REFUSALS["bad_must_prove"], number=problem[0],
                    notes=rel.removesuffix(".md") + ".read.md", reason=problem[1])
    number = undisposed(findings)
    if number:
        repo.refuse(plan_records.STORY_REFUSALS["no_disposition"], number=number,
                    notes=rel.removesuffix(".md") + ".read.md")
    if not passed(record, findings):
        repo.refuse(plan_records.STORY_REFUSALS["not_passed"], doc=rel, target=target,
                    round=record.get("round") or 1)
    if plan_records.changed_since_read(record["read_hash"], doc_hash, text, top):
        repo.refuse(plan_records.STORY_REFUSALS["changed"], doc=rel, target=target)
