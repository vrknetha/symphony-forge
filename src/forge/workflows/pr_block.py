"""The review block in a pull request body."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from forge import repo, time_records
from forge.state import score
from forge.workflows import native, review, review_skip

BEGIN, END = "<!-- forge:begin -->", "<!-- forge:end -->"
SUMMARY = "<summary>Forge run details</summary>"
QUOTED_END = "&lt;!-- forge:end --&gt;"


def replace_history(body: str, history: str) -> str:
    history = history.replace(END, QUOTED_END)

    def update(block: re.Match[str]) -> str:
        text = block[0].removesuffix(END).replace("\r\n", "\n").replace(END, QUOTED_END) + END
        section = time_records.HISTORY_SECTION.search(text)
        if section and SUMMARY in text:
            return text[:section.start()] + history + text[section.start() + len(section[0].rstrip("\n")):]
        if SUMMARY in text:
            return text.replace(SUMMARY, SUMMARY + "\n\n" + history, 1)
        if section:
            text = text[:section.start()] + text[section.end():]
        # Older bodies folded only findings, then printed history and proof below them.
        old = "<details>\n<summary>Dismissed and advisory findings</summary>"
        if old in text:
            text = text.replace(old, "## Dismissed and advisory findings", 1).replace("</details>", "", 1)
        start = re.search(r"(?m)^(?:## Dismissed and advisory findings|Proof list:|Before coding:|Functional check:)", text)
        index = start.start() if start else text.index(END)
        evidence = re.sub(r"\n{3,}", "\n\n", text[index:text.index(END)].strip())
        contents = history + ("\n\n" + evidence if evidence else "")
        return text[:index].rstrip() + f"\n\n<details>\n{SUMMARY}\n\n{contents}\n\n</details>\n" + END

    return time_records.MANAGED_BLOCK.sub(update, body, count=1)


def pending_lines(findings: list[dict[str, Any]]) -> list[str]:
    """Formatted lines for pending-after-merge checks, with Check and Owner."""
    lines = []
    for finding in findings:
        if not score.pending(finding):
            continue
        body = finding.get("body", "")
        check = re.search(r"^[ \t]*Check:[ \t]*(.+)$", body, re.I | re.M)
        owner = re.search(r"^[ \t]*Owner:[ \t]*(.+)$", body, re.I | re.M)
        what = check[1].strip() if check else finding["title"]
        who = owner[1].strip() if owner else "owner not named"
        lines.append(f"- {finding['title']} — Check: {what}; Owner: {who}")
    return lines


def _sentence(text: str) -> str:
    text = re.sub(r"^(?:feat|fix|docs|test|chore|refactor)(?:\([^)]*\))?!?:\s*", "", text)
    text = re.sub(r"\b[A-Z][A-Z0-9]*(?:(?:-[A-Z0-9]+)+(?:/[\w-]+)?|/[A-Z0-9-]+)\b"
                  r"|#[0-9]+|\b[0-9a-fA-F]{7,64}\b", "", text)
    text = " ".join(text.strip(" []:.-").split())
    if len(text.split()) < 2 or re.search(
            r"[<>]|https?://|Traceback|^\$ |^(?:more work|worker round|work done|tests? passed|update files|"
            r"round \d+|implement fix|(?:I )?(?:completed|finished) (?:the )?(?:work|task|fix))$", text, re.I):
        return ""
    if len(text) > 240:
        text = text[:240].rsplit(" ", 1)[0].rstrip(",.")
    return text[:1].upper() + text[1:].rstrip(".") + ("." if text[-1] not in "!?" else "")


def opening(top: Path, item: str, base: str, head: str, goal: str, branch_diff: str = "") -> str:
    """Use the review base, including the synthetic base for a stacked part."""
    diff = repo.git("diff", "--name-status", "--no-renames", "-z", f"{base}...{head}", cwd=top).split("\0")
    files = {path: status for status, path in zip(diff[::2], diff[1::2])
             if not path.startswith(review.BOOKKEEPING)}
    subjects = []
    if files and branch_diff:
        report = _sentence(native.current_report(top, item, base, branch_diff))
        named = re.findall(r"[\w./-]+\.[a-zA-Z]{1,8}\b", report)
        if report and all(any(path == name or path.endswith("/" + name) for path in files) for name in named):
            subjects.append(report)
    for _, message, paths in repo.commit_log(top, base, head):
        if files.keys().isdisjoint(paths):
            continue
        subject = _sentence(message.partition("\n")[0])
        if subject and subject not in subjects:
            subjects.append(subject)
    summary = subjects[0] if subjects else _sentence(goal) or "This change updates the project."
    # Forge squash titles pair the story outcome with the part that delivered it.
    outcome, _, change = summary.partition(": ")
    if subjects and change and (first := _sentence(outcome)) and (second := _sentence(change)):
        summary, subjects[0] = first, second
    changes = [f"- {subject}" for subject in subjects[:5]]
    for status, verb in (("A", "Added"), ("D", "Removed"), ("M", "Updated")):
        paths = [path for path, code in files.items() if code == status or status == "M" and code not in ("A", "D")]
        if paths:
            names = ", ".join(f"`{path}`" for path in paths[:10])
            changes.append(f"- {verb} {names}" + (f" and {len(paths) - 10} more files" if len(paths) > 10 else ""))
    return "\n".join([BEGIN, "## Summary", "", summary, "", "## What changed", "",
                      *(changes or ["No files changed outside the plan and Forge records."]), "", "## Verification", ""])


def replace(body: str, block: str) -> str:
    """Only the old publisher put its contract outside the markers."""
    marked = time_records.MANAGED_BLOCK.search(body)
    if not marked:
        return block + "\n\n" + body
    before = body[:marked.start()]
    if not marked[0].startswith((BEGIN + "\n## Summary", BEGIN + "\r\n## Summary")):
        before = re.sub(r"\AWhy: [^\n]*\nDone when: [^\n]*\n(?:\r?\n)?", "", before)
        return block + ("\n\n" + before if before else "") + body[marked.end():]
    return before + block + body[marked.end():]


def render(result: dict[str, Any], lead: str, checks: str, contract: str, details: str) -> str:
    """Keep blockers and checks due after merge above the single run details fold."""
    because = {d["finding"]: d for d in result["dismissals"]}
    blocking, rest, below = [], [], {"follow-up": [], "live with": []}
    for n, finding in enumerate(result["findings"], 1):
        if score.pending(finding):
            continue
        outcome = "follow-up" if finding.get("follow_up") else score.bar(score.of(finding))
        scores = score.of(finding)
        line = "Gain {}, Work {}, Harm {}".format(*scores) if scores else ""
        is_blocking = n not in because and (
            finding.get("required_done_when") or score.holds(finding, result.get("blocking_level")))
        note = (f"dismissed because {because[n]['because']}"
                + (" (evidence from the base)" if because[n].get("from_base") else "")
                if n in because
                else "blocks the merge" if is_blocking
                else finding.get("follow_up") or line if outcome in below
                else "advisory: " + " ".join(score.strip(finding.get("body", "")).split()))
        note += f"; {line}" if line and note != line else ""
        (blocking if is_blocking else below[outcome] if n not in because and outcome in below
         else rest).append(f"- Finding {review.display_number(result, n)} ({score.severity(finding)}): {finding['title']} "
                           f"({finding['file']}:{finding['line']}): {note}")
    if result.get("skipped"):
        lines = [f"Review: {review_skip.label(result, reason=True)}."]
    elif result["status"] == "reviewing":
        lines = ["Review: running."]
    elif result["status"] == "blocked":
        lines = ["The review found serious problems.", "", *blocking]
    else:
        lines = [f"Review: clean, {len(because)} dismissed, {len(rest) - len(because) + sum(map(len, below.values()))} advice."]
        if result.get("mechanical"):
            lines.append("Forge checked this change without a model review.")
    lines += ["", checks]
    if pending := pending_lines(result["findings"]):
        lines += ["", "Pending after merge:", "", *pending]
    folded = [*rest, *[line for name, title in (("follow-up", "Follow-ups:"), ("live with", "Lived with:"))
                       if below[name] for line in ("", title, *below[name])]]
    folded = folded[1:] if folded[:1] == [""] else folded
    lines += ["", contract, "", "<details>", SUMMARY, "", details]
    if folded:
        lines += ["", "## Dismissed and advisory findings", "", *folded]
    content = "\n".join([lead, *lines, "", "</details>"])
    return content.replace(END, QUOTED_END) + "\n" + END


def bounded_body(body: str, *, suffix: str = "") -> str:
    """Keep GitHub writes within its byte limit while retaining markers and blockers."""
    limit = 65536 - len(suffix.encode("utf-8"))
    note = ("Some detail was shortened to fit GitHub's pull request limit. "
            "Git holds the full contract and proof; missing time evidence remains unknown.")
    if len(body.encode("utf-8")) <= limit:
        return body + suffix
    body = re.sub(re.escape(END) + r"(?=\S)", END + "\n", body)
    body = body.replace(note + "\n", "")
    body = re.sub(r"(?m)^([^\n<]+)\n(?:\1\n)+", r"\1\n", body)
    budget = limit - len((note + "\n\n\n\n").encode("utf-8"))

    def clip(text: str, size: int) -> str:
        return text.encode("utf-8")[:max(0, size)].decode("utf-8", errors="ignore")

    def outcome(match: re.Match[str]) -> str:
        try:
            data = json.loads(match[1])
            record = {"key": clip(data["key"], 512), "outcome": clip(data["outcome"], 2048)}
            return "Forge-story-done: " + json.dumps(record | ({"queued_default": True} if data.get("queued_default") else {}))
        except (ValueError, KeyError, TypeError):
            return ""

    if len(body.encode("utf-8")) > budget:
        body = re.sub(r"^Forge-story-done: (\{.*\})$", outcome, body, flags=re.M)
    lines = body.splitlines(keepends=True)
    protected = ("Why:", "Done when:", "Review:", "The review found", "Local tests:", "CI:",
                 "Pending after merge:", "Proof list:", "Functional check:", "Before coding:")

    def prose(minimum: int) -> str:
        excess = sum(len(line.encode("utf-8")) for line in lines) - budget
        fold = next((i for i, line in enumerate(lines) if line.startswith("<details>")), len(lines))
        for index in sorted(range(len(lines)), key=lambda i: (
                i < fold, lines[i].startswith(protected), -len(lines[i]))):
            if excess <= 0:
                break
            line = lines[index]
            if line.rstrip() in (BEGIN, END, "## Summary", "## What changed", "## Verification",
                                  "## How it went", "<details>", "</details>", SUMMARY):
                continue
            if line.startswith(("<!-- forge:", "Forge-story-done:", "Human touches: ")):
                continue
            keep = max(minimum, 128 if line.startswith(protected) or index < fold and line.startswith("- ") else 0)
            size = len(line.encode("utf-8"))
            if size > keep:
                target = max(keep, size - excess)
                lines[index] = clip(line, target - 1).rstrip() + "\n" if target else ""
                excess -= size - len(lines[index].encode("utf-8"))
        return "".join(lines)

    body = prose(256)
    if len(body.encode("utf-8")) > budget:
        body = prose(64)
    marker = re.search(r"<!-- forge:time-record (\{.*?\}) -->", body, re.S)
    if marker and len(body.encode("utf-8")) > budget:
        record = time_records.from_body(body)
        before, after = body[:marker.start()], body[marker.end():]
        if record:
            record = {k: record.get(k) for k in (
                "events", "timings", "summary", "state", "ready", "rebuilt", "start_checked", "clean_reviews", "ended_at")}
            record["truncated"] = True
            while True:
                body = before + "<!-- forge:time-record " + time_records.record_json(record) + " -->" + after
                if len(body.encode("utf-8")) <= budget:
                    break
                rows = next((record[name] for name in ("events", "timings", "clean_reviews") if record.get(name)), None)
                if rows is None:
                    break
                del rows[:max(1, len(rows) // 4)]
        else:
            body = before + after
    lines = body.splitlines(keepends=True)
    body = prose(0)
    return body.rstrip() + "\n\n" + note + "\n" + suffix
