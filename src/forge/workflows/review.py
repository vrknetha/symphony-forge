"""One review round: Autoreview over the branch in a read-only checkout, and its committed result.

Autoreview is a third-party black box. Forge reads only the fields it uses (each finding's
priority, title, body, category and code_location, in findings and scope_rejected_findings, then
review_status and overall_correctness) and ignores everything else it writes. The body's first
line carries the reviewer's Gain, Work and Harm scores (see score.py).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import string
import subprocess
import sys
import tempfile
import time
import uuid
from collections import defaultdict, deque
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from forge import docskip, merge_review, repo
from forge.state import score
from forge.workflows import (
    ask_tool, autoreview, machine, noise, proof, read_notes, review_retry, spotted,
)
from forge.workflows.review_history import (
    _accepted as _accepted, _bullets, _cited_changed as _cited_changed, _history as _history,
    _open_blocking, _previous as _previous, _reworded_dismissal, _rulings as _rulings,
    _settled as _settled, _with_declines, area as area, blocking as blocking, declines as declines,
)
from forge.git.item_records import branch_item
from forge.state.item_records import sections

# The helper Forge runs: the upstream commit its installer stamps in the skill's .upstream-sha.
AUTOREVIEW_PIN = "cde3fcb2cbc032eeed269f975979f09ed023d8fe"
# Its standard installs: the Codex skills folder, then the Claude one.
HELPERS = [Path.home() / host / "skills" / "autoreview" / "scripts" / "autoreview"
           for host in (".codex", ".claude")]
# Untracked in the review tree, which branch mode leaves out of the diff.
STANDARDS = review_retry.STANDARDS
SERIOUS = ("P0", "P1")
# Bookkeeping, not product: state and unrelated planning files never make a review stale.
from forge.workflows.event_log import BOOKKEEPING as BOOKKEEPING, DOC_EXCLUDES as DOC_EXCLUDES
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


from forge.workflows.read_notes import PATHLIKE as PATHLIKE, plain as plain


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    from forge.workflows import resources

    return {f"{host}/skills/test-audit/{name}":
            resources._synced_text(f".codex/skills/test-audit/{name}",
                                   f"skills/test-audit/{name}")
            for host in (".claude", ".codex")
            for name in ("NOTICE.md", "SKILL.md")}

REFUSALS = {
    "helper": ("The Autoreview helper at {path} is not the pinned version {pin} (found: {found}).",
               "forge doctor"),
    "bad_doc": ("plans/{key}.md has no usable Tasks row for {task}.",
                "fix that row in plans/{key}.md, then forge close {item}"),
}


# --- the story doc ---------------------------------------------------------------------
# ponytail: STORY's story.py owns full doc parsing; these read only what review and close need.


rows = proof.rows


def cells(value: str) -> list[str]:
    """The paths in one table cell, such as "`a.py`, `b/`"; "—" is none."""
    return [part.strip(" `") for part in value.split(",") if part.strip(" `—-")]


task = proof.task


# --- what a review covers --------------------------------------------------------------


from forge.workflows.plan_records import (
    OWNER_RECORD as OWNER_RECORD,
    OWNER_RECORD_MENTION as OWNER_RECORD_MENTION,
    owner_records as owner_records,
)


def owner_decisions(top: Path, base: str, files: list[str], state: dict[str, Any]) -> set[str]:
    from forge.workflows import plan_records

    named = owner_records(state).intersection(files)
    decisions = named & {"plans/ideas.md"}
    intent = OWNER_RECORD_MENTION.sub(" ", str(state.get("done_when", "")))
    words = set(re.findall(r"\b\w+\b", intent.lower()))
    for path in named - decisions:
        old = plan_records.json_of(repo.read_blob(top, f"{base}:{path}"))
        new = plan_records.json_of(repo.read_blob(top, f"HEAD:{path}"))
        if (new.get("status") == "done" and "outcome" in words
                and isinstance(new.get("outcome"), str) and new["outcome"].strip()
                and new["outcome"] != old.get("outcome")):
            decisions.add(path)
        drop = new.get("drop")
        if (new.get("status") == "dropped" and isinstance(drop, dict) and drop.get("because")
                and ("hold" if drop.get("later") is True else "drop") in words
                and (old.get("status"), old.get("drop")) != ("dropped", drop)):
            decisions.add(path)
    return decisions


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
    changed = {path for path in changed if path != spotted.PATH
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


CI_REPAIR_PATH = re.compile(
    r"(?:.*/)?(?:tests|test|__tests__)/.+|"
    r"(?:.*/)?(?:test_[^/]+\.py|[^/]+_test\.py|conftest\.py|[^/]+\.(?:test|spec)\.[jt]sx?)|"
    r"\.github/workflows/[^/]+\.ya?ml|(?:README|CONTRIBUTING|CHANGELOG)\.md")


def ci_repair_review(top: Path, item: str, state: dict[str, Any], base: str,
                     head: str, published: str) -> bool | None:
    """Reuse on True, review the full change on False, use the normal policy on None."""
    from forge import time_records

    result = state.get("review") or {}
    if (result.get("status") != "clean" or result.get("mechanical") or blocking(result)
            or any(d.get("accepted") for d in result.get("dismissals", []))):
        return None
    events = time_records.combined(top, item, state, published)["events"]
    last = next((e for e in reversed(events) if e.get("event") == "CI result"), {})
    failed = str(last.get("commit", ""))
    if (last.get("outcome") != "failed" or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", failed)
            or repo.run("git", "merge-base", "--is-ancestor", failed, head, cwd=top).returncode
            or result.get("branch_diff") != fingerprint(failed, item, top, state, base, branch_diff=True)):
        return None
    paths = repo.git("diff", "--name-only", "-z", "--no-renames", failed, head, cwd=top).split("\0")
    repair = frozenset(path for path in paths if CI_REPAIR_PATH.fullmatch(path))
    if (not repair or any(path and path not in repair and not path.startswith(BOOKKEEPING) for path in paths)
            or fingerprint(failed, item, top, state, base, branch_diff=True, omit=repair)
            != fingerprint(head, item, top, state, base, branch_diff=True, omit=repair)):
        return False
    repo.record_event(top, item, "review reused after CI repair", commit=head)
    print(time_records.CI_REVIEW_REUSED, flush=True)
    return True


def blocking_level(top: Path, item: str, state: dict[str, Any], base: str,
                   commit: str = "HEAD", docs_base: str | None = None) -> str:
    """Docs/assets and unsigned client prototype fixes get a light review."""
    if ("/" in item or state.get("kind") != "fix" or
            state.get("allow_large") != "Prototype before sign-off"):
        return "P0" if docskip.only_docs(top, docs_base or base, DOC_EXCLUDES, head=commit) else "P1"
    from forge.workflows import plan_records
    # A prototype fix is light only before sign-off, on the base, the head or the default branch.
    return "P0" if repo.is_prototype(top, refs=(base, commit, plan_records.landed_ref(top))) else "P1"


_DISMISSAL_REFUSALS = {
    "bad_dismiss": ("Each --dismiss needs an open finding number from the item's review and its own "
                    "--because that starts with the file:line proving that finding wrong.",
                    'forge close {item} --dismiss <n> --because "<file:line> <reason>"'),
    "no_such_line": ("{where} is not a line of the reviewed commit, so it can't prove a finding "
                     "wrong.", 'forge close {item} --dismiss <n> --because "<file:line> <reason>"'),
    "no_such_base_line": ("{where} is not a line of the base commit, so it can't prove a finding "
                          "wrong.", 'forge close {item} --dismiss <n> --because "<file:line> <reason>"'),
    "protected": ("A P0 or required finding needs a repair or the owner's choice.", "forge work {item}"),
}


def dismissals(numbers: list[int] | None, reasons: list[str] | None, item: str, previous: dict[str, Any]) -> list[tuple[int, str]]:
    numbers, reasons = numbers or [], reasons or []
    locations = {display_number(previous, n): n for n, f in enumerate(previous.get("findings", []), 1)
                 if f in score.open_findings(previous) and not score.split(f)}
    if (len(numbers) != len(reasons) or not set(numbers) <= locations.keys()
            or not all(re.match(r"\S+:\d+\s+\S", r) for r in reasons)):
        repo.refuse(_DISMISSAL_REFUSALS["bad_dismiss"], item=item)
    positions = [locations[number] for number in numbers]
    if any(f.get("required_done_when") or score.holds(f, "P0")
           for n, f in enumerate(previous.get("findings", []), 1) if n in positions):
        repo.refuse(_DISMISSAL_REFUSALS["protected"], item=item)
    return list(zip(positions, reasons))


def display_number(result: dict[str, Any], position: int) -> int:
    return result.get("finding_numbers", {}).get(str(position), position)


def number_findings(top: Path, item: str, result: dict[str, Any], previous: dict[str, Any]) -> bool:
    """Keep public numbers independent of the positions used by saved dismissals."""
    old: dict[tuple[str, str], deque[int]] = defaultdict(deque)
    highest = previous.get("last_finding_number", 0)
    for position, finding in enumerate(previous.get("findings", []), 1):
        number = display_number(previous, position)
        old[score.identity(finding["file"], finding["title"])].append(number)
        highest = max(highest, number)
    changed = read_notes.add_pending(top, item, result)
    numbers = {}
    for position, finding in enumerate(result["findings"], 1):
        matches = old[score.identity(finding["file"], finding["title"])]
        if matches:
            numbers[str(position)] = matches.popleft()
        else:
            highest += 1
            numbers[str(position)] = highest
    result.update(finding_numbers=numbers, last_finding_number=highest)
    return changed


def dismissal_line(top: Path, item: str, commit: str, base: str, where: str) -> bool:
    """Use the base only when the branch deleted the cited file."""
    base = repo.git("merge-base", base, commit, cwd=top)
    path, _, line = where.rpartition(":")
    from_base = path in repo.git("diff", "--name-only", "-z", "--diff-filter=D", "--no-renames",
                                 base, commit, "--", path, cwd=top).split("\0")
    shown = repo.run("git", "show", f"{base if from_base else commit}:{path}", cwd=top)
    if shown.returncode or not 1 <= int(line) <= len(shown.stdout.splitlines()):
        repo.refuse(_DISMISSAL_REFUSALS["no_such_base_line" if from_base else "no_such_line"],
                    where=where, item=item)
    return from_base


def record_dismissals(result: dict[str, Any], requested: list[tuple[dict[str, Any], str, bool]]) -> dict[int, str]:
    recorded = {}
    for finding, because, from_base in requested:
        number = next((n for n, current in enumerate(result["findings"], 1)
                       if score.identity(current["file"], current["title"]) == score.identity(finding["file"], finding["title"]) and score.priority(current) >= score.priority(finding)), 0)
        if not number or any(n == number and (f.get("required_done_when") or score.holds(f, "P0"))
                             for n, f in blocking(result)):
            continue  # The finding disappeared or now needs an owner choice.
        result["dismissals"] = [d for d in result["dismissals"] if d["finding"] != number]
        result["dismissals"].append({"finding": number, "because": because, "from_base": from_base})
        recorded[display_number(result, number)] = result["findings"][number - 1]["title"]
    return recorded


def question(name: str, delivers: str, flagged: list[str], who: str, accept: str,
                  parts: str = "Done when", *, can_split: bool = True, target: str = "") -> str:
    """Who decides a stopped read or review loop, then its question, ready to ask as written."""
    return ask_tool.format_stop_question(name, delivers, flagged, who, accept, parts,
                                         can_split=can_split, target=target)


def stop_question(top: Path, item: str, state: dict[str, Any], *, accept: str = "") -> str:
    """A stopped item's question for the human: what it is, its open serious findings, the choices."""
    from forge.workflows import plan_records

    name, delivers = plain(state.get("why") or item), plain(state.get("done_when", ""))
    if "/" in item:  # a task: its row in the story's plan, which its worktree holds
        key, task = item.split("/")
        doc = top / "plans" / f"{key}.md"
        text = doc.read_text(encoding="utf-8") if doc.is_file() else ""
        try:
            row = next((row for row in plan_records.parse(text)["tasks"] if row["id"] == task), {})
        except ValueError:
            row = {}
        title = re.search(r"^# (.+)$", text, re.M)
        name = plain(row.get("Name") or item) + (f" (part of {plain(title[1])})" if title else "")
        delivers = plain(row.get("What it delivers", ""))
    result = state.get("review") or {}
    opened = [id(finding) for finding in score.open_findings(result)
              if finding.get("follow_up") != score.ROUND_LIMIT_FOLLOW_UP]
    rows = [(display_number(result, n), plain(finding["title"], finding.get("body", "")), score.of(finding))
            for n, finding in enumerate(result.get("findings", []), 1) if id(finding) in opened]
    can_split = not (state.get("split_fix") or (state.get("stacked_on") and
                     state.get("why", "").startswith(("Review findings split from ", "Sign-off findings: "))))
    choices = "one more round, split or accept" if can_split else "one more round or accept"
    who = score.who(rows, f"Ask the human to choose {choices} the remaining findings, in these words:")
    return question(name, delivers, score.table(rows), who,
                               accept or f"the {len(rows)} findings listed become follow-ups in Known issues with "
                               "your reason. Close saves your choice and returns. The next close "
                               "still requires passing checks before you can merge.", can_split=can_split, target=item)


