"""forge-pr-check: the required pull request check, run from a checkout of the base branch.

Policy and config come from the base checkout. The pull request head is data only: its files are
read through git and never run, imported or checked out.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from fnmatch import fnmatch
from pathlib import Path
from typing import Any
from urllib.parse import quote

from forge import review
from forge.workflows import repo_runtime as repo
from forge.workflows import resources
from forge.workflows.selection import REVIEW_WORKFLOW_PATH, WORKFLOW_PATH

REFUSALS = {
    "outside_branch": ('This branch was not started by Forge, so it cannot merge. '
                       'Redo the change with forge fix start "<why>" --done "<done when>" '
                       'and copy the commits there.', ""),
    "usage": ("forge hook pr-check needs the pull request's --base, --head and --branch.",
              "forge hook pr-check --base <base commit> --head <head commit> --branch <branch>"),
    "not_started": ("Forge did not start {branch}: no task or fix at its head is on that branch.",
                    'forge fix start "<why>" --done "<done when>"'),
    "fix_line": ("The fix on {branch} has no {line} line.",
                 'forge fix start "<why>" --done "<done when>"'),
    "promote": ("The fix on {branch} {problem}, and has no allow-large reason.",
                'forge story new <KEY> --from-fix {fix} (or, with the human\'s permission, '
                'forge fix allow-large "<reason>")'),
    "not_reviewed": ("The committed review at the head of {branch} is {problem}.",
                     "forge close {item}"),
    "story_doc": ("{problem}", "fix the story doc, then forge read <KEY>"),
    "stacked": ("{item} builds on {parent}; Forge checks its pull request once it targets {default}.",
                "forge close {item}"),
}
CODE_LIMIT = 5
CI_SETUP_PATH = resources.CI_SETUP_PATH
CI_SETUP_STEP = "      - uses: ./.github/actions/forge-setup\n"
CI_SETUP = resources.CI_SETUP
WORKFLOW_DIGEST = resources.WORKFLOW_DIGEST
workflow_digest = resources.workflow_digest


from forge.workflows.prcheck_ships import (
    WORKFLOW,
    REVIEW_WORKFLOW,
    QUEUE_REVIEW,
    REPAIR_LAUNCH,
    QUEUE_RELEASE,
    CHOOSE,
    ships,
)


workflow_entries = resources.workflow_entries


removed_entries = resources.removed_entries


def pr_check(args: argparse.Namespace) -> int:
    # The workflow runs: forge hook pr-check --base <sha> --head <sha> --branch <head branch>
    given = dict(zip(args.args[::2], args.args[1::2]))
    if len(args.args) != 6 or set(given) != {"--base", "--head", "--branch"}:
        repo.refuse(REFUSALS["usage"])
    base, head, branch = given["--base"], given["--head"], given["--branch"]
    if not branch.startswith(("task/", "fix/", "story/", "forge/")):
        repo.refuse(REFUSALS["outside_branch"])
    top = repo.root()
    cfg = repo.config(top)  # the base checkout's forge.toml, never the head's
    item, state = _started(top, head, branch)
    if "/" in item and (parent := state.get("stacked_on")):
        from forge.git.item_records import merged as item_merged

        event = os.environ.get("GITHUB_EVENT_PATH")
        default = (json.loads(Path(event).read_text(encoding="utf-8"))["repository"]["default_branch"]
                   if event else repo.default_branch(top))
        if not item_merged(f"origin/{default}", parent, top):
            _mark_review_pending()
            repo.refuse(REFUSALS["stacked"], item=item, parent=parent, default=default)
    changed = repo.git("diff", "--name-only", f"{base}...{head}", cwd=top).splitlines()
    proof_base = base
    if "/" not in item:
        missing = [line for line, key in (("Why:", "why"), ("Done when:", "done_when"))
                   if not str(state.get(key) or "").strip()]
        if missing:
            repo.refuse(REFUSALS["fix_line"], branch=branch, line=" or ".join(missing))
        from forge.workflows import githooks

        fix_base = proof_base = githooks.fix_base(top, state, base, head)
        own = repo.git("diff", "--name-only", "--no-renames", fix_base, head, cwd=top).splitlines()
        problem = "" if state.get("allow_large") else promote_problem(
            own, cfg["interfaces"], top, fix_base, head)
        if problem:
            repo.refuse(REFUSALS["promote"], branch=branch, problem=problem, fix=item)
    from forge.workflows import plan_records as story, read_notes

    doc_problem = read_notes.check_pr_docs(top, head, changed)
    if doc_problem:
        repo.refuse(REFUSALS["story_doc"], problem=doc_problem)
    _check_specs(top, head, changed)
    if repo.test_place(cfg) == "ci":
        from forge.state import docskip
        from forge.workflows import proof

        passed, lines = proof.check(top, item, proof_base, "", ran=False, head=head)
        for line in lines:
            print(line, flush=True)
        if not passed:
            return 1
        if "tests" in cfg.get("checks", []):
            head_cfg = repo._config_text(story.show(top, head, "forge.toml") or "")
            if (docskip.only_docs(top, base, review.DOC_EXCLUDES,
                                  allow_settings=not head_cfg["always_test"], head=head)
                    and not docskip.names_plan_test(review.commit_paragraph(
                        top, proof_base, "Proof list:", head))):
                print(f"Done-when proof: {proof.CI_DOCS_ONLY}", flush=True)
    from forge import review_skip

    result = state.get("review")
    if isinstance(result, dict) and isinstance(result.get("findings"), list):
        review.bound_review(top, item, state, result, head)
    if not (isinstance(result, dict) and isinstance(result.get("findings"), list)
            and isinstance(result.get("dismissals"), list)):
        # Keep the command's refusal, but let the trusted workflow distinguish the first push.
        if result is None:
            _mark_review_pending()
        problem = "missing"
    elif not _on_branch(top, str(result.get("commit", "")), head):
        problem = "for a commit that isn't part of this branch"
    elif result.get("changed") != review.fingerprint(head, item, top, state, base,
                                                           diff_base=_review_base(top, head, base)):
        problem = "out of date: the product files or what the change must do changed after it"
    elif review.blocking(result):
        problem = "blocked by serious findings no one fixed or dismissed"
    elif mech_problem := review_skip.mechanical_problem(top, item, state, cfg, base, head, result):
        problem = mech_problem
    elif state.get("tests"):  # upgrade PRs run the previous release's check; CI's tests check covers them
        problem = "blocked by local tests that failed"
    else:
        print(f"forge-pr-check passed for {branch}.")
        return 0
    repo.refuse(REFUSALS["not_reviewed"], branch=branch, problem=problem, item=item)


def _mark_review_pending() -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with Path(path).open("a", encoding="utf-8") as output:
            output.write("review-pending=true\n")


def pull_request_test_base(top: Path, remote: str) -> str:
    """Keep the event base unless this checkout already includes a newer default branch."""
    event = os.environ.get("BASE_SHA", "")
    if not event:
        return remote
    if not re.fullmatch(r"[0-9a-f]{40}", event):
        reason = "the value must have 40 lowercase hexadecimal characters"
    elif repo.run("git", "cat-file", "-t", event, cwd=top).stdout.strip() != "commit":
        reason = "the commit is missing from this checkout"
    elif not _on_branch(top, event, "HEAD"):
        reason = "the commit is outside the history of HEAD"
    else:
        merged = _review_base(top, "HEAD", event)
        return merged if _on_branch(top, event, merged) else event
    print(f"Ignoring BASE_SHA because {reason}. Using the merge base with {remote}.", flush=True)
    return remote


def _review_base(top: Path, head: str, event_base: str) -> str:
    """The base close reviewed against: the newest default-branch commit the head contains. The
    event's base can be older than a default-branch commit the branch already merged."""
    try:
        return repo.git("merge-base", head, f"origin/{repo.default_branch(top)}", cwd=top)
    except subprocess.CalledProcessError:
        return event_base


