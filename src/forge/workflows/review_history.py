"""Earlier review rounds and the evidence that settles their findings."""
import ast
import json
import re
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from forge import repo
from forge.state import score
from forge.workflows import read_notes


def blocking(result: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """The numbered blocking findings of a review result that no one dismissed."""
    dismissed = {d.get("finding") for d in result.get("dismissals", []) if isinstance(d, dict)}
    return [(n, f) for n, f in enumerate(result.get("findings", []), 1)
            if not isinstance(f, dict) or
            ((f.get("required_done_when") or score.holds(f, result.get("blocking_level")))
             and n not in dismissed and not score.split(f))]


def area(top: Path, commit: str, file: str, line: Any) -> str:
    """A finding's area: the qualified name of the innermost Python def holding its line at the
    commit, else (another language, no parse, a line outside every def) the file."""
    text = repo.run("git", "show", f"{commit}:{file}", cwd=top).stdout if file.endswith(".py") else ""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return file
    line = int(line) if str(line).isdigit() else 0
    found, todo = file, [(tree, "")]
    while todo:  # a parent comes before its children, so the innermost def holding the line wins
        node, prefix = todo.pop()
        for child in ast.iter_child_nodes(node):
            name = prefix + child.name + "." if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) else prefix
            if not isinstance(child, ast.ClassDef) and name != prefix and child.lineno <= line <= (child.end_lineno or child.lineno):
                found = f"{name[:-1]}() in {file}"
            todo.append((child, name))
    return found


def declines(top: Path, base: str, result: dict[str, Any]) -> bool:
    """Worker declines settle minor findings; P0s still need a repair or the owner."""
    reasons = {score.identity(file, title): reason
               for _, message, _ in reversed(repo.commit_log(top, base))
               for title, file, reason in re.findall(
                   r"^Declined: (.+) \((.+)\): not worth the code - (.+)$", message, re.M)}
    changed = False
    for finding in result.get("findings", []):
        reason = reasons.get(score.identity(finding["file"], finding["title"]))
        if (reason and not finding.get("required_done_when") and not score.holds(finding, "P0")
                and finding.get("follow_up") != score.DECLINED + reason):
            finding["follow_up"] = score.DECLINED + reason
            changed = True
    return changed


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "- none"


def _previous(result: dict[str, Any], *, include_body: bool = True) -> str:
    findings = result.get("findings", [])
    dismissals = {d["finding"]: d["because"] for d in result.get("dismissals", [])
                  if not d.get("accepted")}
    return "\n".join(
        f"{n}. {finding['priority']} {finding['title']} ({finding['file']}:{finding['line']})"
        + (f": {finding['body']}" if include_body else "")
        + (f"; dismissed because {dismissals[n]}" if n in dismissals else "")
        for n, finding in enumerate(findings, 1)) or "- none"


