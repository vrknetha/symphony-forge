"""Earlier review rounds and the evidence that settles their findings."""
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from forge import read_notes, repo, score


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "- none"


def _previous(result: dict[str, Any]) -> str:
    findings = result.get("findings", [])
    dismissals = {d["finding"]: d["because"] for d in result.get("dismissals", [])
                  if not d.get("accepted")}
    return "\n".join(
        f"{n}. {finding['priority']} {finding['title']} ({finding['file']}:{finding['line']}): "
        f"{finding['body']}" + (f"; dismissed because {dismissals[n]}" if n in dismissals else "")
        for n, finding in enumerate(findings, 1)) or "- none"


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
             path: str = "", section: str = "", include_merged: bool = False) -> list[dict[str, Any]]:
    """Git owns earlier reviews; later dismissals replace that round's original result."""
    from forge.review import bound_review

    path = path or repo.state_path(item)
    rounds = {}
    traversal = "--full-history" if include_merged else "--first-parent"
    for sha in repo.git("rev-list", "--reverse", traversal, f"{base}..{ref}" if base else ref, "--", path,
                        cwd=top).split():
        saved = json.loads(repo.git("show", f"{sha}:{path}", cwd=top))
        result = (saved.get(section, {}) if section else saved).get("review") or {}
        if result.get("commit"):  # one per round: two rounds at one commit differ in their findings
            if state is not None:
                bound_review(top, item, state, result)
            rounds[result["commit"], str(result.get("findings"))] = result
    if previous.get("commit"):
        if state is not None:
            bound_review(top, item, state, previous)
        rounds[previous["commit"], str(previous.get("findings"))] = previous
    return list(rounds.values())


def _settled(history: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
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
        accepted = set()
        for dismissal in result.get("dismissals", []):
            finding = result["findings"][dismissal["finding"] - 1]
            key = score.identity(finding["file"], finding["title"])
            if dismissal.get("accepted"):
                accepted.add(key)
                settled[key] = "accepted by the owner: " + dismissal["because"]
            else:  # a repeat dismissed as known or accepted keeps that reason
                settled[key] = (dismissal["because"] if dismissal["because"].startswith(
                    ("known:", "accepted by the owner:")) else "dismissed because " + dismissal["because"])
        earlier = (earlier | current) - accepted
    return {names[key]: reason for key, reason in settled.items()}


def _cited_changed(top: Path, history: list[dict[str, Any]], key: tuple[str, str], head: str,
                   current: dict[str, Any] | None = None) -> bool:
    """Whether dismissal evidence changed; a current P0 must also match its original location.
    A line only shifted by edits elsewhere counts as unchanged."""
    cited = None
    for result in history:
        for dismissal in result.get("dismissals", []):
            finding = result["findings"][dismissal["finding"] - 1]
            where = re.fullmatch(r"(.+):(\d+)", (dismissal["because"].split() or [""])[0])
            if (where and score.identity(finding["file"], finding["title"]) == key
                    and not dismissal.get("accepted") and not dismissal.get("carried")):
                cited = (result["commit"], where[1], int(where[2]), finding["file"], finding["line"])
    if not cited:
        return current is not None  # a P0 needs recorded evidence; legacy dismissals stay as before
    commit, path, number, file, line = cited
    if current is not None and (current["file"], current["line"]) != (file, line):
        return True
    targets = {(path, number)} | ({(file, line)} if current is not None else set())
    # A Windows checkout can change CRLF to LF without changing the cited evidence.
    diff = repo.run("git", "diff", "--ignore-cr-at-eol", "-U0", "-M", commit, head, cwd=top)
    if diff.returncode:
        return True  # the dismissal's commit is gone: nothing proves the line unchanged
    old, header = "", False
    for line in diff.stdout.splitlines():
        if line.startswith("diff --git "):
            old, header = "", True
        elif header and line.startswith("--- "):
            old = line[6:] if line.startswith("--- a/") else ""
        elif header and line == "+++ /dev/null" and any(old == path for path, _ in targets):
            return True  # the cited file was deleted
        elif header and line.startswith("@@"):
            header = False
        if not header and (hunk := re.match(r"@@ -(\d+)(?:,(\d+))? ", line)):
            first, count = int(hunk[1]), int(hunk[2] or 1)
            if any(old == path and first <= number < first + count for path, number in targets):
                return True
    return False