def _check_specs(top: Path, head: str, changed: list[str]) -> None:
    """Refuse an unconfirmed spec at head whose latest round of cold read had findings or which
    changed after it. A draft with no cold read yet, and a confirmed spec, keep today's rules."""
    from forge.workflows import plan_records, read_notes

    for path in dict.fromkeys(re.sub(r"\.read\.md$", ".md", path) for path in changed):
        slug = re.fullmatch(r"docs/specs/([a-z0-9]+(?:-[a-z0-9]+)*)\.md", path)
        text = plan_records.show(top, head, path) if slug else None
        notes = plan_records.show(top, head, f"docs/specs/{slug[1]}.read.md") if text is not None else None
        if notes is not None and read_notes._record(text)[0].get("status") != "confirmed":
            read_notes.gate(slug[1], path, notes, repo.git("rev-parse", f"{head}:{path}", cwd=top))


def promote_problem(changed: list[str], interfaces: list[str], top: Path, base: str,
                    head: str) -> str:
    """Why a fix must become a story, or "": it touches an interfaces path, or more than five code
    files. Markdown, .factory/, plans/, test files and forge sync's own output never count toward
    the five."""
    code = [path for path in changed
            if not path.lower().endswith(".md") and not path.startswith(review.BOOKKEEPING)]
    for path in code:
        # "/" + path lets "**/routes/**" match a top-level routes/ folder too.
        if any(fnmatch(path, pattern) or fnmatch("/" + path, pattern) for pattern in interfaces):
            return f"changes the interface path {path}"
    from forge.workflows import plan_records
    from forge.workflows import sync_output as sync

    tests = repo.git("diff", "--name-only", "--no-renames", base, head, "--", *repo.TEST_PATHS, cwd=top)
    generated = repo.generated_files(top, code, head)
    code = [path for path in code if path not in tests.splitlines() and path not in generated]
    if len(code) > CODE_LIMIT:
        # Sync's output for the forge.toml the change pins: an upgrade's check runs that release.
        cfg = repo._config_text(plan_records.show(top, head, "forge.toml") or "")
        output = sync.synced(top, cfg, base, head, code)
        code = [path for path in code if path not in output]
    if len(code) > CODE_LIMIT:
        return f"changes {len(code)} code files, over the limit of {CODE_LIMIT}"
    return ""


