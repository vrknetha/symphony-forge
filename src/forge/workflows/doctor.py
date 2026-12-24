"""Check Forge's tools, generated files, hooks, CI and Codex trust; repair safe drift with --fix."""
from __future__ import annotations
import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from contextlib import suppress
from datetime import datetime, timedelta
from itertools import islice
from pathlib import Path
from typing import Any, Iterable

from forge import __version__, checks, review
from forge.workflows import repo_runtime as repo
from forge.workflows import agent_tools, antigravity, codex, design_skills, init, owner_choices, quicktest, run_records, task
from forge.workflows import lane_state as machine
from forge.workflows import sync_output as sync
from forge.workflows import plan_records

COMMANDS = [{"words": "doctor", "run": "doctor", "changes_state": False,
    "help": "Check tools, versions, hooks, adapter drift and the named CI checks", "args": [(('--fix',), {"action": "store_true", "help":
              "repair what doctor safely can: the pinned Forge, the agent SDKs, the git hooks, "
              "the folders of finished work and the files forge sync writes"})], "position": 30,
    "listing": "| `forge doctor` | Checks tools, versions, hooks, generated-file drift and CI; one row per problem, each with a fix; `--fix` repairs what it safely can |",
}]
REFUSALS = {"problems": ("forge doctor found {count} problem(s); each row above gives its fix.", "forge doctor")}
INSTALL = {"git": "install git from https://git-scm.com/downloads", "gh": "install gh from https://cli.github.com",
    "codex": "npm install -g @openai/codex",
    "uv": "curl -LsSf https://astral.sh/uv/install.sh | sh", "claude": "npm install -g @anthropic-ai/claude-code",
    "impeccable": "npx skills add pbakaus/impeccable -g",
    "emil-design-eng": "npx --yes skills add emilkowalski/skills --skill emil-design-eng -g --yes",
    "autoreview": (f"install skills/autoreview from https://github.com/openclaw/agent-skills at "
                   f"{review.AUTOREVIEW_PIN} into {review.HELPERS[0].parents[1]} or " f"{review.HELPERS[1].parents[1]}")}
REPAIR = "forge doctor --fix"
WHY = "Bring the files Forge writes for Claude Code and Codex up to date"
DONE = "The files match what forge sync writes for the pinned Forge"
HAND = "move your change out of this file, since forge sync rewrites it, then forge doctor --fix"
SAMPLES = {"SessionStart": {"source": "startup"}, "PreToolUse": {"tool_name": "Bash", "tool_input": {"command": "git status"}},
    "PostToolUse": {"tool_name": "forge-doctor", "tool_input": {}, "tool_response": {}}}
BARE_PATH = "/usr/bin:/bin"
def _forge_hooks(text: str) -> list[tuple[str, str]]:
    try:
        hooks = json.loads(text or "{}").get("hooks", {})
        return [(event, hook["command"]) for event, groups in hooks.items() for group in groups
                for hook in group.get("hooks", []) if sync.FORGE_COMMAND.search(hook.get("command", ""))]
    except (ValueError, AttributeError, TypeError, KeyError): return []
_codex_trust = codex._codex_trust
saved_commit = run_records.saved_commit
_removable = task._removable
_ancestor_pids = run_records._ancestor_pids
_is_ancestor_cat_file = run_records._is_ancestor_cat_file
_checkout_in_use = run_records._checkout_in_use
_remove_finished = task._remove_finished
def _last(done: subprocess.CompletedProcess[str] | Exception) -> str:
    if not isinstance(done, (subprocess.CompletedProcess, subprocess.CalledProcessError)): return str(done).partition("\nNext: ")[0]
    return ((done.stderr or "").strip() or (done.stdout or "").strip() or f"exit code {done.returncode}").splitlines()[-1]
def _prs(top: Path, branch: str, *options: str) -> Any:
    done = repo.run("gh", "pr", "list", "--head", branch, "--state", "all", *options, cwd=top)
    try: return json.loads(done.stdout) if done.returncode == 0 else None
    except ValueError: return None
def _files_fix_finished(top: Path, branch: str) -> bool:
    prs = _prs(top, branch, "--json", "state") if shutil.which("gh") else None
    return isinstance(prs, list) and any(isinstance(pr, dict) and pr.get("state") in ("MERGED", "CLOSED") for pr in prs)
def _open_files_fix(top: Path) -> str: return next((branch for branch in repo.git("for-each-ref", "--format=%(refname:short)",
                 "refs/heads/fix/forge-files-*", cwd=top).splitlines() if not _files_fix_finished(top, branch)), "")
def _cleanup_prs(gh: str, top: Path, branches: Iterable[str]) -> list[tuple[str, dict[str, Any]]]:
    pending: dict[str, str | None] = dict.fromkeys(branches)
    prs = []
    while pending:
        batch = {f"head_{branch.encode().hex()}": (branch, cursor)
                 for branch, cursor in islice(pending.items(), 150)}
        fields = [
            f"{alias}: pullRequests(first: 25, headRefName: {json.dumps(branch, ensure_ascii=False)}, "
            f"after: {json.dumps(cursor)}) {{ nodes {{ headRefOid state number body mergedAt "
            "mergeCommit { oid message } mergedBy { __typename login } } "
            "pageInfo { hasNextPage endCursor } }"
            for alias, (branch, cursor) in batch.items()
        ]
        query = ("query FinishedFolders($owner: String!, $name: String!) { "
                 "repository(owner: $owner, name: $name) { " + " ".join(fields) + " } }")
        # A fresh, branch-filtered query avoids reading unrelated history or waiting for land's quota.
        done = subprocess.run([gh, "api", "graphql", "-F", "query=@-", "-F", "owner={owner}", "-F", "name={repo}"],
                              cwd=top, input=query.encode("utf-8"), capture_output=True, timeout=10)
        if done.returncode: return []
        response = json.loads(done.stdout)
        if response.get("errors"): return []
        pages = response["data"]["repository"]
        for alias, (branch, cursor) in batch.items():
            page = pages[alias]
            nodes, info = page["nodes"], page["pageInfo"]
            if not isinstance(nodes, list) or not all(
                    isinstance(pr, dict) and isinstance(pr.get("headRefOid"), str)
                    and pr.get("state") in ("OPEN", "MERGED", "CLOSED") for pr in nodes):
                return []
            if info["hasNextPage"] is True:
                after = info["endCursor"]
                if not isinstance(after, str) or not after or after == cursor: return []
                pending[branch] = after
            elif info["hasNextPage"] is False:
                del pending[branch]
            else:
                return []
            prs.extend((branch, pr) for pr in nodes)
    return prs


def _in_main(top: Path, heads: Iterable[str]) -> set[str]:
    heads = list(dict.fromkeys(heads))
    if not heads: return set()
    landed = plan_records.landed_ref(top)
    trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages", "--stdin", "-z", cwd=top,
                     input=f"{landed} {landed}\n" + "".join(f"{landed} {head}\n" for head in heads))
    if trial.returncode or not trial.stdout: return set()
    base, *results, _ = trial.stdout.split("\0\0")
    if len(results) != len(heads) or not base.startswith("1\0"): return set()
    return {head for head, result in zip(heads, results) if result == base}


