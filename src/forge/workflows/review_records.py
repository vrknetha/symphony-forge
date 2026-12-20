"""Acyclic leaf helpers for review fingerprints, history, numbering, and stop questions."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

from forge import docskip
from forge.workflows import repo_runtime as repo
from forge.git.item_records import branch_item as branch_item
from forge.state import score
from forge.state.item_records import sections
from forge.workflows import plan_records, read_notes
from forge.workflows.event_log import (
    BOOKKEEPING as BOOKKEEPING,
    DOC_EXCLUDES as DOC_EXCLUDES,
)
from forge.workflows.plan_records import OWNER_RECORD
from forge.workflows.review_history import (
    _history as _history,
    blocking as blocking,
)

# The helper Forge runs: the upstream commit its installer stamps in the skill's .upstream-sha.
AUTOREVIEW_PIN = "cde3fcb2cbc032eeed269f975979f09ed023d8fe"
# Its standard installs: the Codex skills folder, then the Claude one.
HELPERS = [Path.home() / host / "skills" / "autoreview" / "scripts" / "autoreview"
           for host in (".codex", ".claude")]
_HELPER_REFUSAL = ("The Autoreview helper at {path} is not the pinned version {pin} (found: {found}).",
                   "forge doctor")


def helper() -> Path:
    """The Autoreview helper ($AUTOREVIEW, else the first standard install), refused unless pinned."""
    path = Path(os.environ.get("AUTOREVIEW")
                or next((found for found in HELPERS if found.is_file()), HELPERS[0]))
    stamp = path.parent.parent / ".upstream-sha"
    found = stamp.read_text(encoding="utf-8").strip() if path.is_file() and stamp.is_file() else ""
    if found != AUTOREVIEW_PIN:
        repo.refuse(_HELPER_REFUSAL, path=path, pin=AUTOREVIEW_PIN, found=found or "nothing")
    return path

SPOTTED_PATH = "plans/spotted.json"
_BAD_DOC_REFUSAL = ("plans/{key}.md has no usable Tasks row for {task}.",
                    "fix that row in plans/{key}.md, then forge close {item}")


def rows(tasks: str) -> list[dict[str, str]]:
    """The Tasks table's rows, keyed by lower-case header."""
    table = [[cell.strip() for cell in line.strip().strip("|").split("|")]
             for line in tasks.splitlines() if line.lstrip().startswith("|")]
    header = [cell.lower() for cell in table[0]] if table else []
    return [dict(zip(header, cells)) for cells in table[2:]]  # [1] is the |---| line


def task(top: Path, item: str, commit: str | None = None) -> tuple[str, dict[str, str], dict[str, str]]:
    """A task's story doc, sections and row, from the given commit or its live plan."""
    key, _, name = item.partition("/")
    path = top / "plans" / f"{key}.md"
    # Like forge task start: the story branch's copy while it exists, so a plan edit made there
    # after approval reaches the review; else this checkout's, which close merged from the default.
    text = plan_records.show(top, commit or f"story/{key}", f"plans/{key}.md")
    if text is None:
        text = path.read_text(encoding="utf-8") if commit is None and path.is_file() else ""
    doc = sections(text)
    row = next((r for r in rows(doc.get("Tasks", "")) if r.get("id", "").strip("`") == name), None)
    if row is None:
        repo.refuse(_BAD_DOC_REFUSAL, key=key, task=name, item=item)
    try:
        plan_records.parse(text, repo.root(), key=key)
    except ValueError as exc:
        repo.refuse(plan_records.STORY_REFUSALS["bad_doc"], doc=f"plans/{key}.md", problem=exc)
    return text, doc, row


def commit_paragraph(top: Path, base: str, label: str, head: str = "HEAD") -> str:
    """Copy the newest worker proof list; other labels require the latest worker commit."""
    for _, message, files in repo.commit_log(top, base, head):
        # Any words between the label and its colon on that line still name the paragraph.
        found = re.search(r"^" + re.escape(label.removesuffix(":")) + r"\b[^\n]*?:.*",
                          message, re.M | re.S)
        owner_proof = label == "Proof list:" and found and any(re.fullmatch(OWNER_RECORD, f) for f in files)
        if owner_proof or (not (files and all(f.startswith(BOOKKEEPING) for f in files))
                           and (found or label != "Proof list:")):
            return found[0].strip() if found else ""
    return ""


