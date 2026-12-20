"""Shared routine-repair eligibility for background land and resumed stops."""
from __future__ import annotations

import argparse
import os
import re
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from forge import (
    codex, owner_choices, proof, review, review_skip, story,
)
from forge.workflows import checks, close_remote, land_outcome, merge_checks, refusals, repo_runtime as repo, task_records as task

BLOCKED_MERGE = "Your local changes to the following files would be overwritten by merge:"


@dataclass(frozen=True)
class Repair:
    kind: str
    what: str
    brief: str
    conflict_base: str = ""
    plan_text: str = ""
    plan_doc: str = ""


def enabled(item: str, *, queued: bool = False) -> bool:
    """Only a single-item runner land child with a result request uses the new repair routes."""
    return bool(land_outcome.requested(item) and not queued)


def authorized(top: Path, item: str, state: dict[str, Any]) -> bool:
    """True when the item is authorized for routine repair (fixes, or verified started tasks)."""
    return "/" not in item or verified_plan(top, item, state) is not None


def conflict_base(top: Path, item: str, default: str) -> str | None:
    """Give land one repair round against each published default commit."""
    base = repo.git("rev-parse", f"origin/{default}", cwd=top)
    attempted = ((repo.read_state(item, top) or {}).get("land") or {}).get("conflict")
    return base if base != attempted else None


def can_repair_conflict(top: Path, item: str, default: str, error: repo.Refused,
                        args: argparse.Namespace) -> bool:
    """True when land will send this default-branch conflict to the builder instead of waiting."""
    if getattr(args, "words", None) != "land" or conflict_base(top, item, default) is None:
        return False
    runner_child = enabled(item, queued=hasattr(args, "check_slot"))
    if runner_child and not authorized(top, item, repo.read_state(item, top) or {}):
        return False
    if error.entry is close_remote.REFUSALS["conflict"]:
        return True
    return error.entry is close_remote.REFUSALS["replay_conflict"] and runner_child


def blocked_merge_refusal(top: Path, item: str, command: str, stderr: str) -> repo.Refused | None:
    """Format the refusal when uncommitted files block a git merge."""
    if BLOCKED_MERGE not in stderr:
        return None
    status = repo.git("status", "--porcelain", "-uno", cwd=top)
    files = "\n".join(f"  {line[3:]}" for line in status.splitlines())
    return repo.Refused(
        f"Uncommitted files block the merge from the default branch for {item}:\n{files}",
        f"Commit the changes or hand back the round, then run forge {command} {repo.quote(item)}",
    )


def blocked_merge_note(top: Path, default: str) -> tuple[str, str]:
    """Instructions for a repair round when uncommitted approved edits block git merge."""
    incoming = repo.git("rev-parse", f"origin/{default}", cwd=top)
    first = (
        f"First, review and commit your approved uncommitted edits (leaving any unrelated or "
        f"out-of-scope files untouched), then finish the merge of origin/{default}: "
        f"run git merge {incoming}, resolve any conflicts, and commit it before other work.\n\n"
    )
    return first, incoming


def prepare_merge(top: Path, item: str, default: str, command: str,
                  allow_blocked_merge: bool = False) -> tuple[str, str]:
    """Merge default before a worker round, returning conflict or blocked-merge instructions."""
    from forge.workflows import merge_timings

    merged = repo.run("git", "merge", "-q", "--no-edit", f"origin/{default}", cwd=top,
                      env={**os.environ, "LC_ALL": "C"})
    if not merged.returncode or merge_timings.resolve(top):
        return "", ""
    if not repo.merge_open(top):
        if allow_blocked_merge and BLOCKED_MERGE in merged.stderr:
            return blocked_merge_note(top, default)
        if error := blocked_merge_refusal(top, item, command, merged.stderr):
            raise error
        merged.check_returncode()
    # Round records cannot commit during an unfinished merge. The full brief retries it.
    files = repo.git("diff", "--name-only", "--diff-filter=U", "-z", cwd=top).rstrip("\0").split("\0")
    incoming = repo.git("rev-parse", "MERGE_HEAD", cwd=top)
    repo.git("merge", "--abort", cwd=top)
    first = (f"First, finish the merge of origin/{default}: run git merge {incoming}, "
             "resolve conflicts, and commit it before other work.\n"
             f"Conflicting files: {', '.join(files)}\n\n")
    return first, incoming


