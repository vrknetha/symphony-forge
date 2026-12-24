"""Read dispositions and carry the checks a plan assigns to its builders."""
import json
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.state import agychat, score
from forge.state.item_records import rows as table_rows, sections as record_sections
from forge.workflows import plan_records

ANTIGRAVITY_TOOL = "ask_question"
CLAUDE_TOOL = "AskUserQuestion"
CODEX_TOOL = "request_user_input"
PATHLIKE = re.compile(r"(?:\s(?:at|in|on|from|see))?\s*\(?(?:(?:[\w.-]+/)+[\w.-]*\.\w+|\b[\w-]+\.[A-Za-z]{1,5}"
                      r"(?=:\d))(?::[\d,-]+)?\)?|\s*\(?\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b\)?")


def plain(title: str, body: str = "") -> str:
    """A note or finding in plain words: its title and up to two sentences of its body, without
    markdown, labels, file paths or hashes."""
    def sentences(text: str, keep: int) -> str:
        text = " ".join(text.replace("**", "").replace("`", "").split())
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)  # a markdown link keeps its words
        text = re.sub(r"^(?:(?:Blocking|Raise|Advisory):\s*|(?:Not done|Gate|Standard|Functional|Test|"
                      r"Security|Scale|Data loss|Later|Follow-up)\s*[.:\u2014\u2013-]+\s*)+", "", text, flags=re.I)
        text = re.sub(r"\s+([,.;:!?])", r"\1", re.sub(r"\(\s*\)", "", PATHLIKE.sub("", text)))
        first, *rest = re.split(r"(?<=[.!?])\s", text.strip())
        # ponytail: a lead-in under five words ("The owner's setting.") takes the next sentence too.
        if keep == 1 and rest and len(first.split()) < 5:
            return f"{first.rstrip('.!?:')}: " + (rest[0] if rest[0][1:2].isupper() else
                                                 rest[0][:1].lower() + rest[0][1:])
        return " ".join([first, *rest][:keep])  # a second sentence often says who is affected
    title, body = sentences(title, 1), sentences(score.strip(body), 2)
    if not body:
        return title
    return f"{title.rstrip('.!?:')}: " + (body if body[1:2].isupper() else body[:1].lower() + body[1:])


def active_host() -> str | None:
    """Return the active coordinator host ('antigravity', 'claude', 'codex') or None."""
    return agychat.coordinator_app()


def resolve_id(target: str) -> str:
    """Deterministic Codex Plan Mode request_user_input id for a stop target."""
    slug = re.sub(r"[^a-z0-9]+", "_", (target or "").lower()).strip("_")
    return f"resolve_{slug or 'stop'}"


def _quoted(options: list[str]) -> str:
    return ", ".join(f'"{option}"' for option in options)


def _stop_instruction(prompt: str, options: list[str], *, target: str, codex_choices: str,
                      switch_note: bool = False) -> str:
    host = active_host()
    shown_target = target or "<target>"
    quoted = _quoted(options)
    qid = resolve_id(target)
    typed = f"resolve {shown_target} <{codex_choices}>"
    extra = f" (or `resolve {shown_target} switch <claude|codex|antigravity>` for another builder)" if switch_note else ""
    if host == "antigravity":
        return f'Ask the owner with {ANTIGRAVITY_TOOL} (single-choice), prompt "{prompt}", options: {quoted}.'
    if host == "claude":
        return f'Ask the owner with {CLAUDE_TOOL} (single-choice), prompt "{prompt}", options: {quoted}.'
    if host == "codex":
        return (f"In Codex Default chat, ask the owner to reply with `{typed}`{extra}; "
                f'in Codex Plan Mode, use {CODEX_TOOL} (id "{qid}", prompt "{prompt}", options: {quoted}).')
    return (f'Ask the owner with {ANTIGRAVITY_TOOL} (Antigravity) or {CLAUDE_TOOL} (Claude Code), '
            f'prompt "{prompt}", options: {quoted}; or in Codex ask them to reply with `{typed}`{extra} '
            f'in Default chat or use {CODEX_TOOL} (id "{qid}") in Plan Mode.')


def format_stop_question(name: str, delivers: str, flagged: list[str], who: str, accept: str,
                         parts: str = "Done when", *, can_split: bool = True, target: str = "") -> str:
    """Format a review, cold-read, or sign-off round-limit stop question with the active host route."""
    options = ["One more round", "Split", "Accept"] if can_split else ["One more round", "Accept"]
    codex_choices = "more|split|accept" if can_split else "more|accept"
    prompt = f"How should Forge handle {name}?" if name else "How should Forge handle this stop?"
    instruction = _stop_instruction(prompt, options, target=target, codex_choices=codex_choices)
    return "\n".join([
        who,
        f"{name}: {delivers}" if delivers else name,
        *(["It still has these problems:", *flagged] if flagged else []),
        "One more round, split or accept?" if can_split else "One more round or accept?",
        f"- One more round: repair these cases in its {parts} and run one more round.",
        *(["- Split: move these cases into a new story or fix of their own; this one goes on "
           "without them."] if can_split else []),
        f"- Accept: {accept}",
        instruction,
    ])