def blocking_level(top: Path, item: str, state: dict[str, Any], base: str,
                   commit: str = "HEAD", docs_base: str | None = None) -> str:
    """Docs/assets and unsigned client prototype fixes get a light review."""
    if ("/" in item or state.get("kind") != "fix" or
            state.get("allow_large") != "Prototype before sign-off"):
        return "P0" if docskip.only_docs(top, docs_base or base, DOC_EXCLUDES, head=commit) else "P1"
    # A prototype fix is light only before sign-off, on the base, the head or the default branch.
    return "P0" if repo.is_prototype(top, refs=(base, commit, plan_records.landed_ref(top))) else "P1"


def before_coding(top: Path, base: str, head: str = "HEAD") -> str:
    """Read the newest planning lines, ahead of any inherited parent approach."""
    for _, message, files in repo.commit_log(top, base, head):
        if files and all(path.startswith(BOOKKEEPING) for path in files):
            continue
        found = re.search(r"^Before coding:\nNeed: [^\n]+\nSimplest option: [^\n]+\n"
                          r"Existing code reused: [^\n]+", message, re.M)
        if found:
            return found[0]
    return ""


def display_number(result: dict[str, Any], position: int) -> int:
    return result.get("finding_numbers", {}).get(str(position), position)


def fingerprint(commit: str, item: str, top: Path, state: dict[str, Any], base: str,
                reviewed_level: str | None = None, findings: list[Any] | None = None, *,
                branch_diff: bool = False, diff_base: str | None = None,
                omit: frozenset[str] = frozenset()) -> str:
    """What a clean review covers: changed product files, every file the review's findings cite
    (the recorded review's unless findings is given), the item's story doc and roadmap entry, its
    fix contract when applicable, and the worker's functional check. Read through git so a pull
    request's head is only ever data. The review level is read at base; diff_base, when given, sets
    where the diff starts."""
    base, commit = repo.resolve_commit(top, base), repo.resolve_commit(top, commit)
    ancestor = repo.git("merge-base", repo.resolve_commit(top, diff_base) if diff_base else base, commit, cwd=top)
    changed = repo.git("diff", "--name-only", "-z", "--no-renames", ancestor, commit,
                       cwd=top).split("\0")
    named = str(state.get("done_when", ""))  # a file the Done-when names is never bookkeeping
    changed = {path for path in changed
               if path and (path in named or path not in omit and not path.startswith(BOOKKEEPING))}
    if findings is None:
        findings = (state.get("review") or {}).get("findings", [])
    changed |= {path for f in findings if isinstance(f, dict) and (path := str(f.get("file") or ""))
                and not f.get("plan_pending")
                and not path.replace("\\", "/").removeprefix("./").startswith(".factory/")}
    # Close writes the spotted list after the review, so it never makes that review stale.
    changed = {path for path in changed if path != SPOTTED_PATH
               and not path.startswith("plans/spotted/")}
    if branch_diff:
        # Close alone uses both sides of the diff to reuse a review after a base-only merge.
        # Sort header/path pairs: diff.orderFile can reorder even raw Git output.
        # Filter the result, not argv: a synced upgrade can exceed Windows' command limit.
        raw = (repo.git("--literal-pathspecs", "diff", "--raw", "--no-abbrev", "--no-renames",
                        "--no-ext-diff", "--no-color", "-z", ancestor, commit,
                        cwd=top) if changed else "").split("\0")
        entries = sorted((entry for entry in zip(raw[::2], raw[1::2]) if entry[1] in changed),
                         key=lambda entry: entry[1])
        digest = hashlib.sha256("\0".join(
            f"{path}\0{entry}" for entry, path in entries).encode("utf-8"))
    else:
        # review.changed must retain the fingerprint used by the PR base's installed checker.
        listing = repo.git("ls-tree", "-r", "-z", "--full-tree", commit, cwd=top).split("\0")
        blobs = {path: entry.partition("\t")[0].split()[-1] for entry in listing
                 if (path := entry.partition("\t")[2]) in changed}
        digest = hashlib.sha256("\0".join(
            f"{path}\0{blobs.get(path, '')}" for path in sorted(changed)).encode("utf-8"))
    key, _, name = item.partition("/")
    if name:
        text = repo.run("git", "show", f"{commit}:plans/{key}.md", cwd=top).stdout
        roadmap = repo.run("git", "show", f"{commit}:plans/roadmap.json", cwd=top)
        items = json.loads(roadmap.stdout).get("items", []) if roadmap.returncode == 0 else []
        entry = next((value for value in items if value.get("key") == key), {})
        parts = [text, json.dumps(entry, sort_keys=True)]
        if branch_diff:
            # Close's reuse key covers the same live plan as the review prompt.
            parts.append(task(top, item)[0])
        parts.extend(note.render() for note in read_notes.owed(top, item, None if branch_diff else commit)
                     if not note.owner)
    else:
        parts = [str(state.get("why", "")), str(state.get("done_when", ""))]
    parts.append(commit_paragraph(top, ancestor, "Functional check:", commit))
    if branch_diff and (approach := before_coding(top, ancestor, commit)):
        parts.append(approach)
    if branch_diff and (proof := commit_paragraph(top, ancestor, "Proof list:", commit)):
        parts.append(proof)
    saved_level = reviewed_level or (state.get("review") or {}).get("blocking_level", "P1")
    if saved_level == "P0":
        parts.append("P0-only prototype review")
        if blocking_level(top, item, state, base, commit, diff_base) != saved_level:
            parts.append("The recorded review level is no longer allowed")
    for part in parts:
        digest.update(b"\0" + part.encode("utf-8"))
    return digest.hexdigest()