def fix_record(path: str) -> bool:
    """True for Forge bookkeeping paths that never count as a fix's product change."""
    return path == refusals.TASK_IDEAS or path.startswith((".factory/", "plans/spotted"))


def _scope_text(spec: dict[str, Any] | None, state: dict[str, Any]) -> str:
    if spec and spec.get("scope"):
        return ", ".join(spec["scope"])
    if state.get("scope"):
        return ", ".join(state["scope"])
    return ""


def _preserve_note(unrelated: list[str]) -> str:
    if not unrelated:
        return ""
    lines = "\n".join(f"- `{path}`" for path in unrelated)
    return (
        "\nOut-of-scope or unrelated uncommitted files (leave these untouched; "
        f"never clean, discard or include them in your commit):\n{lines}\n"
    )


def _approved_note(approved: list[str]) -> str:
    if not approved:
        return ""
    lines = "\n".join(f"- `{path}`" for path in approved)
    return f"\nApproved uncommitted files available in the checkout:\n{lines}\n"


def _scope_note(spec: dict[str, Any] | None, state: dict[str, Any]) -> str:
    scope = _scope_text(spec, state)
    return f"\nApproved scope: {scope}\n" if scope else ""


def _normalized_scope(scope: list[str]) -> list[str]:
    entries = []
    for raw in scope:
        entry = re.split(r"[`\s]", raw.strip(" `"))[0].replace("\\", "/")
        if entry and entry not in ("—", "-"):
            entries.append(entry)
    return entries


def _matches_scope(path: str, scope: list[str]) -> bool:
    normalized = path.replace("\\", "/")
    for entry in _normalized_scope(scope):
        if any(ch in entry for ch in "*?["):
            if fnmatch(normalized, entry):
                return True
        elif entry.endswith("/"):
            if normalized.startswith(entry):
                return True
        elif normalized == entry or normalized.startswith(entry + "/"):
            return True
    return False


def _plan_settings_allowed(parsed: dict[str, Any], spec: dict[str, Any]) -> bool:
    covers = set(spec.get("covers") or ())
    done = "\n".join(story.item(parsed, n, True) for n in parsed["done"] if n in covers)
    return "forge.toml" in done


def _started_plan(top: Path, item: str, doc_rel: str) -> tuple[str, dict[str, Any]] | None:
    """Read the story plan and started part row from the task's start commit."""
    _, part = item.split("/", 1)
    start = repo.git("log", "-1", "--diff-filter=A", "--format=%H", "--", repo.state_path(item), cwd=top)
    if not start:
        return None
    start_text = story.show(top, start, doc_rel)
    if start_text is None:
        return None
    try:
        parsed = story.parse(start_text)
    except ValueError:
        return None
    spec = next((row for row in parsed["tasks"] if row["id"] == part), None)
    if spec is None or not _normalized_scope(spec.get("scope") or []):
        return None
    return start_text, spec