# --- the instructions ------------------------------------------------------------------


def instructions(top: Path, item: str, state: dict[str, Any], cfg: dict[str, Any],
                 base: str, previous: dict[str, Any], tested: str, engine: str, prototype: bool = False,
                 screenshots: tuple[Path, ...] = ()) -> str:
    """The plain review instructions for this task or fix, from templates/review.md."""
    from forge.workflows import antigravity, plan_records, worker
    doc_text = ""
    user_facing = state.get("fix_kind") == "ui"
    text = (Path(__file__).parents[1] / "templates" / "review.md").read_text(encoding="utf-8")
    parts = re.split(r"^<!-- ([a-z-]+) -->\r?\n", text, flags=re.M)
    blocks = {parts[i]: string.Template(parts[i + 1].strip()) for i in range(1, len(parts), 2)}
    changed = repo.git("diff", "--name-only", f"{base}...HEAD", cwd=top).splitlines()
    changed = [path for path in changed if not path.startswith(BOOKKEEPING)]
    history = _with_declines(top, base, _history(top, item, base, previous, state=state, bind=bound_review))
    settled = _settled(history)
    conflict = (merge_review.base(top, item, state, base, previous,
                                  blocking_level=blocking_level, before_coding=before_coding)
                if previous.get("commit") else None)
    repair = bool(previous.get("commit")) and not conflict
    values = {"why": state.get("why", ""), "done_when": state.get("done_when", ""),
              "screenshots": ", ".join(f"forge-screens/{path.name}" for path in screenshots) or "none",
              "allowance": state.get("allow_large") or "No recorded allowance",
              "moving_parts": "New moving parts: none (a fix adds no new moving part)",
              "previous": ("\n\n".join(_previous(result, include_body=not repair) for result in history) or "- none")
                          + "\n\nSettled findings:\n" + _bullets(
                              f"{title} ({file}): {reason}" for (file, title), reason in settled.items()),
              "rulings": _rulings(top, base, history),
              "accepted": _accepted(top, item, history),
              "owed": _bullets(note.render() for note in read_notes.owed(top, item) if not prototype and not note.owner),
              "test_run": tested,
              "before_coding": before_coding(top, base) or "missing",
              "proof_list": proof.proof_list(top, base) or "missing",
              "proof_checked": (
                  proof.CI_DOCS_ONLY + " No test result is claimed for these names."
                  if repo.test_place(cfg) == "ci" and "tests" in cfg["checks"] and docs_only(top, base) else
                  "When its test run finishes, close refuses a Done-when line with no test, a named "
                  "test that is not on the branch, and a named pytest test that did not run, failed "
                  "or was skipped; that run may still be going while you read. For Vitest and "
                  "Playwright names under ordinary Done-when items, close checks only that the test is on the branch, so judge "
                  "from the pull request's checks whether they ran and passed."
                  if repo.test_place(cfg) == "local" or "tests" in cfg["checks"] else
                  "Close checks only that each Done-when line names a test on the branch. Forge "
                  "sees no test results here, so judge from the pull request's checks whether each "
                  "named test ran and passed.")}
    if "/" in item:
        doc_text, doc, row = task(top, item)
        user_facing = row.get("user-facing", "").lower() in ("yes", "true")
        parsed = plan_records.parse(doc_text)
        covers = {int(n) for n in re.findall(r"\d+", row.get("covers", ""))}
        scope, tests = cells(row.get("scope", "")), cells(row.get("tests", ""))
        values.update(
            name=row.get("name", ""), delivers=row.get("what it delivers", ""),
            changes=doc.get("What changes for you", "none"),
            scope=_bullets(scope), tests=_bullets(tests),
            outside=_bullets(p for p in changed if not any(
                p.startswith(s.rstrip("/") + "/") or fnmatch(p, s) for s in scope + tests)),
            covered=_bullets(f"{n}. {parsed['done'][n]}" for n in parsed["done"] if n in covers),
            guidance=_bullets(parsed["details"][n] for n in covers if n in parsed["details"]),
            context=_bullets(f"{n}. {parsed['done'][n]}" for n in parsed["done"] if n not in covers),
            risks=doc.get("Risks", "Risks: none"), notes=doc.get("Notes", "none"),
            moving_parts=re.search(r"^New moving parts:.*$", doc_text, re.M)[0].strip())
        chosen = ["task", "proof-list", "rules"]
        if row.get("user-facing", "").lower() in ("yes", "true"):
            chosen.insert(1, "functional-check")
            values["functional_check"] = commit_paragraph(top, base, "Functional check:") or (
                "None: the worker's last commit message has no `Functional check:` paragraph.")
    else:
        chosen = ["fix", "proof-list", "rules"]
        if not cfg["interfaces"] and not state.get("allow_large"):
            chosen.insert(1, "promote")
    has_web = any((top / path / "package.json").is_file() for path in ("apps/web", "web", "frontend"))
    if cfg["repo"] == "client" and (has_web or screenshots):
        chosen.append("screens")
    if cfg["repo"] != "forge-source" or any(
        path.startswith(("src/forge/templates/starter/", "src/forge/templates/starter-python/"))
        for path in changed
    ):
        chosen.append("app-rules")
    chosen += ["review-footer", "design-context"]
    values["design_context"], owned_design = (antigravity.review_design_context(
        top, cfg, values.get("changes", ""), user_facing) if engine == "antigravity"
        else worker.design_context(top, doc_text, user_facing, review_base=previous.get("commit") or base))
    if owned_design:
        values["design_folder"] = owned_design
        chosen.append("design-screens")
    if user_facing:
        values["theme_file"] = " (`apps/web/src/index.css`)" if (top / "apps/web/src/index.css").is_file() else ""
        chosen.append("design-theme")
    if prototype:
        light = Path(__file__).parents[1] / "templates" / "review-light.md"
        blocks["prototype"] = string.Template(light.read_text(encoding="utf-8"))
        chosen = ["prototype"] + (["screens"] if "screens" in chosen else [])
    chosen.append("approach")
    prompt = "\n\n".join(blocks[name].substitute(values) for name in chosen)
    settings = repo.review_settings(top)
    if "added_work_min_gain" in settings:
        prompt += "\n\n" + blocks["added-work"].substitute(minimum=settings["added_work_min_gain"])
    if "always_block" in settings:
        prompt += "\n\n" + blocks["always-block"].substitute(kinds=_bullets(settings["always_block"]))
    if previous.get("commit"):
        prompt += "\n\n" + blocks["conflict-review" if conflict else "repair-review"].substitute(
            reviewed=previous["commit"],
            findings=_previous(previous) if conflict else _open_blocking(_with_declines(top, base, [previous])[0]))
    return prompt