def stop_question(top: Path, item: str, state: dict[str, Any], *, accept: str = "") -> str:
    """A stopped item's question for the human: what it is, its open serious findings, the choices."""
    name, delivers = read_notes.plain(state.get("why") or item), read_notes.plain(state.get("done_when", ""))
    if "/" in item:  # a task: its row in the story's plan, which its worktree holds
        key, task_id = item.split("/")
        doc = top / "plans" / f"{key}.md"
        text = doc.read_text(encoding="utf-8") if doc.is_file() else ""
        try:
            row = next((row for row in plan_records.parse(text)["tasks"] if row["id"] == task_id), {})
        except ValueError:
            row = {}
        title = re.search(r"^# (.+)$", text, re.M)
        name = read_notes.plain(row.get("Name") or item) + (
            f" (part of {read_notes.plain(title[1])})" if title else "")
        delivers = read_notes.plain(row.get("What it delivers", ""))
    result = state.get("review") or {}
    opened = [id(finding) for finding in score.open_findings(result)
              if finding.get("follow_up") != score.ROUND_LIMIT_FOLLOW_UP]
    finding_rows = [
        (display_number(result, n), read_notes.plain(finding["title"], finding.get("body", "")), score.of(finding))
        for n, finding in enumerate(result.get("findings", []), 1) if id(finding) in opened
    ]
    can_split = not (state.get("split_fix") or (state.get("stacked_on") and
                     state.get("why", "").startswith(("Review findings split from ", "Sign-off findings: "))))
    choices = "one more round, split or accept" if can_split else "one more round or accept"
    who = score.who(finding_rows, f"Ask the human to choose {choices} the remaining findings, in these words:")
    return read_notes.format_stop_question(
        name, delivers, score.table(finding_rows), who,
        accept or f"the {len(finding_rows)} findings listed become follow-ups in Known issues with "
        "your reason. Close saves your choice and returns. The next close "
        "still requires passing checks before you can merge.", can_split=can_split, target=item)