def verified_plan(top: Path, item: str, state: dict[str, Any]) -> tuple[str, dict[str, Any], str] | None:
    """Verify the current approved plan from Forge's normal story source for a started task."""
    if "/" not in item:
        return None
    key, part = item.split("/", 1)
    doc_rel = f"plans/{key}.md"
    source = story.plan_ref(top, key)
    text = story.show(top, source, doc_rel)
    if text is None:
        return None
    story_state = story.state_of(top, key, source)
    if story_state.get("status") == "dropped":
        return None
    approved = (story_state.get("approval") or {}).get("hash")
    if not approved or approved != task.approval_hash(text):
        return None
    planning = story.stories_here(top).get(key)
    if planning and approved != task.approval_hash(story._text(planning / doc_rel)):  # pyright: ignore[reportPrivateUsage] -- match worker._approval reading the local story worktree doc
        return None
    try:
        parsed = story.parse(text)
    except ValueError:
        return None
    spec = next((row for row in parsed["tasks"] if row["id"] == part), None)
    if spec is None or not _normalized_scope(spec.get("scope") or []):
        return None
    started = _started_plan(top, item, doc_rel)
    if started is None:
        return None
    start_text, start_spec = started
    if (task.approval_hash(start_text) != approved
            or set(_normalized_scope(spec["scope"])) != set(_normalized_scope(start_spec["scope"]))
            or set(spec.get("covers") or ()) != set(start_spec.get("covers") or ())):
        return None
    assigned = task.developer(spec) or task.owner(text)
    if assigned:
        login = task.github_login(top, warn=False)
        if not login or assigned.casefold() != login.casefold():
            return None
    default = repo.default_branch(top)
    if (state.get("kind") != "adopt"
            and repo.git("diff", f"origin/{default}...HEAD", "--", "forge.toml", cwd=top)):
        head_cfg = repo.git("show", "HEAD:forge.toml", cwd=top)
        base_cfg = repo.git("show", f"origin/{default}:forge.toml", cwd=top)
        if not _plan_settings_allowed(parsed, spec) and not review_skip.generated_settings(
                item, state, base_cfg, head_cfg):
            return None
    return text, spec, doc_rel


def _uncommitted_paths(top: Path) -> list[str]:
    entries = iter(repo.run("git", "status", "--porcelain", "-z", "--no-renames",
                            "--untracked-files=all", cwd=top).stdout.split("\0"))
    paths: list[str] = []
    for entry in entries:
        if not entry:
            continue
        code, path = entry[:2], entry[3:]
        if "R" in code or "C" in code:
            next(entries, "")
        if path:
            paths.append(path)
    return paths


def _fix_committed_paths(top: Path) -> set[str]:
    default = repo.default_branch(top)
    baseline = repo.git("merge-base", f"origin/{default}", "HEAD", cwd=top)
    if not baseline:
        return set()
    return {
        path for path in repo.git("diff", "--name-only", "-z", "--no-renames",
                                  "--diff-filter=d", baseline, "HEAD", cwd=top).split("\0")
        if path and not fix_record(path)
    }


def classify_uncommitted(top: Path, item: str, state: dict[str, Any], *,
                         spec: dict[str, Any] | None = None,
                         parsed_plan: dict[str, Any] | None = None) -> tuple[list[str], list[str]]:
    """Split uncommitted files into approved item work and out-of-scope or unrelated edits."""
    paths = _uncommitted_paths(top)
    if not paths:
        return [], []
    owner_recs = review.owner_records(state)
    visible = [path for path in paths if not (fix_record(path) and path not in owner_recs)]
    if not visible:
        return [], []
    try:
        settings_ok = task.settings_allowed(item, top, state)
    except (OSError, ValueError, repo.Refused):
        settings_ok = bool(parsed_plan and spec and _plan_settings_allowed(parsed_plan, spec))
    if "/" in item and spec is None:
        verified = verified_plan(top, item, state)
        spec = verified[1] if verified else None
    try:
        started = task._started(story.landed_ref(top))
    except Exception:
        return [], visible
    other_scopes = [owned for other, scopes in started.items() if other != item for owned in scopes]
    fix_committed = _fix_committed_paths(top) if "/" not in item and not state.get("scope") else set()
    approved, unrelated = [], []
    for path in visible:
        if path == "forge.toml" and not settings_ok:
            unrelated.append(path)
            continue
        if any(task._overlap(path, owned) for owned in other_scopes):
            unrelated.append(path)
            continue
        if "/" in item:
            if spec and _matches_scope(path, spec.get("scope") or []):
                approved.append(path)
            else:
                unrelated.append(path)
        elif state.get("scope"):
            if _matches_scope(path, state["scope"]):
                approved.append(path)
            else:
                unrelated.append(path)
        elif path in fix_committed or path in owner_recs:
            approved.append(path)
        else:
            unrelated.append(path)
    return approved, unrelated