def _on_branch(top: Path, commit: str, head: str) -> bool:
    """The reviewed commit is the head or one of its ancestors. It is read from the head, so it
    must look like a commit id before it goes near git."""
    return bool(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit)) and repo.run(
        "git", "merge-base", "--is-ancestor", commit, head, cwd=top).returncode == 0


def _started(top: Path, head: str, branch: str) -> tuple[str, dict[str, Any]]:
    """The task or fix whose state at head names this branch."""
    # ponytail: reads every task and fix state at the head, one git call each; batch them
    # (git cat-file --batch) when a repo holds thousands.
    from forge.workflows import plan_records

    listing = repo.git("ls-tree", "-r", "-z", "--name-only", head, "--", ".factory/stories",
                       ".factory/fixes", cwd=top)
    for path in listing.split("\0"):
        match = re.fullmatch(r"\.factory/(?:stories/([^/]+)/tasks/([^/]+)|fixes/([^/]+))\.json",
                             path)
        if not match:
            continue
        state = plan_records.json_of(plan_records.show(top, head, path))
        if state.get("branch") == branch:
            return (f"{match[1]}/{match[2]}" if match[1] else match[3]), state
    repo.refuse(REFUSALS["not_started"], branch=branch)


COMMANDS = [{
    "words": "hook pr-check", "run": "pr_check", "changes_state": False,
    "help": "The required forge-pr-check, run from the base branch",
    "args": [], "position": 290,
    "listing": "| `forge hook pr-check` | The required `forge-pr-check`, run in CI from the base branch |",
}]