def _finished(top: Path, common: Path, requested: Iterable[str], all_prs: bool
              ) -> list[tuple[Path, str, str, str, bool, dict[str, Any] | None]]:
    prefixes = ("story/", "task/", "fix/", "forge/")
    # Even without linked worktrees, the primary checkout can be on a finished branch.
    with suppress(OSError, UnicodeError):
        if (not any(key in os.environ for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"))
                and not (common / "worktrees").exists()):
            head = (common / "HEAD").read_text(encoding="utf-8").strip()
            if head.startswith("ref: refs/heads/") and not head.removeprefix("ref: refs/heads/").startswith(prefixes):
                return []
    names = {item.replace("/", "-") for item in requested}
    trees = {}
    for entry in plan_records.live_worktree_entries(top):
        ref = entry.get("branch", "")
        if not ref.startswith("refs/heads/"): continue
        branch = ref.removeprefix("refs/heads/")
        if (branch.startswith(prefixes) and branch.partition("/")[2] not in names
                and not codex.chat_checkout(Path(entry["worktree"]))):
            trees[branch] = (entry["worktree"], entry["HEAD"])
    if not trees: return []

    # A newly created branch inherits a commit without finishing any work.
    candidates = {}
    for branch, (_, head) in trees.items():
        with suppress(OSError):
            with (common / "logs" / "refs" / "heads" / branch).open("rb") as log:
                if log.readline().split(maxsplit=2)[:2] == [b"0" * len(head), head.encode("ascii")]:
                    continue
        candidates[branch] = head

    in_main = set() if all_prs else _in_main(top, candidates.values())
    if not all_prs and not in_main: return []
    branches = trees if all_prs else [branch for branch, head in candidates.items() if head in in_main]
    by_head: list[tuple[str, dict[str, Any]]] = []
    if branches and (gh := shutil.which("gh")):
        with suppress(AttributeError, KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError):
            by_head = _cleanup_prs(gh, top, branches)
    open_branches = {branch for branch, pr in by_head if pr["state"] == "OPEN"}
    closed = {branch for branch, pr in by_head if pr["state"] == "CLOSED"}
    closed_by_branch: dict[str, set[str]] = {}
    merged_by_branch: dict[str, list[dict[str, Any]]] = {}
    for branch, pr in by_head:
        if pr["state"] == "MERGED":
            merged_by_branch.setdefault(branch, []).append(pr)
        elif pr["state"] == "CLOSED":
            closed_by_branch.setdefault(branch, set()).add(pr["headRefOid"])
    merged: dict[str, dict[str, Any]] = {}
    for branch, (folder, head) in trees.items():
        prs_for_branch = merged_by_branch.get(branch, [])
        exact = next((pr for pr in prs_for_branch if pr["headRefOid"] == head), None)
        if exact is not None:
            merged[branch] = exact
            continue
        if not prs_for_branch:
            continue
        # Resolve an exact closed-head match before falling back to an ancestral merge.
        closed_heads = closed_by_branch.get(branch, set())
        if head in closed_heads:
            continue
        try:
            item = task.branch_item(branch, Path(folder))
        except repo.Refused as exc:
            from forge.state import item_records
            if not item_records.is_conflict_refusal(exc):
                raise
            item = None
        ordered = sorted(prs_for_branch, key=lambda row: (row.get("mergedAt") or "", row.get("number") or 0), reverse=True)
        for pr in ordered:
            pr_head = pr["headRefOid"]
            if repo.run("git", "merge-base", "--is-ancestor", pr_head, head, cwd=top).returncode:
                continue
            if item and plan_records.show(top, pr_head, repo.state_path(item[0])) is None:
                continue
            if any(
                closed_head != pr_head
                and repo.run("git", "merge-base", "--is-ancestor", pr_head, closed_head, cwd=top).returncode == 0
                and repo.run("git", "merge-base", "--is-ancestor", closed_head, head, cwd=top).returncode == 0
                for closed_head in closed_heads
            ):
                continue
            merged[branch] = pr
            break
    matching_closed = [f"refs/heads/{branch}" for branch in closed - merged.keys() - open_branches
                       if any(pr_branch == branch and pr["headRefOid"] == trees[branch][1]
                              and pr["state"] == "CLOSED" for pr_branch, pr in by_head)]
    remote_heads = {}
    if matching_closed:
        heads = repo.run("git", "ls-remote", "--heads", "origin", *matching_closed, cwd=top, timeout=10)
        if heads.returncode == 0:
            remote_heads = dict(line.split("\t", 1)[::-1] for line in heads.stdout.splitlines() if "\t" in line)

    if all_prs:
        in_main = _in_main(top, (head for branch, head in candidates.items()
                                 if branch not in merged.keys() | closed))
    held_paths = {common.parent, top.resolve()}
    found = []
    for branch, (folder, head) in trees.items():
        if branch in merged:
            state = "merged"
        elif branch in closed:
            state = "closed"
        elif (all_prs and branch.startswith("story/") and plan_records.KEY.fullmatch(branch[6:])
              and (_story_done(top, branch[6:]) or _story_local_done(branch[6:], Path(folder)))):
            if not saved_commit(top, head): continue
            state = "done"
        elif branch in candidates and head in in_main:
            state = "in main"
        else:
            continue
        path = Path(folder).resolve()
        if not path.is_dir(): continue
        held = path in held_paths or branch in open_branches
        if state == "closed":
            held |= remote_heads.get(f"refs/heads/{branch}") != head
        found.append((path, branch, head, state, held, merged.get(branch)))
    return found


def _story_local_done(name: str, folder: Path) -> bool:
    try:
        return (repo.read_state(name, folder) or {}).get("status") == "done"
    except repo.Refused as exc:
        from forge.state import item_records
        if not item_records.is_conflict_refusal(exc):
            raise
        return False


def _story_done(top: Path, name: str) -> bool:
    landed = plan_records.landed_ref(top)
    state = plan_records.json_of(plan_records.show(top, landed, repo.state_path(name)))
    if state.get("status") == "done": return True
    try:
        tasks = plan_records.parse(plan_records.show(top, landed, f"plans/{name}.md") or "")["tasks"]
    except ValueError:
        return False
    paths = [repo.state_path(name + "/" + row["id"]) for row in tasks]
    # Incomplete plans need no history lookup for tasks that have yet to merge.
    return (len(repo.blob_texts(top, [f"{landed}:{path}" for path in paths])) == len(paths)
            and plan_records.completed(top, name, landed).get("status") == "done")


def tidy_finished(top: Path, *, inspect_lock: bool = False, restore_lock: bool = False, report=None,
                  requested: Iterable[str] = (), all_prs: bool = True) -> int:
    """Remove finished worktrees whose committed changes are already saved."""
    from forge import recovery, time_records, worktree_recovery
    from forge.workflows import task_records as land
    from forge.workflows import board_reads as board
    from forge.workflows import event_log

    try:
        if repo._pin(sync.read(top / "forge.toml")) != __version__: return 0
        common = repo._common_path(top)
        clean_test_output(top)
        count = 0
        pending_records = recovery.pending_cleanups(top)
        if inspect_lock:
            if report is not None:
                for p_item, p_record in pending_records.items():
                    moved, original = Path(p_record["moved_path"]), Path(p_record["original_path"])
                    location = moved if moved.exists() else original if original.exists() else None
                    if location is not None:
                        report(f"Cleanup for {p_item} is still pending at {location}.")
                    else:
                        report(f"Cleanup record for {p_item} is still pending.")
        else:
            for p_item, p_record in list(pending_records.items()):
                try:
                    if worktree_recovery.finish_pending(top, p_record, report=report):
                        count += 1
                        if report is not None:
                            print(f"- Fixed: finished pending cleanup for {p_item}.")
                finally:
                    with suppress(OSError, subprocess.SubprocessError, repo.Refused):
                        clean_finished_item(top, p_item)
        skip_items = set(requested) | recovery.cleanup_record_items(top)
        finished = _finished(top, common, skip_items, all_prs)
        if not finished: return count
        # Old lane entries recorded the checkout as "repo", including while they waited for a place.
        live = {Path(folder).resolve() for run in machine.entries()
                if (folder := run.get("checkout_root") or run.get("repo"))}
        main = common.parent
        events = None
    except (AttributeError, KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError, repo.Refused):
        return 0

    clean = []
    kept = dict.fromkeys(path for path, *_ in finished)
    for path, branch, head, state, held, pr in finished:
        ref = f"refs/heads/{branch}"
        confirmed = None
        try:
            if held or path in live: continue
            item = task.branch_item(branch, path)
            if item:
                name, state_record = item
                if (branch.startswith("task/") and task.part_removed(top, name)
                        and not task._merged(plan_records.landed_ref(top), name, top)):
                    del kept[path]
                    continue
                if branch.startswith("story/") and state not in ("merged", "done"):
                    finished_story = state_record.get("status") in ("done", "dropped") or _story_done(top, name)
                    if not finished_story or (state == "in main" and not saved_commit(top, head)):
                        del kept[path]
                        continue
                if events is None:
                    events = board._event_history(top)[1]
                if board.active_runs(path, name, events.get(name, [])): continue
                if state == "merged" and branch.startswith(("task/", "fix/")):
                    pr_head = (pr or {}).get("headRefOid")
                    head_matches = bool(pr_head and (
                        pr_head == head
                        or repo.run("git", "merge-base", "--is-ancestor", pr_head, head, cwd=top).returncode == 0))
                    if (not pr or not head_matches
                            or type(pr.get("number")) is not int
                            or not isinstance(pr.get("body"), str)
                            or not time_records.when(pr.get("mergedAt"))):
                        continue
                    confirmed = name
                    if not any(row.get("event") == "item finished" for row in events.get(name, [])):
                        repo.record_event(top, name, "item finished", at=pr["mergedAt"],
                                          round=state_record.get("round"))
                    owner_choices._refresh_record(top, name, state_record, pr)
                receipt = plan_records.json_of(sync.read(common / "forge" / "ready" / f"{name}.json"))
                if receipt.get("review") == "clean" and not receipt.get("tidied") and repo.merge_setting(top) == "agent":
                    continue
            if state == "merged":
                if (path / ".gitmodules").exists():
                    continue
                _, _, local_changes = worktree_recovery.inspect_worktree(path)
                advanced = bool(pr and pr.get("headRefOid") != head)
                if inspect_lock and (local_changes or advanced):
                    clean.append(str(path))
                    del kept[path]
                    continue
                item_key = item[0] if item else worktree_recovery.item_for_branch(branch, path)
                result = worktree_recovery.cleanup_merged_worktree(
                    top, item_key, branch, path, merged_head=(pr or {}).get("headRefOid"),
                )
                if not result.removed:
                    if report is not None and result.message:
                        msg = result.message
                        if result.saved_copy and str(result.saved_copy) not in msg:
                            msg = f"{msg} Saved local work to {result.saved_copy}."
                        report(msg, result.fix or REPAIR)
                        del kept[path]
                    elif result.saved_copy:
                        print(f"Saved local work for {item_key or branch} to {result.saved_copy}.", file=sys.stderr)
                    continue
                count += 1
                del kept[path]
                if item and not confirmed:
                    clean_test_output(top, item[0])
                if report is not None:
                    if not result.branch_deleted and result.branch_error:
                        report(f"Removed {path}, but its branch {branch} is still here: "
                               f"{result.branch_error.rstrip('.')}.", f"git branch -D {branch}")
                    else:
                        print(f"- Fixed: removed {path}, whose pull request is {state}.")
                    if result.saved_copy:
                        print(f"  Saved local work to {result.saved_copy}.")
                elif result.saved_copy:
                    print(f"Saved local work for {item_key or branch} to {result.saved_copy}.", file=sys.stderr)
                continue
            if not _removable(path, ref, head): continue
            if inspect_lock and repo.git("status", "--porcelain", "--", "uv.lock", cwd=path):
                clean.append(str(path))
                del kept[path]
                continue
            with land.worktree_cleanup(main, branch.partition("/")[2]) as allowed:
                if not allowed: continue
                removed = _remove_finished(main, path, ref, head, report, restore_lock=restore_lock)
            if removed is None: continue
            if removed.returncode:
                if report is not None:
                    report(f"Forge couldn't remove {path}: {_last(removed)}",
                           f"unlock it or close programs using it, then {REPAIR}")
                    del kept[path]
                continue
            count += 1
            del kept[path]
            if item and not confirmed:
                clean_test_output(top, item[0])
            if repo.git("show-ref", "--hash", "--verify", ref, cwd=main) != head: continue
            deleted = repo.run("git", "branch", "-D", branch, cwd=main)
        except (OSError, ValueError, subprocess.SubprocessError, repo.Refused):
            continue
        finally:
            if confirmed:
                with suppress(OSError, subprocess.SubprocessError, repo.Refused):
                    clean_test_output(top, confirmed)
                    clean_finished_item(top, confirmed)
        if report is not None:
            if deleted.returncode:
                report(f"Removed {path}, but its branch {branch} is still here: "
                       f"{_last(deleted).rstrip('.')}.", f"git branch -D {branch}")
            elif state == "in main":
                print(f"- Fixed: removed {path}. The default branch already has its changes.")
            elif state == "done":
                print(f"- Fixed: removed {path}. The story is complete and its commits are saved.")
            else:
                print(f"- Fixed: removed {path}, whose pull request is {state}.")
    for path in kept:
        print(f"Forge kept the finished worktree at {path}.",
              file=sys.stderr if report is None else sys.stdout)
    if clean and report is not None:
        report(f"{len(clean)} folders hold finished work: {', '.join(clean)}.")
    return count


def _unbuilt(top: Path) -> list[tuple[str, str]]:
    rows = []
    landed = plan_records.landed_ref(top)
    now = datetime.fromisoformat(repo.now())
    for branch, path in plan_records.worktrees(top).items():
        if not branch.startswith("fix/"): continue
        item = task.branch_item(branch, path)
        if not item: continue
        name, state = item
        if state.get("status") != "started": continue
        started = next((step["at"] for step in state.get("steps", []) if step["step"] == "start"), None)
        if not started or now - datetime.fromisoformat(started) <= timedelta(days=7): continue
        # The start record is a commit. Inherited work and merges of main are not this fix's work.
        commits = repo.git("rev-list", "--count", "--no-merges", branch, "--not",
                           state["base"], landed, cwd=top)
        if commits == "1":
            rows.append((f"Fix {name} started more than seven days ago and has no work commits.",
                         f'forge fix drop {name} --because "<reason>"'))
    return rows
def _contents(top: Path, specs: list[str]) -> dict[str, str]:
    if not specs: return {}
    done = subprocess.run([shutil.which("git") or "git", "cat-file", "--batch"], cwd=top,
                          input=("\n".join(specs) + "\n").encode("utf-8"), capture_output=True, check=True,
                          env={**os.environ, "FORGE_WORKER": "1"})
    contents = io.BytesIO(done.stdout)
    texts = {}
    for spec in specs:
        header = contents.readline()
        if header.endswith(b" missing\n"): texts[spec] = ""
        else:
            size = int(header.split()[-1])
            text = contents.read(size).decode("utf-8", errors="replace")
            contents.read(1)  # cat-file adds a newline after each blob's bytes.
            texts[spec] = text
    return texts
def _pin_changes(top: Path, commits: set[str]) -> set[str]:
    specs = [f"{commit}{parent}:forge.toml" for commit in sorted(commits) for parent in ("", "^")]
    pins = {spec: repo._pin(text) for spec, text in _contents(top, specs).items()}  # pyright: ignore[reportPrivateUsage] # reuse pin parser
    return {commit for commit in commits if pins[f"{commit}:forge.toml"] != pins[f"{commit}^:forge.toml"]}
def _agents_block(text: str) -> str:
    text = text.replace("\r\n", "\n")
    try:
        start, end = sync._span(text, "AGENTS.md")  # pyright: ignore[reportPrivateUsage] # reuse managed block span helper
    except repo.Refused:
        return text  # A broken historical block stays distinct; today's file is validated by sync.
    return text[start:end] if start != -1 else ""
def _history(top: Path, wanted: dict[str, str], ref: str) -> dict[str, str]:
    history = repo.git("log", "--format=commit %H%x00%P%x00%s", "-z", "--raw", "--no-renames",
                       "--no-abbrev", "--full-history", "--sparse", "--diff-merges=first-parent",
                       ref, "--", *wanted, cwd=top)
    parents: dict[str, list[str]] = {}
    subjects: dict[str, str] = {}
    changes: dict[tuple[str, str], tuple[str, str]] = {}
    fields = iter(history.split("\0"))
    commit = ""
    for field in fields:
        field = field.lstrip("\n")
        if field.startswith("commit "):
            commit = field.removeprefix("commit ")
            parents[commit] = next(fields).split()
            subjects[commit] = next(fields)
        elif field.startswith(":"):
            _, mode, _, blob, _ = field.split()
            rel = next(fields)
            changes[commit, rel] = (mode, blob) if mode != "000000" else ("", "")
    # Follow changes to Forge's block, rather than later commits to the client's rules.
    blobs = _contents(top, sorted({blob for (_, rel), (_, blob) in changes.items()
                                  if rel == "AGENTS.md" and blob}))
    for key, (mode, blob) in changes.items():
        if key[1] == "AGENTS.md" and blob:
            changes[key] = mode, _agents_block(blobs[blob])
    def entry(at: str, rel: str) -> tuple[str, str]:
        trail = []
        while at and (at, rel) not in changes:
            trail.append(at)
            at = next(iter(parents[at]), "")
        value = changes.get((at, rel), ("", ""))
        for ancestor in trail: changes[ancestor, rel] = value
        return value
    latest = {}
    for rel in wanted:
        at = next(iter(parents), "")
        while at:
            value = entry(at, rel)
            # Like log -- <one path>, follow the first parent with the same file.
            same = next((parent for parent in parents[at] if entry(parent, rel) == value), "")
            if same: at = same
            else:
                if parents[at] or value != ("", ""): latest[rel] = f"{at} {subjects[at]}"
                break
    return latest

def _changes(top: Path, cfg: dict[str, Any], wanted: dict[str, str],
             ref: str) -> tuple[set[str], dict[str, tuple[str, str | None]]]:
    if not wanted: return set(), {}
    status = repo.git("status", "--porcelain=v2", "-z", "--no-renames", "--untracked-files=all",
                      "--ignored", "--", *wanted, cwd=top)
    dirty, staged = set(), set()
    for entry in status.split("\0"):
        if entry.startswith("1 "):
            _, xy, *_, rel = entry.split(" ", 8)
            dirty.add(rel)
            if xy[0] != ".": staged.add(rel)
        elif entry.startswith(("? ", "! ")): dirty.add(entry[2:])
        elif entry.startswith("u "):
            rel = entry.split(" ", 10)[-1]
            dirty.add(rel)
            staged.add(rel)
    if "AGENTS.md" in dirty and (top / "AGENTS.md").is_file():
        texts = _contents(top, ["HEAD:AGENTS.md", ":AGENTS.md"])
        head = _agents_block(texts["HEAD:AGENTS.md"])
        working = _agents_block((top / "AGENTS.md").read_bytes().decode("utf-8"))
        if working == head and _agents_block(texts[":AGENTS.md"]) == head:
            dirty.remove("AGENTS.md")
            staged.discard("AGENTS.md")
    latest = _history(top, wanted, ref)
    landed = (set(repo.git("rev-list", plan_records.landed_ref(top), cwd=top).splitlines())
              if cfg["repo"] != "forge-source" else set())
    owned = {commit for last in latest.values() for commit, _, subject in [last.partition(" ")]
             if commit in landed and subject.startswith(WHY)}
    commits = {last.partition(" ")[0] for last in latest.values()} & landed
    free = owned | _pin_changes(top, commits - owned)
    held: dict[str, tuple[str, str | None]] = {}
    for rel in wanted:
        if rel in dirty:
            held[rel] = (f"{rel} has changes not committed yet, so doctor won't overwrite it.", HAND)
        else:
            last = latest.get(rel, "")
            commit, _, subject = last.partition(" ")
            if not last or cfg["repo"] == "forge-source" or commit in free:
                continue
            problem = f"{rel} was changed by hand ({subject}), so doctor won't overwrite it."
            if rel in {".claude/skills/playwright-tests/SKILL.md", ".codex/skills/playwright-tests/SKILL.md"}:
                held[rel] = (f"{problem} forge doctor --fix can install Git hooks and keep this edit. "
                             "forge sync can overwrite it.", None)
            else:
                held[rel] = (problem, HAND)
    return staged, held

def _split(folder: Path, wanted: dict[str, str], staged: set[str],
           held: dict[str, tuple[str, str | None]]) -> tuple[list[str], list[tuple[str, str | None]], frozenset[str]]:
    differing = set(sync.differing(folder, wanted))
    changed = [rel for rel in wanted if rel in differing or rel in staged]
    free = [rel for rel in changed if rel not in held]
    keep = {rel for rel in changed if rel in held}
    rows = [held[rel] for rel in changed if rel in held]
    if "AGENTS.md" in keep and "CLAUDE.md" in free:  # sync moves CLAUDE.md's lines into AGENTS.md
        free.remove("CLAUDE.md")
        keep.add("CLAUDE.md")
        rows.append(("CLAUDE.md stays until doctor can write AGENTS.md, since sync moves its lines " "there.", HAND))
    return free, rows, frozenset(keep)
def _linked(folder: Path, wanted: dict[str, str]) -> list[tuple[str, str]]:
    for rel in [*wanted, "AGENTS.md", "CLAUDE.md"]:
        path = folder / rel
        if any(part.is_symlink() for part in [path, *path.parents] if part.is_relative_to(folder) and part != folder):
            return [(f"{rel} is a link, so doctor repaired none of Forge's files.", f"replace the link with a regular file, then {REPAIR}")]
    return []
def _unfinished(name: str, branch: str, path: Path | None) -> tuple[str, str]:
    remove = (f'git worktree remove --force --force "{path}" and ' if path else "")
    return (f"Doctor's fix {name} isn't merged yet, so doctor started no new one.",
            f"finish it with forge close {name}, or remove it with {remove}git branch " f"-D {branch}, then {REPAIR}")
def _in_fix(top: Path, cfg: dict[str, Any], wanted: dict[str, str]) -> list[tuple[str, str | None]]:
    ref, default = plan_records.landed_ref(top), repo.default_branch(top)
    if branch := _open_files_fix(top): return [_unfinished(branch.removeprefix("fix/"), branch, plan_records.worktrees(top).get(branch))]
    staged, changes = _changes(top, cfg, wanted, ref)
    free, held, _ = _split(top, wanted, staged, changes)
    heads = repo.git("rev-parse", "HEAD", ref, cwd=top).splitlines()
    if (len(set(heads)) != 1 or repo.git("status", "--porcelain", "--untracked-files=all", cwd=top)):
        return [(f"Doctor needs a clean checkout at origin/{default} before it makes a fix for "
                 "Forge's files.", f"commit or discard your changes first, bring this checkout "
                 f"to origin/{default}, then {REPAIR}"), *_rows(free), *held]
    if not free: return held
    name = "forge-files-" + repo.now()[:16].replace("-", "").replace(":", "").replace("T", "-")
    branch = f"fix/{name}"
    if (_files_fix_finished(top, branch) or plan_records.show(top, ref, repo.state_path(name)) is not None
            or repo.run("git", "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", cwd=top).returncode == 0):
        return [(f"Doctor already used fix {name}, so doctor started no new one.",
                 f"run {REPAIR} again in the next minute"), *_rows(free), *held]
    who = repo.git("var", "GIT_AUTHOR_IDENT", cwd=top).split("<")[0].strip()
    state = {"kind": "fix", "why": WHY, "done_when": DONE, "base": repo.git("rev-parse", ref, cwd=top),
             "allow_large": "Doctor brings every file forge sync writes up to date in one change; "
                            f"{who} allowed it by running forge doctor --fix."}
    path = task._folder(f"fix-{name}")  # pyright: ignore[reportPrivateUsage] # reuse task checkout folder helper
    try:
        task._new_checkout(name, branch, f"fix-{name}", ref, state, f"Start the fix: {WHY}")  # pyright: ignore[reportPrivateUsage] # reuse task checkout creation
        fixed = repo.config(path)
        fixed_wanted = sync.files(path, fixed)
        if linked := _linked(path, fixed_wanted): return [(problem, _unfinished(name, branch, path)[1]) for problem, _ in linked]
        free, held, keep = _split(path, fixed_wanted, staged, changes)
        if free:
            free = sync.write(path, fixed, keep)
            repo.git("add", "-A", "-f", "--", *free, cwd=path)
            proof = sync.generated_fix_proof(DONE,
                f"Forge {fixed['version']}'s forge sync brought these files up to date: "
                + ", ".join(free) + ".", name)
            repo.git("commit", "-q", "-m", WHY, "-m", proof, "--", *free, cwd=path)
    except (repo.Refused, OSError, subprocess.CalledProcessError) as failed:
        return [(f"Doctor couldn't bring Forge's files up to date in fix {name}: "
                        f"{_last(failed)}", _unfinished(name, branch, path)[1]), *held]
    if not free: return [_unfinished(name, branch, path), *held]
    print(f"- Fixed: wrote {len(free)} of Forge's files in fix {name}.")
    return [(f"Doctor's fix {name} holds Forge's files and isn't merged yet.", f"forge close {name}"), *held]

def _rows(free: list[str]) -> list[tuple[str, str]]:
    return [(f"{rel} differs from what forge sync writes for the installed Forge v{__version__}.", REPAIR) for rel in free]

def _files(top: Path, cfg: dict[str, Any], wanted: dict[str, str], fix: bool) -> list[tuple[str, str | None]]:
    if linked := _linked(top, wanted): return [*linked]
    default = repo.default_branch(top)
    on_default, failed = repo.current_branch(top) == default, []
    if fix and on_default:
        fetched = repo.run("git", "fetch", "-q", "origin", cwd=top)
        if not fetched.returncode: return _in_fix(top, cfg, wanted)
        failed = [(f"doctor couldn't fetch {default} from origin, so it started no fix for " f"Forge's files: {_last(fetched)}",
                   f"check your network and GitHub access, then {REPAIR}")]
    staged, changes = _changes(top, cfg, wanted, plan_records.landed_ref(top) if on_default else "HEAD")
    free, rows, keep = _split(top, wanted, staged, changes)
    if not fix or not free or failed: return failed + _rows(free) + rows
    try:  # forge sync's own write, so deletions and links behave exactly as there
        written = sync.write(top, cfg, keep)
    except (repo.Refused, OSError) as error:  # what is written stays, as forge sync leaves it
        still = [rel for rel in sync.differing(top, sync.files(top, cfg)) if rel not in keep]
        written = [rel for rel in free if rel not in still]
        if isinstance(error, repo.Refused) and error.entry is repo.REFUSALS["default_branch"]:
            problem, _, next_step = str(error).partition("\nNext: ")
            failure = (problem, next_step)  # a detached HEAD: sync's own refusal
        else: failure = (f"doctor couldn't write Forge's files: {_last(error)}", REPAIR)
        rows = [failure, *_rows(still), *rows]
    for rel in written: print(f"- Fixed: {'wrote' if (top / rel).exists() else 'removed'} {rel}.")
    return rows

def doctor(args: argparse.Namespace) -> int:
    top = repo.root()
    cfg = repo.config(top)
    if (cfg["test_place"] == "local" and set(cfg["checks"]) == {"forge-pr-check"}
            and "test_place" not in tomllib.loads(sync.read(top / "forge.toml"))):
        print('- Warning: Close runs tests on this machine because checks names only '
              'forge-pr-check, which runs no app tests. Ask the agent to set '
              'checks = ["forge-pr-check", "tests"] in a fix whose Done-when names '
              'forge.toml, then run forge sync.')
    if warning := quicktest.group_warning(top, cfg):
        print(f"- Warning: {warning}")
    test, fast = cfg["test"], cfg["fast_test"]
    same_selection = (test != fast and bool(fast)
                      and test.replace("{base}", "").split() == fast.replace("{base}", "").split())
    if test and (same_selection or "{base}" in test or re.search(
            r"\b(changed|changedSince|onlyChanged|affected|related)\b|--(?:pytest|change|lf|ff|last-failed)\b", test)):
        print("- Warning: The nightly full run needs test to run the full suite. "
              "The test command looks like a change selector. Keep change selection in fast_test.")
    install = sync.install_line(cfg["version"])
    rows: list[tuple[str, str | None]] = []
    def add(problem: str, fix: str = REPAIR) -> None: rows.append((problem, fix))
    pinned = "v" + cfg["version"].removeprefix("v")
    if pinned != f"v{__version__}":
        problem = repo.REFUSALS["pin"][0].format(installed=f"v{__version__}", pinned=pinned)
        release, installed = (re.match(r"v?(\d+)\.(\d+)\.(\d+)", v) for v in (pinned, __version__))
        repairs = bool(release and installed and tuple(map(int, release.groups())) >
                       tuple(map(int, installed.groups()))) and os.environ.get("FORGE_PINNED_RUN") != pinned
        if repairs and args.fix and shutil.which("uv"):
            done = repo.run(*install.split())
            forge = shutil.which("forge")
            if done.returncode == 0 and forge:
                print(f"- Fixed: installed Forge {pinned}, the version this repo pins.", flush=True)
                return subprocess.run([forge, "doctor", "--fix"], env={**os.environ, "FORGE_PINNED_RUN": pinned}).returncode
            said = _last(done) if done.returncode else "no forge is on PATH after uv installed it"
            add(f"{problem} Installing it failed: {said}", install)
        else: add(problem, REPAIR if repairs and not args.fix else install)
    if args.fix and pinned == f"v{__version__}":
        sync.preflight_ui(cfg)
    workers = cfg["workers"] if cfg["tools"] == "both" else repo.worker_family(cfg, False)
    antigravity_selected = workers == "antigravity" or cfg.get("reviews") == "antigravity"
    if item := task.branch_item(repo.current_branch(top), top):
        workers = item[1].get("tool") or workers
    if antigravity_selected:
        reader = cfg.get("reviews") or ("codex" if cfg["tools"] == "both" else cfg["tools"])
        on_codex = workers in ("codex", "split") or reader == "codex"
        on_claude = workers in ("claude", "split") or reader == "claude"
    else:
        on_codex = workers != "claude" or cfg["tools"] == "both"
        on_claude = workers != "codex"
    programs = {"codex": shutil.which(os.environ.get("CODEX_BIN") or "codex"),
                "claude": shutil.which("claude")}
    if (cfg["tools"] in programs and not programs[cfg["tools"]]
            and (not antigravity_selected or cfg["tools"] == "codex" and on_codex
                 or cfg["tools"] == "claude" and on_claude)):
        add(f"{cfg['tools']} is not installed or not on PATH.", INSTALL[cfg["tools"]])
    # Kits supply their own executables; their repair needs no standalone program.
    routes = agent_tools.setup_routes(cfg, workers=workers)
    sdk_routes = [driver for driver in routes if driver.private_sdk]
    sdk_failed: dict[str, str] = {}
    if args.fix and shutil.which("uv"):
        for driver in sdk_routes:
            if driver.health(reuse=False):
                try: driver.install_sdk()
                except repo.Refused as refused: sdk_failed[driver.family] = str(refused).partition("\nNext: ")[0]
    for tool in ("git", "gh", "uv"):
        if not shutil.which(tool): add(f"{tool} is not installed or not on PATH.", INSTALL[tool])
    if shutil.which("gh") and repo.run("gh", "auth", "status", cwd=top).returncode: add("gh is not signed in to GitHub.", "gh auth login")
    if on_claude and programs["claude"] and init.signed_in("claude", top) is False:
        add("Claude is not signed in.", "run claude and sign in")
    if on_codex and init.signed_in("codex", top) is False:
        add("Codex is not signed in.", "codex login")
    if antigravity_selected:
        if problem := agent_tools.tool("antigravity", cli=True).health():
            add(problem, antigravity.INSTALL)
        else:
            signed_in, reason = antigravity.signed_in(top)
            if signed_in is False:
                add("Antigravity is not signed in.", "run agy and sign in")
            elif signed_in is None:
                add(f"Forge could not check Antigravity's sign-in: {reason}.",
                    "run agy to check it, then forge doctor")
            if os.environ.get("SSH_CONNECTION"):
                signed_in, reason = antigravity.signed_in(top, mode="full")
                if signed_in is False:
                    add("Antigravity's full profile for this checkout is not signed in.", reason)
                elif signed_in is None:
                    add(f"Forge could not check Antigravity's sign-in for this checkout: {reason}.",
                        "run agy to check it, then forge doctor")
    for driver in sdk_routes:
        if problem := sdk_failed.get(driver.family) or driver.health(reuse=False):
            add(problem)
    try:  # the reviewer close runs, at the version Forge pins
        review.helper()
    except repo.Refused as refused: add(str(refused).partition("\nNext: ")[0], INSTALL["autoreview"])
    try:
        wanted = sync.files(top, cfg, ui_install=False)
        if cfg.get("repo") == "client" and not sync.ui_candidates(wanted):
            print("- Note: Skipped UI skill verification. Run forge sync to install the matching UI skills.")
        compared = ("- Note: doctor compared the synced files with the installed Forge " f"v{__version__}")
        compared += "." if pinned == f"v{__version__}" else (
            f", not the pinned {pinned}.\n  To check with {pinned}: {install}, then run forge " "doctor again.")
    except repo.Refused as refused:
        problem, _, fix = str(refused).partition("\nNext: ")
        add(f"doctor couldn't compare the synced files with what forge sync writes: " f"{problem}", fix)
        wanted, compared = {}, ""
    driver = repo.run("git", "config", "--get", "merge.forge-roadmap.driver", cwd=top).stdout.strip()
    attributes = sync.read(Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "info/attributes", cwd=top)))
    merge_drift = driver != sync.MERGE_DRIVER or sync.merge_attributes(attributes) != attributes
    hooks_drift = any(sync.read(path) != text for path, text in sync.shims(top, cfg).items())
    if hooks_drift or merge_drift:
        if not args.fix: add("The git hooks that check each commit and push aren't installed."
                         if hooks_drift else "The roadmap and spotted-list merge rule doesn't " "match the installed Forge.")
        else:
            try:  # never committed, so this repair runs on the default branch too
                if hooks_drift: sync.install_shims(top, cfg)
                else: sync.install_merge_rules(top)
                print("- Fixed: installed the git hooks that check each commit and push."
                      if hooks_drift else "- Fixed: installed the roadmap and spotted-list merge rule.")
            except repo.Refused as refused:
                problem, _, fix = str(refused).partition("\nNext: ")
                add(problem, fix)
    rows += _unbuilt(top)
    tidy_finished(top, inspect_lock=not args.fix, restore_lock=args.fix, report=add)
    rows += _files(top, cfg, wanted, args.fix and pinned == f"v{__version__}")
    if not shutil.which("sh"): add("sh isn't on PATH, so no host hook can run.", "install Git, which brings sh, and put it on PATH")
    elif wanted and sync.read(top / sync.LAUNCHER) != wanted.get(sync.LAUNCHER):
        add(f"doctor didn't run the host hooks, because {sync.LAUNCHER} differs from what " "forge sync writes.")
    else:
        env = {**os.environ, "PATH": BARE_PATH} if os.name != "nt" else None  # Windows has no /usr/bin
        bare = f" when run with PATH={BARE_PATH}" if env else ""
        checked: dict[tuple[str, str], subprocess.CompletedProcess[str]] = {}
        for rel in sync.HOSTS:
            generated = set(_forge_hooks(wanted.get(rel, "")))
            for event, command in _forge_hooks(sync.read(top / rel)):
                if (event, command) not in generated: continue
                key = (event, command)
                if key not in checked:
                    payload = {"session_id": "forge-doctor", "cwd": str(top), "hook_event_name": event, **SAMPLES.get(event, {})}
                    checked[key] = subprocess.run( [shutil.which("sh") or "sh", "-c", command], cwd=top,
                        input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
                done = checked[key]
                if done.returncode:
                    said = (done.stderr.strip() or "it printed nothing").splitlines()
                    fix = next((line[6:] for line in said if line.startswith("Next: ")), install)
                    add(f"The {event} hook in {rel} fails with exit code " f"{done.returncode}{bare}: {said[0]}", fix)
    if cfg["test_place"] == "ci" and not cfg["checks"]:
        add("forge.toml names no checks, so close has nothing to wait for.", "ask your agent to set checks in forge.toml")
    if shutil.which("gh"):
        from forge import citime
        if warning := citime.warning(top):
            print(f"- Warning: {warning}")
        prs = _prs(top, repo.current_branch(top), "--json", "headRefOid,state,number,headRefName")
        for pr in prs if isinstance(prs, list) else []:
            if not isinstance(pr, dict) or pr.get("state") != "OPEN" or not pr.get("headRefOid"):
                continue
            try:
                if reason := checks.queued_reason(top, pr["headRefOid"], number=pr.get("number"),
                                                  branch=pr.get("headRefName") or ""):
                    add(reason, "make a matching runner available or correct the setting in forge.toml, "
                        "then run forge sync only if you change the runner setting")
            except repo.Refused as error:
                add(str(error).partition("\nNext: ")[0], "check gh auth status and GitHub access, "
                    "then run forge doctor")
    protection = (repo.run("gh", "api", f"repos/{{owner}}/{{repo}}/branches/" f"{repo.default_branch(top)}/protection", cwd=top)
                  if shutil.which("gh") else None)
    plan_note = (init.skipped(repo.default_branch(top), cfg["checks"]) if protection and init.no_protection_plan(protection) else "")
    if protection and (protection.returncode == 0 or "Branch not protected" in protection.stdout + protection.stderr):
        try:
            required = json.loads(protection.stdout).get("required_status_checks") or {}
            protected = {entry["context"] for entry in required.get("checks") or []
                         if isinstance(entry, dict) and isinstance(entry.get("context"), str)}
            protected.update(name for name in required.get("contexts") or [] if isinstance(name, str))
        except (ValueError, AttributeError): protected = set()
        if protected != set(cfg["checks"]): add("forge.toml checks differ from branch protection's required checks: "
                         f"Forge names {', '.join(sorted(cfg['checks'])) or 'none'}; protection "
                         f"requires {', '.join(sorted(protected)) or 'none'}.", "ask your agent to reconcile checks in forge.toml with branch protection")
    if "python -m forge.fasttest" in cfg["fast_test"]:
        add("fast_test still runs python -m forge.fasttest in the client's environment.",
            'replace it with fast_test = "forge test --pytest {base}" in forge.toml')
    if not cfg["test"] and not repo.sample_data(top, cfg):
        add("forge.toml has no test command.", "ask your agent to set test in forge.toml, then run forge sync")
    elif cfg["test_place"] == "ci" and "tests" in cfg["checks"]:
        workflow = sync.read(top / sync.WORKFLOW_PATH)
        tests_job = re.search(r"^  tests:\n(.*?)(?=^  [\w-]+:\n|\Z)", workflow, re.M | re.S)
        tests_job = tests_job[1] if tests_job else ""
        if "forge test --change" not in tests_job:
            add(f"The tests check in {sync.WORKFLOW_PATH} does not run forge test --change.")
    codex_config = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    trusted, trust = _codex_trust(top, codex_config)
    if on_codex and not trusted: add("Codex doesn't trust this project, so it would skip Forge's hooks and the "
                     "project's Codex settings.", trust)
    skills = {"claude": [Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"), top / ".claude"],
              "codex": [codex_config.parent, Path.home() / ".agents", top / ".codex", top / ".agents"],
              "antigravity": [Path.home() / ".gemini/config", Path.home() / ".gemini/antigravity-cli",
                              Path.home() / ".gemini", top / ".agents", top / ".codex"]}
    hosts = [host for host in skills if cfg["tools"] == host or cfg["tools"] == "both"
             and (workers in (host, "split") or shutil.which(host))
             or host == "antigravity" and workers == "antigravity"]
    client_hosts = set(hosts) & {"claude", "codex"} if cfg["repo"] == "client" else set()
    required = design_skills.required(top) if client_hosts else ()
    legacy = ()
    if set(hosts) - client_hosts:
        package = top / "package.json"
        packages = json.loads(sync.read(package)) if package.is_file() else {}
        dependencies = {**packages.get("dependencies", {}), **packages.get("devDependencies", {})}
        if (any((top / path).is_file() for path in design_skills.WEB_FOLDERS)
                or design_skills.WEB_DEPS.intersection(dependencies)):
            legacy = ("impeccable", "emil-design-eng")
    for host in hosts:
        for skill in required if host in client_hosts else legacy:
            if not any((folder / "skills" / skill / "SKILL.md").is_file() for folder in skills[host]):
                add(f"{skill} is required for UI work but isn't installed where the "
                    f"{host} worker reads skills.", REPAIR if host in client_hosts else INSTALL[skill])
    for line in codex.tidy(top): print(f"- {line}")
    for problem, fix in rows:
        print(f"- Warning: {problem}" if fix is None else f"- {problem}\n  Fix: {fix}")
    rows = [(problem, fix) for problem, fix in rows if fix is not None]
    if local := cfg.get("local"):
        entries = [(kind, table) if "model" in table else (f"{kind}.{tool}", entry)
                   for kind, table in local.get("models", {}).items()
                   for tool, entry in ([("", table)] if "model" in table else table.items())]
        print(f"- Note: {repo.LOCAL} overrides " + ", ".join(
            [f"{key} = {local[key]}" for key in ("tools", "workers", "boxes") if key in local]
            + [f"models.{name} ({', '.join(f'{key} {value}' for key, value in entry.items())})"
               for name, entry in entries]) + ".")
    if plan_note: print(f"- Note: {plan_note}")
    quicktest.combined_note(top, cfg)
    quicktest.suggest(top, cfg)
    quicktest.faster_checks(top)
    if cfg["fast_test"]: print(f"- Note: change tests use fast_test ({cfg['fast_test']}) instead of test, with {{base}} as "
              "the merge base with the default branch" + (". The pull request's tests check runs related tests. "
              "The nightly full run covers the rest"
              if cfg["test_place"] == "ci" else "") + ".")
    if on_codex: print("- Note: when Codex asks you to approve Forge's hooks, approve them; Forge can't see " "whether you did.")
    elif cfg["tools"] == "both" and not trusted: print("- Note: Codex runs this repo's hooks only in a project it trusts, and it doesn't "
              f"trust this one yet.\n  Fix: {trust}")
    if rows:
        if compared: print(compared)
    else:
        print(f"Everything {'checks' if trusted or cfg['tools'] != 'both' else 'else checks'} out for Forge {cfg['version']}.")
        print(compared)
    cores = getattr(os, "process_cpu_count", os.cpu_count)() or 2
    runners = machine.busy_runners()
    budget = machine.half_cores(runners)
    print(f"This machine: {cores} cores, so {budget} agents at once and "
          f"{machine.test_slots(runners)} test processes shared by all runs.")
    memory = machine.memory()
    free = memory["available_bytes"]
    available = "unknown" if free is None else f"{free / 1e9:.1f} GB"
    print(f"Memory: {available} free, floor {machine.memory_floor(memory) / 1e9:.1f} GB.")
    tests = [run for run in machine.entries() if run["kind"] == "test"]
    processes = machine.test_allocation(tests)
    print(f"Test processes in use: {processes}. Busy runners: {runners} ({runners} cores reserved).")
    for run in tests:
        if "processes" not in run:
            print(f"Older-release test run: {run.get('title') or run.get('item') or run['repo_name']}; "
                  f"counts as {machine.half_cores(0)} test processes.")
    if os.name != "nt":
        processes = repo.run("ps", "-axo", "command=")
        if processes.returncode == 0 and re.search(
                r"^(?:\S*/)?Runner\.Listener(?:\s|$)|"
                r"^(?:(?:\S*/)?(?:bash|sh|dash|zsh)\s+)?(?:\S*/)?actions-runner/run\.sh(?:\s|$)",
                processes.stdout, re.M):
            print("- Warning: a GitHub Actions self-hosted runner runs on this machine. "
                  "Its CPUs count against Forge's load limit.")
    if on_codex:
        fast = {"needed": "on for every fix, after the first repair round, or when other planned work waits",
                "off": "off", "always": "always on"}[cfg["codex_fast"]]
        from forge.workflows import event_log
        history = event_log.read(top)
        last = next((row for row in reversed(history) if row.get("event") == "codex speed"), None)
        said = ("" if last is None else " The last Codex turn ran with Fast."
                if last["tier"] not in (None, "default") and last["tier"] == last["requested_tier"] else
                " Codex reported a different speed from the one Forge requested."
                if last["tier"] not in (None, "default") else
                " Codex did not report the last turn's speed." if last["tier"] is None else
                " The last Codex turn wanted Fast, but Codex reported normal speed."
                if last.get("fast_wanted") and last["requested_tier"] != "default" else
                " The last Codex turn ran at normal speed.")
        if last and last.get("fast_wanted") and last["requested_tier"] == "default":
            said = f" The last Codex turn wanted Fast, but {last['model']} doesn't offer it." + said
        print(f"- Codex Fast: {fast}; models without Fast run normally.{said}")
    claude = shutil.which("claude")
    version = None
    if claude:
        try:
            checked = subprocess.run([claude, "--version"], cwd=top, input="", capture_output=True,
                                     text=True, encoding="utf-8", errors="replace", timeout=30)
            if checked.returncode == 0:
                version = re.search(r"(\d+)\.(\d+)\.(\d+)", checked.stdout)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if not version or tuple(map(int, version.groups())) < (2, 1, 287):
        print("- Warning: Claude Code is missing or older than v2.1.287; upgrade Claude Code to use the Forge pane.")
    from forge.workflows import host_access
    print(host_access.report(top, cfg, item))
    if rows: repo.refuse(REFUSALS["problems"], count=len(rows))
    return 0


def clean_test_output(top: Path, item: str | None = None, *, merged: bool = False) -> None:
    """Remove finished work's test output and, for a named item, its Antigravity data."""
    from forge.state import event_log as state_event_log

    if item is not None:
        antigravity.clean_finished_data(top, item, merged=merged)
    folder = repo.forge_dir(top)
    logs = {path.name for path in folder.glob("test-*.log")}
    results = {path.name: path.stem.removeprefix(prefix)
               for prefix in ("test-results-", "replay-results-")
               for path in folder.glob(f"{prefix}*.txt")}
    if not logs and not results:
        return
    root = machine.main_checkout(top).as_posix()
    active = {entry["item"] for entry in machine.entries()
              if entry["kind"] == "test" and entry["repo_root"] == root and entry["item"]}
    if item in active:
        return
    live = set()
    if item is None:
        live = {entry.get("branch", "").removeprefix("refs/heads/")
                for entry in plan_records.live_worktree_entries(top)}
        live.update((repo.default_branch(top), "HEAD"))
    state_event_log.clean_test_output(folder, item, active, live, logs, results)


def _idle(guard: Path):
    """Skip a guard in use instead of waiting for its owner to finish."""
    import contextlib
    from forge.state.locks import _try_lock, _unlock

    @contextlib.contextmanager
    def _mgr():
        with guard.open("ab") as handle:
            if not _try_lock(handle):
                yield False
                return
            try:
                yield True
            finally:
                _unlock(handle)

    return _mgr()


def _clean_item(top: Path, folder: Path, item: str, paths: set[Path]) -> None:
    from forge.state.locks import _dropped_if_dead
    from forge.state.run_files import item_file, read_record
    from forge.workflows import event_log

    lock = item_file(folder, item, ".lock", "Build", create=False)
    record = read_record(lock.with_suffix(".json"))
    if any(record.get(k) for k in ("pending", "question", "native_round")) or event_log.lock_alive(lock) is not False:
        return
    receipt = read_record(folder / "ready" / f"{item}.json")
    archiving = receipt.get("pending_archives") or (
        receipt and not receipt.get("tidied") and repo.merge_setting(top) == "agent")
    for path in paths:
        if archiving and record.get("conversation") and record.get("claude") and path.name.startswith("work-"):
            continue  # Earlier records use the launch log to choose between the two chats.
        if path.parent == folder:
            path.unlink(missing_ok=True)
    if any(p.parent == lock.parent for p in paths):
        guard = lock.with_suffix(".guard")
        with _idle(guard) as idle:
            if not idle or event_log.lock_alive(lock) is not False:
                return
            if not archiving:
                lock.with_suffix(".log").unlink(missing_ok=True)
            lock.unlink(missing_ok=True)
        _dropped_if_dead(guard)


def _maintain(top: Path, folder: Path, only: str | None = None, *, share_history: bool = False) -> None:
    from forge.state import event_log as state_event_log
    from forge.state.locks import _dropped_if_dead, _one_at_a_time
    from forge.state.retention import THREAD_LIMIT, trim_thread
    from forge.state.run_files import read_record
    from forge.workflows import event_log

    history = folder / "events.jsonl"
    oversized = history.is_file() and history.stat().st_size > state_event_log.EVENT_LIMIT
    files = {p.name: p for pattern in ("review-*.log", "review-*.json", "work-*.log",
                                      "pr-body-*.md", "worktree-*.guard") for p in folder.glob(pattern)}
    threads = folder / "threads"
    builds: dict[str, set[Path]] = {}
    large = {}
    for path in threads.rglob("*"):
        if path.suffix not in (".lock", ".guard", ".log", ".json") or path.is_symlink():
            continue
        family, *parts = path.relative_to(threads).with_suffix("").parts
        item = "/".join(parts)
        match = repo.ITEM.fullmatch(item)
        if match and ((family == "task" and match["task"]) or (family == "fix" and match["fix"])):
            builds.setdefault(item, set())
            if path.suffix != ".json":
                builds[item].add(path)
        if (not only and family in ("task", "fix", "story", "read", "ask")
                and path.suffix == ".log" and path.stat().st_size > THREAD_LIMIT):
            large[path] = item
    if not files and not any(builds.values()) and not large and not oversized:
        return

    finished = {only} if only else set()
    owners = set(builds)
    outputs: dict[str, set[str]] = {}
    running = {}
    if history.is_file():
        with _one_at_a_time(folder / "events.lock"):
            snapshot = repo.command_fact("retained history", top, dict) if share_history else None
            for row in state_event_log.history_rows(folder, snapshot):
                item = row.get("item")
                if not isinstance(item, str) or not repo.ITEM.fullmatch(item):
                    continue
                owners.add(item)
                if row.get("event") == "item finished":
                    finished.add(item)
                if row.get("event") == "run end":
                    running.pop(row.get("run_id"), None)
                elif row.get("event") == "run start" and isinstance(row.get("process"), dict):
                    running[row.get("id")] = (item, row["process"])
                if row.get("kind") == "review" and row.get("event") == "run start":
                    name = f"review-{row.get('id')}.log"
                    if name in files:
                        outputs.setdefault(name, set()).add(item)

    landed = repo.run("git", "ls-tree", "-r", "--name-only", plan_records.landed_ref(top), "--", ".factory", cwd=top)
    for rel in landed.stdout.splitlines():
        if (state := event_log.STATE.fullmatch(rel)) and (state["task"] or state["fix"]):
            finished.add(state["fix"] or f"{state['key']}/{state['task']}")
    root = machine.main_checkout(top).as_posix()
    active = {entry["item"] for entry in machine.entries(read_only=True)
              if entry.get("repo_root") == root and entry.get("item")}
    active.update(item for item, process in running.values()
                  if isinstance(process.get("pid"), int) and event_log._running(process))
    for name, items in outputs.items():
        if len(items) == 1:
            builds.setdefault(next(iter(items)), set()).add(files[name])
    if files and finished:
        for entry in plan_records.live_worktree_entries(top):
            branch = entry.get("branch", "").removeprefix("refs/heads/")
            if found := task.branch_item(branch, Path(entry["worktree"])):
                owners.add(found[0])
    names: dict[str, set[str]] = {}
    for item in owners | finished | active:
        names.setdefault(item.replace("/", "-").casefold(), set()).add(item)

    deferred = set()
    for item in ({only} if only else finished):
        flat = item.replace("/", "-")
        paths = builds.get(item, set()).copy()
        key = f"worktree-{flat.casefold()}"
        guard = files.get(key + ".guard")
        if names[flat.casefold()] == {item}:
            paths.update(files[name] for name in (f"work-{flat}.log", f"review-{flat}.json",
                                                  f"pr-body-{flat}.md") if name in files)
        else:
            guard = None
        if not paths and not guard:
            continue
        deferred.add(item)
        if item in active:
            continue
        with suppress(OSError):
            if guard:
                with _idle(guard) as idle:
                    if not idle or any(not _dropped_if_dead(p) for p in folder.glob(key + ".*.use")):
                        continue
                    _clean_item(top, folder, item, paths)
                _dropped_if_dead(guard)
            elif names[flat.casefold()] != {item} or not any(
                    not _dropped_if_dead(p) for p in folder.glob(key + ".*.use")):
                _clean_item(top, folder, item, paths)
            if not any(p.exists() for p in paths):
                deferred.discard(item)

    for path, item in large.items():
        if item in active or not path.exists():
            continue
        if path in builds.get(item, ()) and (item in finished or (folder / "ready" / f"{item}.json").exists()):
            continue
        lock = path.with_suffix(".lock")
        with suppress(OSError, ValueError), _idle(path.with_suffix(".guard")) as idle:
            if idle and event_log.lock_alive(lock) is False:
                record = read_record(path.with_suffix(".json"))
                if any(record.get(k) for k in ("pending", "question", "native_round")):
                    continue
                if path in builds.get(item, ()):
                    saved = record.get("conversation")
                    with path.open("rb") as log:
                        turns = (json.loads(line) for line in log if line.endswith(b"\n"))
                        if any(not isinstance(turn, dict) or turn.get("conversation") not in (None, saved)
                               for turn in turns):
                            continue
                trim_thread(path)
    if oversized and not only:
        clean_test_output(top)
        output_ids = {path.stem.partition("-")[2] for pattern in ("review-*.log", "test-*.log")
                      for path in folder.glob(pattern)}
        state_event_log.compact(folder, deferred, output_ids)


def retain_local(top: Path, *, share_history: bool = False) -> None:
    """Run before a command reads shared history, including in an idle checkout."""
    from forge import runner_log

    folder = repo._common_path(top) / "forge"
    if folder.is_dir():
        with suppress(OSError):
            runner_log.retain(folder)
        with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
            _maintain(top, folder, share_history=share_history)


def clean_finished_item(top: Path, item: str) -> None:
    """Run after the last use of the pull request draft and worktree guard."""
    with suppress(OSError, ValueError, subprocess.SubprocessError, repo.Refused):
        _maintain(top, repo._common_path(top) / "forge", item)