def _safe_plan_path(top: Path, doc_rel: str) -> bool:
    """Reject symlinked plan paths in git HEAD or on disk (including parent directories)."""
    ls = repo.run("git", "ls-tree", "HEAD", "--", doc_rel, cwd=top).stdout.strip()
    if ls and ls.split()[0] == "120000":
        return False
    current = top
    for part in Path(doc_rel).parts:
        current = current / part
        if current.is_symlink():
            return False
    try:
        (top / doc_rel).resolve().relative_to(top.resolve())
    except ValueError:
        return False
    return True


def _strip_part_row(text: str, part: str) -> str:
    pattern = re.compile(rf"(?m)^\|\s*`?{re.escape(part)}`?\s*\|.*(?:\n|\Z)")
    return pattern.sub("", text.replace("\r\n", "\n"))


def _plan_has_unrelated_branch_edits(start_text: str, source_text: str,
                                     head_text: str | None, part: str) -> bool:
    """True when HEAD's plan contains committed changes outside this started part's row."""
    if head_text is None:
        return False
    normalized_head = head_text.replace("\r\n", "\n")
    if normalized_head == start_text.replace("\r\n", "\n"):
        return False
    stripped_head = _strip_part_row(normalized_head, part)
    return stripped_head not in (_strip_part_row(start_text, part), _strip_part_row(source_text, part))


def _checkout_plan_damaged(top: Path, item: str, doc_rel: str, approved_hash: str) -> bool:
    """True when the checkout's committed or on-disk plan lacks a valid approved row for item."""
    _, part = item.split("/", 1)
    head_text = story.show(top, "HEAD", doc_rel)
    disk_path = top / doc_rel
    disk_text = disk_path.read_text(encoding="utf-8") if disk_path.is_file() else None
    for copy in (head_text, disk_text):
        if copy is None:
            return True
        try:
            parsed = story.parse(copy)
        except ValueError:
            return True
        if not any(row["id"] == part and _normalized_scope(row.get("scope") or []) for row in parsed["tasks"]):
            return True
        if task.approval_hash(copy) != approved_hash:
            return True
    return False


def check_missing_row(top: Path, item: str, state: dict[str, Any]) -> Repair | None:
    """Verify whether a missing or damaged checkout Tasks row can be repaired from the plan."""
    if "/" not in item or repo.merge_open(top):
        return None
    key, part = item.split("/", 1)
    doc_rel = f"plans/{key}.md"
    if not _safe_plan_path(top, doc_rel) or repo.git("status", "--porcelain", "--", doc_rel, cwd=top):
        return None
    verified = verified_plan(top, item, state)
    if verified is None:
        return None
    text, spec, doc_rel = verified
    if not _checkout_plan_damaged(top, item, doc_rel, task.approval_hash(text)):
        return None
    started = _started_plan(top, item, doc_rel)
    if started is None:
        return None
    head_text = story.show(top, "HEAD", doc_rel)
    if _plan_has_unrelated_branch_edits(started[0], text, head_text, part):
        return None
    parsed = story.parse(text)
    approved, unrelated = classify_uncommitted(top, item, state, spec=spec, parsed_plan=parsed)
    brief = (
        f"## Routine repair: restored approved story plan\n\n"
        f"Forge restored `{doc_rel}` from the current approved plan so this started part's "
        f"Tasks row is intact. Verify your work against the approved plan, run the required "
        f"checks and commit any remaining approved changes.\n"
        f"{_scope_note(spec, state)}{_approved_note(approved)}{_preserve_note(unrelated)}"
    )
    return Repair("missing_row", "the stale story plan", brief, plan_text=text, plan_doc=doc_rel)