close_test = proof.close_test


# Close shows these fasttest lines, which a later runner's output can push out of the tail.
GAP = "No local test names "
RENDERED = ("Rendered problem: ", "Rendered check: ", "Done-when proof:")  # close never cuts these


pull_request_branch = proof.pull_request_branch




docs_only = proof.docs_only


DOCS_ONLY = ("This change touches only forge.toml, docs, assets, plans, Markdown or Forge's records, so close "
             "did not run `{command}` (docs only: tests skipped).")
SKIPPED = ("`{command}` already passed on this machine on these same committed files, so close did "
           "not run it again.")


passed_record = proof.passed_record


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


commit_paragraph = proof.commit_paragraph


results_path = proof.results_path


# --- the round -------------------------------------------------------------------------


def helper() -> Path:
    """The Autoreview helper ($AUTOREVIEW, else the first standard install), refused unless pinned."""
    path = Path(os.environ.get("AUTOREVIEW")
                or next((found for found in HELPERS if found.is_file()), HELPERS[0]))
    stamp = path.parent.parent / ".upstream-sha"
    found = stamp.read_text(encoding="utf-8").strip() if path.is_file() and stamp.is_file() else ""
    if found != AUTOREVIEW_PIN:
        repo.refuse(REFUSALS["helper"], path=path, pin=AUTOREVIEW_PIN, found=found or "nothing")
    return path