def _with_declines(top: Path, base: str, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copies of earlier review rounds with the branch's Declined lines applied."""
    applied = []
    for result in history:
        checked = {**result, "findings": [dict(f) if isinstance(f, dict) else f for f in result.get("findings", [])]}
        declines(top, base, checked)
        applied.append(checked)
    return applied


def _open_blocking(result: dict[str, Any]) -> str:
    """Only the previous round's open blocking findings, for repair-review rechecks."""
    return "\n".join(
        f"{n}. {finding['priority']} {finding['title']} ({finding['file']}:{finding['line']}): "
        f"{finding['body']}"
        for n, finding in blocking(result) if isinstance(finding, dict)) or "- none"


def _accepted(top: Path, item: str, history: list[dict[str, Any]]) -> str:
    """A task's kept or deferred plan read notes, then this item's below-bar and accepted findings."""
    found = []
    if "/" in item:
        key = item.partition("/")[0]
        for number, block in read_notes.blocks(top, key).items():
            kept = read_notes.DISPOSITION.search(block)
            if kept and kept[1].lower() in ("keep", "defer") and not read_notes.assigned(block):
                found.append(f"Plan read note {number}: {' '.join(block.split(None, 1)[1].split())}")
    for (file, title), reason in _settled(history).items():
        scores = next((f"; {line[0].strip()}" for result in history for f in result.get("findings", [])
                       if (f["file"], f["title"]) == (file, title) and (line := score.LINE.search(f["body"]))), "")
        found.append(f"{title} ({file}): {reason}{scores}")
    return _bullets(found)


def _rulings(top: Path, base: str, history: list[dict[str, Any]]) -> str:
    """Every `Ruling:` line in the branch's commit messages, then evidence-based dismissals with
    their reasons, oldest first. Git holds both; Forge copies them, never stores them."""
    commits = list(reversed(repo.commit_log(top, base)))
    found = [line.strip() for _, message, _ in commits
             for line in message.splitlines() if line.startswith(("Ruling:", "Declined:"))]
    found += [part.strip() for _, message, _ in commits
              for part in re.findall(r"^Coordinator note:.*\Z", message, re.M | re.S)]
    for result in history:
        for dismissal in result.get("dismissals", []):
            if dismissal.get("accepted"):
                continue  # Human acceptance expires before a subsequent review.
            finding = result["findings"][dismissal["finding"] - 1]
            line = (f"{finding['title']} ({finding['file']}): dismissed because "
                    f"{dismissal['because']}")
            if line not in found:
                found.append(line)
    return _bullets(found)


def _history(top: Path, item: str, base: str, previous: dict[str, Any],
             ref: str = "HEAD", *, state: dict[str, Any] | None = None,
             path: str = "", section: str = "", include_merged: bool = False,
             bind: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """Git owns earlier reviews; later dismissals replace that round's original result."""
    path = path or repo.state_path(item)
    rounds = {}
    traversal = "--full-history" if include_merged else "--first-parent"
    for sha in repo.git("rev-list", "--reverse", traversal, f"{base}..{ref}" if base else ref, "--", path,
                        cwd=top).split():
        saved = json.loads(repo.git("show", f"{sha}:{path}", cwd=top))
        result = (saved.get(section, {}) if section else saved).get("review") or {}
        if result.get("commit"):  # one per round: two rounds at one commit differ in their findings
            if state is not None and bind is not None:
                bind(top, item, state, result)
            rounds[result["commit"], str(result.get("findings"))] = result
    if previous.get("commit"):
        if state is not None and bind is not None:
            bind(top, item, state, previous)
        rounds[previous["commit"], str(previous.get("findings"))] = previous
    return list(rounds.values())


def _settled(history: list[dict[str, Any]], *, include_reworded: bool = True) -> dict[tuple[str, str], str]:
    """Earlier rounds' settled findings, one per identity under its first spelling."""
    settled, earlier, names = {}, set(), {}
    for result in history:
        current = {score.identity(f["file"], f["title"]) for f in result.get("findings", [])}
        names = {**{score.identity(f["file"], f["title"]): (f["file"], f["title"]) for f in result.get("findings", [])}, **names}
        for key in earlier - current:
            settled.setdefault(key, "fixed: absent from a later review")
        for finding in score.open_findings(result):
            if finding.get("required_done_when") and not str(finding.get("follow_up", "")).startswith("Split into"):
                continue
            if (outcome := score.bar(score.of(finding))) in ("follow-up", "live with"):
                settled.setdefault(score.identity(finding["file"], finding["title"]), f"known: below the bar ({outcome})")
            if finding.get("follow_up"):
                settled.setdefault(score.identity(finding["file"], finding["title"]),
                                   "known: " + finding["follow_up"])
        accepted, reworded = set(), set()
        for dismissal in result.get("dismissals", []):
            finding = result["findings"][dismissal["finding"] - 1]
            key = score.identity(finding["file"], finding["title"])
            if dismissal.get("reworded") and not include_reworded:
                reworded.add(key)
                continue
            if dismissal.get("accepted"):
                accepted.add(key)
                settled[key] = "accepted by the owner: " + dismissal["because"]
            else:  # a repeat dismissed as known or accepted keeps that reason
                settled[key] = (dismissal["because"] if dismissal["because"].startswith(
                    ("known:", "accepted by the owner:")) else "dismissed because " + dismissal["because"])
        earlier = (earlier | (current - reworded)) - accepted
    return {names[key]: reason for key, reason in settled.items()}


def _cited_changed(top: Path, history: list[dict[str, Any]], key: tuple[str, str], head: str,
                   current: dict[str, Any] | None = None) -> bool:
    """Whether dismissal evidence changed; a current P0 must also match its original location.
    A line only shifted by edits elsewhere counts as unchanged."""
    source = _dismissal_evidence(history).get(key)
    if not source:
        return current is not None  # a P0 needs recorded evidence; legacy dismissals stay as before
    commit, path, number, finding, _ = source
    file, line = finding["file"], finding["line"]
    if current is not None and (current["file"], current["line"]) != (file, line):
        return True
    targets = {(path, number)} | ({(file, line)} if current is not None else set())
    return _evidence_changed(top, commit, head, targets)


def _dismissal_evidence(history: list[dict[str, Any]]
                        ) -> dict[tuple[str, str], tuple[str, str, int, dict[str, Any], str]]:
    cited = {}
    for result in history:
        for dismissal in result.get("dismissals", []):
            finding = result["findings"][dismissal["finding"] - 1]
            where = re.fullmatch(r"(.+):(\d+)", (dismissal["because"].split() or [""])[0])
            if where and not dismissal.get("accepted") and not dismissal.get("carried"):
                key = score.identity(finding["file"], finding["title"])
                cited.pop(key, None)
                cited[key] = (result["commit"], where[1], int(where[2]), finding, dismissal["because"])
    return cited


def _line_text(top: Path, commit: str, path: str, number: int) -> str | None:
    shown = repo.run("git", "show", f"{commit}:{path}", cwd=top)
    lines = shown.stdout.splitlines()
    if shown.returncode == 0 and 1 <= number <= len(lines):
        return lines[number - 1].strip()
    return None


def _reworded_dismissal(top: Path, history: list[dict[str, Any]], head: str,
                        finding: dict[str, Any]) -> str | None:
    file = finding["file"]
    if not str(finding["line"]).isdecimal():
        return None
    line = int(finding["line"])
    priority = score.priority(finding)
    for commit, path, number, original, because in reversed(_dismissal_evidence(history).values()):
        if file != original["file"] or priority < score.priority(original):
            continue
        original_line = str(original["line"])
        if priority == "P0" and str(line) != original_line:
            continue
        original_number = int(original_line) if original_line.isdecimal() else 0
        targets = {(path, number), (file, original_number)}
        anchors = {original_number}
        if file == path and priority != "P0":
            anchors.add(number)
        text = _line_text(top, head, file, line)
        for anchor in anchors:
            if (text is not None and text == _line_text(top, commit, file, anchor)
                    and area(top, head, file, line) == area(top, commit, file, original_number)
                    and not _evidence_changed(top, commit, head, targets, moved=(file, anchor, line))):
                return because
    return None


def _evidence_changed(top: Path, commit: str, head: str, targets: set[tuple[str, int]], *,
                      moved: tuple[str, int, int] | None = None) -> bool:
    # A Windows checkout can change CRLF to LF without changing the cited evidence.
    diff = repo.run("git", "-c", "core.quotePath=false", "diff", "--ignore-cr-at-eol", "-U0", "-M",
                    commit, head, cwd=top)
    if diff.returncode:
        return True  # the dismissal's commit is gone: nothing proves the line unchanged
    old, header, shift = "", False, 0
    for line in diff.stdout.splitlines():
        if line.startswith("diff --git "):
            old, header = "", True
        elif header and line.startswith("--- "):
            old = line[6:] if line.startswith("--- a/") else ""
        elif header and line == "+++ /dev/null" and any(old == path for path, _ in targets):
            return True  # the cited file was deleted
        elif header and line.startswith("@@"):
            header = False
        if not header and (hunk := re.match(r"@@ -(\d+)(?:,(\d+))? \+\d+(?:,(\d+))? ", line)):
            first, count = int(hunk[1]), int(hunk[2] or 1)
            if any(old == path and first <= number < first + count for path, number in targets):
                return True
            if moved and old == moved[0] and first + count <= moved[1] and first < moved[1]:
                shift += int(hunk[3] or 1) - count
    return moved is not None and moved[1] + shift != moved[2]