def apply_plan_repair(top: Path, item: str, repair: Repair) -> None:
    """Restore only the verified story plan file, preserving all other worktree changes."""
    if not _safe_plan_path(top, repair.plan_doc):
        raise repo.Refused(f"Forge refused to overwrite symlinked story plan {repair.plan_doc}.",
                           f"check {repair.plan_doc}, then forge close {item}")
    path = top / repair.plan_doc
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(repair.plan_text)
    repo.commit_state(f"Restore approved plan for {item}", repair.plan_doc, top=top)


def check_uncommitted(top: Path, item: str, state: dict[str, Any], *,
                      blocked_merge: bool = False) -> Repair | None:
    """Check whether uncommitted work in the checkout includes approved edits for the builder."""
    if repo.merge_open(top):
        return None
    spec = None
    parsed = None
    if "/" in item:
        verified = verified_plan(top, item, state)
        if verified is None:
            return None
        spec = verified[1]
        parsed = story.parse(verified[0])
    approved, unrelated = classify_uncommitted(top, item, state, spec=spec, parsed_plan=parsed)
    if not approved:
        return None
    lead = ("Uncommitted approved edits blocked merging the default branch."
            if blocked_merge else "Approved work was left uncommitted in this checkout.")
    brief = (
        f"## Routine repair: uncommitted work\n\n"
        f"{lead} Review the staged, unstaged and untracked files below, finish and commit only "
        f"the approved work, and run the required checks.\n"
        f"{_scope_note(spec, state)}{_approved_note(approved)}{_preserve_note(unrelated)}"
    )
    return Repair("uncommitted", "the uncommitted changes", brief)


def check_empty_branch(top: Path, item: str, state: dict[str, Any]) -> Repair | None:
    """Check whether an empty or records-only branch can return to the builder."""
    if repo.merge_open(top):
        return None
    spec = None
    parsed = None
    if "/" in item:
        verified = verified_plan(top, item, state)
        if verified is None:
            return None
        spec = verified[1]
        parsed = story.parse(verified[0])
    approved, unrelated = classify_uncommitted(top, item, state, spec=spec, parsed_plan=parsed)
    brief = (
        "## Routine repair: unfinished branch\n\n"
        "No approved work is committed on this branch yet. Build and commit the approved change "
        "(including any approved uncommitted files already in the checkout) and run the required checks.\n"
        f"{_scope_note(spec, state)}{_approved_note(approved)}{_preserve_note(unrelated)}"
    )
    return Repair("empty", "the unfinished branch", brief)


def check_failing_checks(top: Path, item: str, state: dict[str, Any],
                         failing: list[tuple[str, str]], *, retest: str = "") -> Repair | None:
    """Check whether failed branch checks have actionable evidence for the builder."""
    if not failing and not retest.strip():
        return None
    spec = None
    if "/" in item:
        verified = verified_plan(top, item, state)
        if verified is None:
            return None
        spec = verified[1]
    names = ", ".join(name for name, _ in failing) if failing else ""
    parts = ["## Routine repair: failing checks\n"]
    if names:
        parts.append(f"Failing branch checks: {names}.\n")
    if retest.strip():
        parts.append(f"\nCombined retest failure:\n```text\n{retest.strip()}\n```\n")
    if scope := _scope_note(spec, state):
        parts.append(scope)
    return Repair("checks", "the failing checks", "".join(parts))