def _sweep() -> None:
    """Delete the forge-review-* folders in the system temp folder last changed over a day ago:
    a review never runs that long, so they are what killed reviews and failed removals left."""
    day_ago = time.time() - 24 * 3600
    for folder in Path(tempfile.gettempdir()).glob("forge-review-*"):
        with contextlib.suppress(OSError):
            if folder.is_dir() and folder.stat().st_mtime < day_ago:
                # tempfile's cleanup also handles read-only Git objects on Windows.
                with tempfile.TemporaryDirectory(prefix="forge-review-", dir=folder.parent,
                                                 ignore_cleanup_errors=True) as trash:
                    folder.rename(Path(trash) / "leftover")


def round_number(top: Path, item: str, state: dict[str, Any]) -> int | None:
    """Review attempts advance even when another review runs without a worker turn."""
    from forge import time_records

    steps = state.get("steps")
    finished = sum(step.get("step") == "review" for step in steps or [])
    events = [event for event in time_records.read(top, "events")
              if event.get("item") == item and event.get("event") == "review result"]
    recorded = [event["review_round"] for event in events
                if isinstance(event.get("review_round"), int)]
    timed = sum(timing.get("item") == item and timing.get("step") == "review"
                for timing in time_records.read(top, "timings"))
    if timed > len(events):
        return None  # An earlier timing-only attempt cannot establish an absolute ordinal.
    if not recorded and (finished or events or not isinstance(steps, list) and state.get("round") != 1):
        return None
    return max([finished, *recorded]) + 1