DISPOSITION = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\**disposition:\**[ \t]*(cut|defer|keep)\b"
                         r"[ \t:\u2014\u2013-]*([^\r\n]*)", re.I | re.M)
MUST_PROVE = re.compile(r"^must prove\b", re.I)
ASSIGNED = re.compile(r"^must prove(?: (after merge))? ([\w-]+)(?: \(owner ([^)]*)\))?:[ \t]*(.*)$", re.I)
PLAN_CHECK = re.compile(r"^Not done\s*:\s*Plan check (\d+)\b", re.I)
RECORD = ("reader", "read_at", "seconds", "read_hash", "round", "passed", "doc_seen", "spec_seen", "notes_seen",
          "answers_seen", "conversation", "session", "loop_choice", "loop_reason", "read_bar",
          "run_started_at", "run_ended_at", "usage")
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
                   if key not in ("answers_seen", "read_bar", "run_started_at", "run_ended_at", "usage") or record.get(key))
    return f"---\n{head}---\n{findings}"


READ_HOOK_WAIT_SECONDS = 6.0
READ_HOOK_POLL_SECONDS = 0.05


def _raw_item_events(top: Path, item: str) -> list[dict[str, Any]]:
    path = repo.forge_dir(top) / "events.jsonl"
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("item") == item:
            rows.append(row)
    return rows


def wait_for_claude_read_usage(top: Path, key: str, *, timeout: float = READ_HOOK_WAIT_SECONDS) -> None:
    """Wait up to timeout seconds if the final Claude Code native read's usage receipt has not arrived."""
    from forge.workflows import codex_records, native_usage, run_usage
    native = codex_records.record(top, key, "Grill").get("native")
    if not isinstance(native, dict):
        return
    if not native_usage._is_claude_session(native.get("session")):
        return
    attempt_id = native.get("last_attempt_id")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        return

    def _has_usage() -> bool:
        receipts = run_usage.attempts(_raw_item_events(top, key), item=key)
        return any(r.get("attempt_id") == attempt_id and run_usage.has_usage(r) for r in receipts)

    if _has_usage():
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(READ_HOOK_POLL_SECONDS, remaining))
        if _has_usage():
            return


def refresh_read_usage(top: Path, target: str, record: dict[str, str], *, is_story: bool = True) -> dict[str, str]:
    """Attach or update a story read-notes usage snapshot from local events."""
    if not is_story:
        return record
    from forge.workflows import item_usage
    previous = item_usage.parse_read_usage(record.get("usage"))
    snapshot = item_usage.read_usage_snapshot(_raw_item_events(top, target), previous=previous)
    text = item_usage.format_read_usage(snapshot)
    if text:
        return {**record, "usage": text}
    return record


def read_question(doc: str, notes: str, *, target: str = "") -> str:
    """A stopped cold-read loop's question: the doc's title and promise, and the latest round's
    blocking notes."""
    flagged = []
    record, findings = _record(notes)
    latest = _latest(record, findings)
    for number, block in open_notes(findings).items():
        title, _, body = FINDING.sub("", block, count=1).partition("\n")
        if number in latest:
            flagged.append((number, plain(title, "\n".join(line for line in body.splitlines()
                                                 if not DISPOSITION.match(line))), score.parse(body)))
    title = re.search(r"^# (.+)$", doc, re.M)
    found = record_sections(doc)
    gives = plain(found.get("What changes for you") or found.get("Behaviour", ""))
    return format_stop_question(
        plain(title[1]) if title else "", gives, score.table(flagged),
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


def check_pr_docs(top: Path, head: str, changed: list[str]) -> str | None:
    """The story-doc part of forge-pr-check: the problem with the first bad story doc among the
    pull request's changed paths, or None. Everything is read from head, as data."""
    docs = [re.sub(r"\.read\.md$", ".md", path) for path in changed]
    for path in dict.fromkeys(docs):
        match = re.fullmatch(r"plans/([A-Z][A-Z0-9-]*)\.md", path)
        text = plan_records.show(top, head, path) if match else None
        if text is None:
            continue
        try:
            plan_records.parse(text, top, head, key=match[1])
        except ValueError as exc:
            return f"The story doc {path} is malformed: {exc}."
        notes = plan_records.show(top, head, f"plans/{match[1]}.read.md")
        findings = _record(notes or "")[1]
        if problem := invalid(findings, text):
            return plan_records.STORY_REFUSALS["bad_must_prove"][0].format(number=problem[0],
                notes=f"plans/{match[1]}.read.md", reason=problem[1])
        number = undisposed(findings)
        if number:
            return f"Finding {number} in plans/{match[1]}.read.md has no disposition."
        approval = plan_records.json_of(plan_records.show(top, head, repo.state_path(match[1]))).get("approval") or {}
        if approval.get("hash") != plan_records.approval_hash(text):
            return f'The approval of {path} doesn\'t match its "What changes for you" and "Done when".'
        if rounds(notes, plan_records.show(top, head, repo.state_path(match[1]))):
            try:
                gate(match[1], path, notes or "", repo.git("rev-parse", f"{head}:{path}", cwd=top),
                     text, top)
            except repo.Refused as refusal:
                return str(refusal).partition("\nNext: ")[0]
    return None