def from_refusal(top: Path, item: str, state: dict[str, Any], error: repo.Refused, *,
                 failing: list[tuple[str, str]] = (), default: str = "") -> Repair | None:
    """Classify a refusal inside a background runner land child."""
    from forge.workflows import agent_tools as worker, stop_records

    if error.entry in (close_remote.REFUSALS["conflict"], close_remote.REFUSALS["replay_conflict"]):
        if not authorized(top, item, state):
            return None
        base = conflict_base(top, item, default or repo.default_branch(top))
        return Repair("conflict", "the merge conflict", "", conflict_base=base) if base else None
    if error.entry is checks.REFUSALS["red"]:
        return check_failing_checks(top, item, state, list(failing))
    if error.entry is merge_checks.REFUSALS["retest_failed"]:
        return check_failing_checks(top, item, state, [], retest=str(error).split("\nNext: ")[0])
    if error.entry is merge_checks.REFUSALS["dirty_retest"]:
        return check_uncommitted(top, item, state)
    if error.entry in (close_remote.REFUSALS["empty_branch"], refusals.TASK["records_only_fix"],
                       refusals.TASK["empty_fix_unverified"]):
        return check_empty_branch(top, item, state)
    if error.entry in (review.REFUSALS["bad_doc"], story.REFUSALS["bad_doc"],
                       refusals.TASK["no_task"], worker.WORKER_REFUSALS["brief"]):
        return check_missing_row(top, item, state)
    if error.entry is close_remote.REFUSALS["tests_failed"] and proof.uncommitted(top):
        return check_uncommitted(top, item, state)
    return None


def eligible(top: Path, item: str, state: dict[str, Any] | None = None) -> Repair | None:
    """Shared eligibility check for resuming a parked owner stop after upgrade."""
    from forge.workflows import agent_tools as worker, stop_records

    state = state if state is not None else (repo.read_state(item, top) or {})
    if not state or repo.merge_open(top):
        return None
    if state.get("stop") or codex.record(top, item).get("question"):
        return None
    fix = state.get("main_red_fix")
    if fix and fix != "released":
        return None
    saved = state.get("land") or {}
    rounds = (saved.get("rounds", 0)
              if state.get("status") != "ready" and saved.get("stop") == state.get("stop") else 0)
    can_round = rounds < 1 or owner_choices.policy_pending(state)
    if can_round and (repair := check_missing_row(top, item, state)):
        return repair
    if can_round and (repair := check_uncommitted(top, item, state)):
        return repair
    default = repo.default_branch(top)
    target = f"origin/{default}"
    if (authorized(top, item, state)
            and repo.run("git", "merge-base", "--is-ancestor", target, "HEAD", cwd=top).returncode):
        trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages", "HEAD", target, cwd=top)
        if trial.returncode == 1 and (base := conflict_base(top, item, default)):
            return Repair("conflict", "the merge conflict", "", conflict_base=base)
    if can_round:
        baseline = repo.git("merge-base", target, "HEAD", cwd=top)
        files = [path for path in repo.git("diff", "--name-only", "-z", "--no-renames",
                                           baseline, "HEAD", cwd=top).split("\0") if path]
        if state.get("kind") == "fix":
            decisions = review.owner_decisions(top, baseline, files, state)
            if not decisions and all(fix_record(path) for path in files):
                from forge.workflows.close_remote import fix_change_sources
                sources = fix_change_sources(top, state, target, fix_record)
                verified_on_default = bool(sources) and not any(
                    repo.run("git", "--literal-pathspecs", "diff", "--quiet", commit, target,
                             "--", path, cwd=top).returncode for path, commit in sources.items())
                if not verified_on_default:
                    return check_empty_branch(top, item, state)
        elif "/" in item and all(path.startswith(review.BOOKKEEPING) for path in files):
            if repair := check_empty_branch(top, item, state):
                return repair
        if state.get("tests"):
            return check_failing_checks(top, item, state, [], retest=str(state["tests"]))
        if branch := state.get("branch"):
            if failing := stop_records._failing(branch):
                return check_failing_checks(top, item, state, failing)
    return None