def run(top: Path, item: str, state: dict[str, Any], cfg: dict[str, Any],
        base: str, selected: dict[str, str], previous: dict[str, Any],
        signoff_prompt: str = "", light: bool = False, tested: str = "",
        images: set[str] | None = None, only: set[str] | None = None,
        screen_run: tuple[int, str, dict[str, Any]] | None = None,
        cause: str = "", after_clean: bool = False) -> dict[str, Any]:
    """Review the branch head and recover from an unfinished review when possible."""
    engine, remote = review_retry.placement(top,
        {**cfg, "reviews": ""} if signoff_prompt and cfg.get("reviews") == "antigravity" else cfg,
        state.get("worker"), item, bool(signoff_prompt))
    from forge.workflows import antigravity, design, plan_records, review_screens
    prototype = (light and not signoff_prompt and state.get("kind") == "fix"
                 and repo.is_prototype(top, cfg, (base, "HEAD")) and design.working_build(top, base))
    head = repo.git("rev-parse", "HEAD", cwd=top)
    base_tip = repo.git("rev-parse", base, cwd=top) if remote is not None else ""
    product = ([name for name in repo.git("ls-files", "-z", f"--with-tree={head}", cwd=top).split("\0")
                if name and not name.startswith((*BOOKKEEPING, "docs/decisions/"))]
               if signoff_prompt else [])
    if signoff_prompt and only is not None:
        product = [name for name in product if name in only and name != STANDARDS
                   and (images is None or Path(name).suffix.lower() not in design.IMAGES
                        or name in images)]
    _sweep()
    with (tempfile.TemporaryDirectory(prefix="forge-review-", ignore_cleanup_errors=True) as folder,
          antigravity.clean_git(Path(folder)) if engine == "antigravity" else contextlib.nullcontext() as hooks):
        tmp = Path(folder)
        screenshots = ()
        if screen_run and screen_run[1] == head:
            screenshots = review_screens.download(top, item, *screen_run, tmp)
        elif not signoff_prompt and cfg["repo"] == "client" and repo.test_place(cfg) == "local":
            screenshots = review_screens.local(top, head)
        prompt = signoff_prompt or instructions(top, item, state, cfg, base, previous, tested, engine, prototype, screenshots)
        block = (Path(__file__).parents[1] / "templates" / "review.md").read_text(encoding="utf-8")
        if rules := plan_records.agents_section(top, "Review rules"):
            own = block.split("<!-- review-rules -->\n", 1)[1].split("\n<!-- ", 1)[0]
            prompt += "\n\n" + string.Template(own.strip()).substitute(review_rules=rules)
        if constitution := proof.constitution(top):
            own = block.split("<!-- constitution -->\n", 1)[1].split("\n<!-- ", 1)[0]
            prompt += "\n\n" + string.Template(own.strip()).substitute(constitution=constitution)
        tree, out = tmp / "tree", tmp / "review.json"
        saved = repo.forge_dir(top) / f"review-{item.replace('/', '-')}.json"
        saved.unlink(missing_ok=True)
        # Git's transport avoids copying an object store while another close changes it.
        repo.git("clone", "-q", "--no-local", str(top), str(tree), cwd=top)
        if remote and repo.git("rev-parse", "HEAD", cwd=tree) != head:
            raise repo.Refused("The branch changed while Forge prepared the Linux review.", f"forge close {item}")
        if hooks is not None:
            repo.git("config", "--local", "core.hooksPath", str(hooks), cwd=tree)
            repo.git("config", "--local", "core.fsmonitor", "false", cwd=tree)
        if signoff_prompt:
            if only is not None:
                review_base = repo.git("commit-tree", EMPTY_TREE, "-m", "Empty product review base",
                                       cwd=tree)
                excluded = set(repo.git("ls-files", "-z", cwd=tree).split("\0")) - {"", *product}
                if excluded:
                    command = ("git", "--literal-pathspecs", "rm", "-r", "-f", "-q",
                               "--ignore-unmatch", "--pathspec-from-file=-", "--pathspec-file-nul")
                    removed = repo.run(*command, cwd=tree,
                                       input="\0".join(sorted(excluded)) + "\0")
                    if removed.returncode:
                        raise subprocess.CalledProcessError(removed.returncode, command,
                                                            removed.stdout, removed.stderr)
            elif previous.get("commit"):
                repo.git("fetch", "-q", str(top), previous["commit"], cwd=tree)
                repo.git("read-tree", previous["commit"], cwd=tree)
                review_base = previous["commit"]
                changed = set(repo.git("diff", "--name-only", "-z", previous["commit"], head, cwd=tree).split("\0"))
                recheck = ({f["file"].replace("\\", "/") for f in score.open_findings(previous)} & set(product)) - changed
                if recheck:
                    repo.git("rm", "-f", "-q", "--cached", "--", *sorted(recheck), cwd=tree)
                    prompt += ("\n\nFiles with open earlier findings appear as additions so they remain review targets. "
                               "They already exist in the product. Re-check their earlier findings: " + ", ".join(sorted(recheck)))
                    review_base = repo.git("commit-tree", repo.git("write-tree", cwd=tree),
                                           "-p", previous["commit"], "-m", "Open sign-off findings", cwd=tree)
                if images is not None:
                    omitted = [name for name in repo.git("ls-files", "-z", cwd=tree).split("\0")
                               if Path(name).suffix.lower() in design.IMAGES and name not in images]
                    if omitted:
                        repo.git("rm", "-f", "-q", "--cached", "--", *omitted, cwd=tree)
                        review_base = repo.git("commit-tree", repo.git("write-tree", cwd=tree),
                                               "-p", review_base, "-m", "Previous sign-off without omitted images", cwd=tree)
                repo.git("read-tree", head, cwd=tree)
                # Keep bookkeeping identical to the base so it is not reviewed.
                repo.git("reset", "-q", previous["commit"], "--", ".factory", "plans", "docs/decisions", cwd=tree)
            else:
                review_base = repo.git("commit-tree", EMPTY_TREE, "-m", "Empty product review base", cwd=tree)
                repo.git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--",
                         ".factory", "plans", "docs/decisions", cwd=tree)
            if images is not None:
                omitted = [name for name in product if Path(name).suffix.lower() in design.IMAGES
                           and name not in images]
                if omitted:
                    repo.git("rm", "-q", "--cached", "--", *omitted, cwd=tree)
            snapshot = repo.git("commit-tree", repo.git("write-tree", cwd=tree), "-p", review_base,
                                "-m", "Product snapshot for sign-off", cwd=tree)
            repo.git("checkout", "-q", "-f", "--detach", snapshot, cwd=tree)
        else:
            # A replay can leave the recorded review commit outside every advertised ref.
            repo.git("fetch", "-q", str(top),
                     f"+refs/remotes/{base}:refs/remotes/{base}",
                     *([previous["commit"]] if previous.get("commit") else []), cwd=tree)
            conflict_base = merge_review.base(top, item, state, base, previous,
                                              blocking_level=blocking_level, before_coding=before_coding)
            review_base = conflict_base or previous.get("commit") or repo.git("rev-parse", base, cwd=tree)
            if conflict_base:
                repo.git("fetch", "-q", str(top), conflict_base, cwd=tree)
                snapshot = repo.git("commit-tree", repo.git("rev-parse", "HEAD^{tree}", cwd=tree),
                                    "-p", conflict_base, "-m", "Conflict repairs to review", cwd=tree)
                repo.git("checkout", "-q", "--detach", snapshot, cwd=tree)
            elif previous.get("commit"):
                merged_base = repo.git("merge-base", base, "HEAD", cwd=tree)
                if repo.git("merge-base", base, review_base, cwd=tree) != merged_base:
                    review_base = merged_base
        # Original commit IDs reuse the source checkout's immutable merge-base result.
        review_start = (repo.git("merge-base", review_base, "HEAD", cwd=tree) if signoff_prompt
                        else conflict_base or repo.git("merge-base", review_base, head, cwd=top))
        # Match the branch's current default-branch changes even when adoption has no saved base.
        adoption_base = (repo.git("merge-base", base, head, cwd=top)
                         if not signoff_prompt and state.get("kind") == "adopt" else "")
        summary, filtered_base = autoreview.hide_generated(
            tree, review_start, "HEAD",
            source=None if signoff_prompt else top, source_head="" if signoff_prompt else head,
            adoption=(adoption_base, cfg) if adoption_base else None)
        prompt += summary
        review_base = filtered_base or review_base
        # The worker brief's standards page, as rules; a prompt file keeps it out of argv.
        rules = block.split("<!-- standards -->\n", 1)[1].split("\n<!-- ", 1)[0]
        # The branch may track this path, even as a link out of the tree: drop it unfollowed,
        # then create the file afresh ("x" refuses anything still there).
        repo.git("rm", "-r", "-f", "-q", "--ignore-unmatch", "--", STANDARDS, cwd=tree)
        if screenshots:
            (tree / "forge-screens").mkdir()
            for path in screenshots:
                shutil.copyfile(path, tree / "forge-screens" / path.name)
        with (tree / STANDARDS).open("x", encoding="utf-8") as page:
            page.write(prompt if prototype or (signoff_prompt and only is not None) else
                       prompt + "\n\n" + string.Template(rules).substitute(
                           standards=(Path(__file__).parents[1] / "standards.md").read_text(
                               encoding="utf-8").strip()))
        findings, reason, engine = review_retry.run(
            tmp, tree, out, saved, review_base, top, item, cfg, engine, state.get("worker"),
            selected, light, prototype, bool(signoff_prompt), remote=remote,
            source=head, base=base_tip, paths=(STANDARDS, *(f"forge-screens/{path.name}" for path in screenshots)),
            round_number=round_number(top, item, state), helper=helper)
        if not signoff_prompt:
            autoreview.migration_floor(findings, top, f"origin/{repo.default_branch(top)}", head)
        result = {"findings": findings, "blocking_level": "P0" if light else "P1"}
        if not signoff_prompt or item == "client-signoff":
            history_priority = score.severity if signoff_prompt else score.priority
            history = state["signoff_history"] if signoff_prompt else _history(top, item, base, previous, state=state, bind=bound_review)
            settled = {score.identity(*key): reason for key, reason in
                       _settled(history, include_reworded=False).items()}
            # A settlement never covers a finding more serious than the settled ones (by scored priority).
            ceiling = {}
            for old in history:
                gone = {d["finding"] for d in old.get("dismissals", [])}
                for n, e in enumerate(old.get("findings", []), 1):
                    if n in gone or e.get("follow_up") or not score.holds(e):
                        ceiling[key] = min(ceiling.get(key := score.identity(e["file"], e["title"]), "P9"), history_priority(e))
            if item == "client-signoff":
                # The owner accepts the limitation in this version of the file,
                # independent of the next reviewer's wording. Edits reopen it.
                accepted = {}
                for old in history:
                    for dismissal in old.get("dismissals", []):
                        if not dismissal.get("accepted"):
                            continue
                        finding = old["findings"][dismissal["finding"] - 1]
                        path = finding["file"].replace("\\", "/")
                        commit = dismissal.get("accepted_commit", old["commit"])
                        if not repo.git("diff", "--name-only", commit, head, "--", path, cwd=top):
                            accepted[path] = "accepted by the owner: " + dismissal["because"]
                # Exact-title settlements must obey the same file lifetime and
                # must never turn a newly reported P0 into an accepted finding.
                settled = {key: reason for key, reason in settled.items()
                           if not reason.startswith("accepted by the owner:")}
                for finding in findings:
                    if finding["priority"] != "P0" and (accepted_reason := accepted.get(finding["file"].replace("\\", "/"))):
                        settled[score.identity(finding["file"], finding["title"])] = accepted_reason
                    elif finding["priority"] == "P0":
                        settled.pop(score.identity(finding["file"], finding["title"]), None)
            findings = [finding for finding in findings if history_priority(finding) == "P0" or not settled.get(
                score.identity(finding["file"], finding["title"]), "").startswith("fixed:")]
            if not signoff_prompt:
                autoreview.repair_findings(findings, previous, history)
                owned = noise.approved(top, item, task_info=((t := task(top, item))[0], t[2])) if "/" in item else set()
                findings = noise.drop(top, item, findings, previous, owned=owned)
                splits = {score.identity(f["file"], f["title"]): f for old in history
                          for f in old.get("findings", []) if score.split(f)}
                for finding in findings:
                    split = splits.get(score.identity(finding["file"], finding["title"]))
                    if split and score.priority(finding) >= score.priority({**split, "follow_up": ""}):
                        finding["follow_up"] = split["follow_up"]
            result.update(findings=findings, dismissals=[
                {"finding": number, "because": settlement.removeprefix("dismissed because "), "carried": True}
                for number, finding in enumerate(findings, 1)
                if (settlement := settled.get(key := score.identity(finding["file"], finding["title"]), ""))
                and (history_priority(finding) != "P0" or settlement.startswith("dismissed because "))
                and (history_priority(finding) == "P0" or history_priority(finding) >= ceiling.get(key, ""))
                and not (settlement.startswith("dismissed because ") and _cited_changed(
                    top, history, key, head, finding if history_priority(finding) == "P0" else None))])
            if not signoff_prompt:
                earlier_reworded = {
                    score.identity(f["file"], f["title"])
                    for old in history for d in old.get("dismissals", []) if d.get("reworded")
                    for f in (old["findings"][d["finding"] - 1],)
                }
                for number, finding in enumerate(findings, 1):
                    key = score.identity(finding["file"], finding["title"])
                    because = None if key in settled else _reworded_dismissal(top, history, head, finding)
                    if because:
                        result["dismissals"].append(
                            {"finding": number, "because": because, "carried": True, "reworded": True})
                    # A carried title belongs to an earlier finding even when its evidence changes.
                    if (because or key in earlier_reworded) and finding.get("follow_up") == autoreview.REPAIR_FOLLOWUP:
                        finding.pop("follow_up")
                bound_review(top, item, state, result)
        serious = blocking(result)
        if signoff_prompt or reason:
            identity = repo.record_event(top, item, "review result", commit=head, review_round=round_number(top, item, state),
                outcome="failed" if reason else "blocked" if serious else "clean",
                findings=None if reason else score.event_findings(result, {n for n, _ in serious}),
                **({"signoff": True} if signoff_prompt else {"cause": cause, "after_clean": after_clean, "mechanical": False}))
        else:
            identity = str(uuid.uuid4())
        if signoff_prompt:
            if reason:
                problem, action = "The sign-off review did not finish: " + reason + ".", "check Autoreview"
            elif serious and item != "client-signoff":
                problem = "Customer sign-off review found a blocking issue: " + "; ".join(
                    f["title"] for _, f in serious) + "."
                action = "fix the prototype"
            elif repo.git("rev-parse", "HEAD", cwd=top) != head or repo.git(
                    "status", "--porcelain", "--", "docs/product/BRIEF.md", *product, cwd=top):
                problem, action = "The prototype differs from the reviewed commit.", "commit the changes"
            else:
                return {"commit": head, **result}
            repo.refuse((problem, f'{action}, then forge decision accept client-signoff --by "<name>"'))
    base = repo.resolve_commit(top, base)
    return {"id": identity, "commit": head, "family": engine, **result, **({"event_recorded": True} if reason else {}),
            **{key: fingerprint(head, item, top, state, base, "P0" if light else "P1", findings,
                                branch_diff=key == "branch_diff") for key in ("changed", "branch_diff")}}


def record_event(top: Path, item: str, result: dict[str, Any], serious: list[tuple[int, dict[str, Any]]],
                 *, deferred: tuple[int | None, dict[str, Any]] | None = None) -> None:
    """Record a finalized review result or a disposition update on a reused review."""
    kind, fields = score.review_event(result, {n for n, _ in serious}, deferred=deferred)
    repo.record_event(top, item, kind, **fields)


def bound_review(top: Path, item: str, state: dict[str, Any], result: dict[str, Any],
                 commit: str | None = None) -> bool:
    """Classify new and saved findings against the item's approved work."""
    findings = result.get("findings", [])
    if not findings:
        return False

    approved = noise.approved(top, item, commit, task_info=((t := task(top, item, commit))[0], t[2])) if "/" in item else set()
    changed = False
    settings = repo.review_settings(top)
    kinds = {kind.strip().casefold() for kind in settings.get("always_block", [])}
    minimum = settings.get("added_work_min_gain", 3)
    for finding in findings:
        if score.split(finding):
            if finding.pop("required_done_when", False):
                changed = True
            continue
        if finding.get("follow_up") == score.RARE_REASON and score.floored(finding):
            finding.pop("follow_up")
            changed = True
        if score.holds(finding, "P0"):
            if finding.pop("follow_up", None):
                changed = True
            continue
        if score.pending(finding):
            continue
        title = re.sub(r"^\[P[0-3]\]\s*", "", finding["title"].strip())
        missed = re.match(r"Not done\s*:\s*(.*)", title, re.I)
        normalized = score.identity("", title)[1]
        plan_check = read_notes.PLAN_CHECK.match(normalized)
        if plan_check:
            missed = re.match(r"Not done\s*:\s*(.*)", normalized, re.I)
        approved_missed = missed and ("/" not in item or any(
            noise.covers(item, noise.sentence(missed[1])) for item in approved))
        must = score.MUST.match(title)
        raised = missed and any(p.search(finding["body"]) for p, _ in score.FLOORS[:2])
        constitution = (normalized.startswith("constitution: ") and score.holds(finding, result.get("blocking_level"))
                        and proof.constitution(top))
        if approved_missed or raised or constitution or (must and must[1].strip().casefold() in kinds):
            if not finding.get("required_done_when") or finding.get("follow_up"):
                finding["required_done_when"] = True
                finding.pop("follow_up", None)
                changed = True
            continue
        if finding.pop("required_done_when", False):
            changed = True
        if finding.get("follow_up") == autoreview.REPAIR_FOLLOWUP:
            continue
        reason = score.follow_up_reason(finding, missed=bool(missed), approved_missed=bool(approved_missed),
                                        minimum=minimum)
        if not reason and finding.get("follow_up", "").startswith(score.ADDED_WORK_REASONS):
            finding.pop("follow_up")
            changed = True
        if reason and finding.get("follow_up") != reason:
            finding["follow_up"] = reason
            changed = True
    kept = [d for d in result.get("dismissals", []) if not score.clear_dismissal(d, findings[d["finding"] - 1])]
    if kept != result.get("dismissals", []):
        result["dismissals"] = kept
        changed = True
    return changed
