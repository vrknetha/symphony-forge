"""Recover local stops, shared inventory items, and pending cleanups for the runner."""
from __future__ import annotations

import contextlib
import errno
import json
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo
from forge.workflows import close, stop_records as _stop_records
from forge.workflows.runner_questions import _MARKER


classify = _stop_records.classify
payload = _stop_records.payload
def share(top: Path, item: str, record: dict[str, Any], *, clear: bool = False) -> bool:
    from forge.workflows import owner_choices

    return owner_choices.share_stop(top, item, record, clear=clear)


def update_branch(tree: Path, item: str, branch: str, head: str) -> None:
    """Use close's clean update before selecting the release for this checkout."""
    from forge.workflows import task_records as task

    default = repo.default_branch(tree)
    repo.git("fetch", "-q", "origin", default, cwd=tree)
    if task._merged(f"origin/{default}", item, tree):
        return
    pr = close._pull_request(tree, branch) or {}
    if repo.current_branch(tree) != branch or repo.git("rev-parse", "HEAD", cwd=tree) != head:
        raise repo.Refused("The work branch changed during recovery.", f"Run forge land {item}")
    if repo.git("status", "--porcelain", cwd=tree):
        raise repo.Refused("Uncommitted files block the merge from the default branch.",
                           f"Commit or hand back the changes, then run forge land {item}")
    trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages", "HEAD", f"origin/{default}", cwd=tree)
    if trial.returncode == 1:
        raise repo.Refused("Resolve the merge conflicts before Forge can continue.",
                           f"Merge the default branch, resolve the conflicts, then run forge land {item}")
    trial.check_returncode()
    close._merge_default(tree, item, branch, default, {**pr, "mergeStateStatus": "BEHIND"},
                         repo.config(tree), refreshed=True, publish=False)


from forge.workflows import stop_records as _stop_records

stop_body = _stop_records.stop_body





def _has_candidates(top: Path) -> bool:
    """Whether local Git, origin Forge refs/start tags, cached PRs or cleanup records exist."""
    from forge.workflows import board_facts, recovery, status_facts
    from forge.workflows import plan_records

    if (any(recovery._items(b) for b in plan_records.worktrees(top))
            or board_facts.cached_open_prs(top)
            or recovery.cleanup_record_items(top)):
        return True
    for ref in status_facts.branch_tips(top):
        for prefix in ("refs/heads/", "refs/remotes/origin/"):
            if ref.startswith(prefix) and recovery._items(ref.removeprefix(prefix)):
                return True
    return bool(recovery._published(top))


def inventory(top: Path, *, remote: bool = True) -> dict[str, Any]:
    """Read the shared recovery inventory for one runner pass."""
    from forge.workflows import board_facts, recovery, workqueue
    from forge.workflows import plan_records

    with repo.command_cache(snapshot=True):
        landed = plan_records.landed_ref(top)
        history = (workqueue.eligibility_history(top)
                   if repo.run("git", "rev-parse", "-q", "--verify", f"{landed}^{{commit}}", cwd=top).returncode == 0
                   else None)
        if not remote:
            return recovery.inventory(top, board_facts.cached_open_prs(top), set(), history=history, remote=False)
        if not _has_candidates(top):
            return {}
        merged: set[str] = set()
        if shutil.which("gh"):
            live_open = board_facts._listing(top, "open", fields=board_facts.QUEUE_OPEN)
            if live_open is not None:
                board_facts.save_open_snapshot(top, live_open)
                opened = live_open
            else:
                opened = board_facts.cached_open_prs(top)
            live_merged = board_facts._listing(top, "merged", fields="headRefName,isCrossRepository")
            if live_merged is not None:
                merged = board_facts.same_repo_branches(live_merged)
        else:
            opened = board_facts.cached_open_prs(top)
        return recovery.inventory(top, opened, merged, history=history, remote=True)


def _viewer_login(top: Path, login_cache: list[str | None]) -> str | None:
    from forge.workflows import task_records as task

    if not login_cache:
        login_cache.append(task.github_login(top, warn=False))
    return login_cache[0]


def _viewer_email(top: Path, email_cache: list[str | None]) -> str | None:
    if not email_cache:
        identity = repo.run("git", "var", "GIT_AUTHOR_IDENT", cwd=top)
        match = re.search(r"<([^<>]+)> \d+ [+-]\d+", identity.stdout) if identity.returncode == 0 else None
        email_cache.append(match[1] if match else None)
    return email_cache[0]


_START_AUTHOR_CACHE: dict[tuple[Path, str, str], str] = {}


def _start_author_email(top: Path, head: str, item: str) -> str:
    if not head:
        return ""
    rel = repo.state_path(item)
    key = (repo._common_path(top), head, rel)
    if key in _START_AUTHOR_CACHE:
        return _START_AUTHOR_CACHE[key]
    done = repo.run(
        "git", "log", "-1", "--diff-filter=A", "--no-renames",
        "--format=%ae", head, "--", rel,
        cwd=top,
    )
    if done.returncode != 0:
        return ""
    email = done.stdout.strip()
    if len(_START_AUTHOR_CACHE) > 1024:
        _START_AUTHOR_CACHE.clear()
    _START_AUTHOR_CACHE[key] = email
    return email


def _assigned_owner(
    top: Path,
    item: str,
    entries: dict[str, Any] | None = None,
    *,
    is_story: bool = False,
    plan_text: str = "",
) -> str:
    from forge.workflows import plan_records, task_records as task

    if is_story:
        return task.owner(plan_text or "") or ""
    if "/" not in item:
        return ""
    key, tid = item.split("/", 1)
    if not plan_text and entries is not None:
        story_entry = entries.get(key)
        if story_entry and story_entry.branch == f"story/{key}":
            plan_text = story_entry.plan or ""
    if not plan_text:
        plan_text = plan_records._plan(top, key, history=repo.transport.history_snapshot(top)) or ""
    if not plan_text:
        return ""
    row = task.rows(task.sections(plan_text)).get(tid, {})
    return task.developer(row) or task.owner(plan_text) or ""


def _assigned_to_other(
    top: Path,
    item: str,
    login_cache: list[str | None],
    entries: dict[str, Any] | None = None,
    *,
    is_story: bool = False,
    plan_text: str = "",
) -> bool:
    assigned = _assigned_owner(top, item, entries, is_story=is_story, plan_text=plan_text)
    if not assigned:
        return False
    login = _viewer_login(top, login_cache)
    return not (login and assigned.casefold() == login.casefold())


def _owned_by_viewer(
    top: Path,
    entry: Any,
    entries: dict[str, Any],
    login_cache: list[str | None],
    email_cache: list[str | None],
) -> bool:
    """Whether a remote-only item without a published routine stop belongs to this developer."""
    is_story = entry.branch.startswith("story/")
    assigned = _assigned_owner(top, entry.item, entries, is_story=is_story, plan_text=entry.plan or "")
    if assigned:
        login = _viewer_login(top, login_cache)
        return bool(login and assigned.casefold() == login.casefold())

    started_by = entry.state.get("started_by")
    if isinstance(started_by, str) and started_by.strip():
        login = _viewer_login(top, login_cache)
        return bool(login and started_by.strip().casefold() == login.casefold())

    pr_author = ((entry.pr or {}).get("author") or {}).get("login")
    if isinstance(pr_author, str) and pr_author.strip():
        login = _viewer_login(top, login_cache)
        return bool(login and pr_author.strip().casefold() == login.casefold())

    start_email = _start_author_email(top, entry.head, entry.item)
    viewer_email = _viewer_email(top, email_cache)
    return bool(start_email and viewer_email and start_email.casefold() == viewer_email.casefold())


def partition(
    top: Path,
    entries: dict[str, Any],
    quiet: set[tuple[Path, str]],
    forge_dir: Path,
) -> tuple[
    list[tuple[str, str, Path | None, dict[str, Any]]],
    dict[str, tuple[Path | None, str]],
    set[str],
    bool,
    set[str],
]:
    """Split the shared inventory into runner work items, eligible plans, approved stories and tidy flag."""
    from forge.workflows import planrun, stop_records as stops, upgrade, work_queue

    work_items: list[tuple[str, str, Path | None, dict[str, Any]]] = []
    plans: dict[str, tuple[Path | None, str]] = {}
    approved_stories: set[str] = set()
    needs_tidy = False
    login_cache: list[str | None] = []
    email_cache: list[str | None] = []
    for item, entry in entries.items():
        if entry.action == "cleanup":
            if not entry.reason:
                needs_tidy = True
            continue
        if entry.action not in ("local", "pickup"):
            continue
        if entry.branch.startswith("story/"):
            if entry.path is not None:
                if planrun.eligible(item, entry.path, forge_dir / f"plan-{item}.lock"):
                    if not ((top, item) in quiet or stops.stopped(top, item) or stops.parked(top, item, entry.path)):
                        plans[item] = (entry.path, "")
                elif entry.state.get("approval") or entry.state.get("status") == "approved":
                    approved_stories.add(item)
            elif entry.state.get("approval") or entry.state.get("status") == "approved":
                approved_stories.add(item)
            elif entry.waiting_plan and not ((top, item) in quiet or stops.stopped(top, item)
                                             or stops.parked(top, item, None)):
                if _owned_by_viewer(top, entry, entries, login_cache, email_cache):
                    plans[item] = (None, entry.head)
            continue
        if item.startswith(upgrade.PREFIX):
            release = item.removeprefix(upgrade.PREFIX).replace("-", ".")
            if upgrade.made(item, entry.state, release):
                continue
        shared = work_queue.published_stop(entry.pr)
        if shared is not None and shared.get("kind") != "routine":
            if entry.path is None or shared.get("head") == entry.head:
                continue
        if entry.path is None:
            if shared is None:
                if not _owned_by_viewer(top, entry, entries, login_cache, email_cache):
                    continue
            elif _assigned_to_other(top, item, login_cache, entries):
                continue
        work_items.append((item, entry.branch, entry.path, entry.state))
    return work_items, plans, approved_stories, needs_tidy, set(entries)


def _schedule_pending_retry(
    top: Path,
    item: str,
    record: dict[str, Any],
    attempts: dict[tuple[Path, str], int],
    retries: dict[tuple[Path, str], float],
    now: float,
    retry_wait: Callable[[int], float],
    *,
    quiet: set[tuple[Path, str]] | None = None,
) -> bool:
    from forge.workflows import plan_records

    key = (top, item)
    registered = {Path(e["worktree"]).resolve() for e in plan_records.live_worktree_entries(top)}
    paths = {Path(record["original_path"]).resolve(), Path(record["moved_path"]).resolve()}
    if paths & registered:
        count = attempts.get(key, 0)
        if count < 2:
            attempts[key] = count + 1
            retries[key] = now + retry_wait(count)
            return True
        if quiet is not None:
            quiet.add(key)
    attempts.pop(key, None)
    retries.pop(key, None)
    return False


def retry_pending_cleanups(
    top: Path,
    attempts: dict[tuple[Path, str], int],
    retries: dict[tuple[Path, str], float],
    now: float,
    retry_wait: Callable[[int], float],
    log: Callable[[Path, str], None],
    *,
    schedule_only: bool = False,
    quiet: set[tuple[Path, str]] | None = None,
) -> tuple[set[str], list[str]]:
    """Retry pending merged-worktree cleanups, bounding retries to still-registered checkouts."""
    from forge.workflows import event_log, recovery, stop_records as stops, worktree_recovery

    pending = recovery.pending_cleanups(top)
    active: set[str] = set()
    completed: list[str] = []
    for item, record in pending.items():
        key = (top, item)
        if quiet is not None and key in quiet:
            continue
        if key in retries and now < retries[key]:
            active.add(item)
            continue
        if schedule_only:
            if _schedule_pending_retry(top, item, record, attempts, retries, now, retry_wait, quiet=quiet):
                active.add(item)
            continue
        try:
            finished = worktree_recovery.finish_pending(top, record)
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise
            log(top, f"[runner] pending cleanup failed for {item}: {exc}\n")
            finished = False
        except (subprocess.SubprocessError, repo.Refused) as exc:
            log(top, f"[runner] pending cleanup failed for {item}: {exc}\n")
            finished = False
        if finished:
            attempts.pop(key, None)
            retries.pop(key, None)
            stops.lift(top, item)
            with contextlib.suppress(OSError, subprocess.SubprocessError, repo.Refused):
                from forge.workflows import doctor
                doctor.clean_finished_item(top, item)
            completed.append(item)
        elif _schedule_pending_retry(top, item, record, attempts, retries, now, retry_wait, quiet=quiet):
            active.add(item)
    return active, completed


def scan_repo(
    top: Path,
    *,
    use_recovery: bool,
    remote_scan: bool = True,
    quiet: set[tuple[Path, str]],
    forge_dir: Path,
    attempts: dict[tuple[Path, str], int],
    retries: dict[tuple[Path, str], float],
    now: float,
    retry_wait: Callable[[int], float],
    log: Callable[[Path, str], None],
    current: set[str],
    unstarted: dict[str, dict[str, str]],
) -> tuple[
    list[tuple[str, str, Path | None, dict[str, Any]]],
    dict[str, tuple[Path | None, str]],
    set[str],
    set[str],
    set[str],
    bool,
    bool,
]:
    """Collect work items, plans and pending cleanups for one repo pass."""
    from forge.workflows import planrun, stop_records as stops, work_queue
    from forge.workflows import plan_records

    if not use_recovery:
        plans = {key: (tree, "") for key, tree in plan_records.stories_here(top).items()
                 if (top, key) not in quiet and not stops.stopped(top, key)
                 and not stops.parked(top, key, tree)
                 and planrun.eligible(key, tree, forge_dir / f"plan-{key}.lock")}
        return work_queue.runner_local_started(top), plans, set(), set(), set(), False, False
    pending_active, pending_done = retry_pending_cleanups(top, attempts, retries, now, retry_wait, log, quiet=quiet)
    with repo.command_cache(snapshot=True):
        local_items, plans, approved, needs_tidy, keys = partition(
            top, inventory(top, remote=remote_scan), quiet, forge_dir)
    current |= approved
    for item in keys:
        unstarted.pop(item, None)
    return local_items, plans, pending_active, approved, keys, needs_tidy, bool(pending_done)


def routine_claims(
    top: Path,
    *,
    running: dict[tuple[Path, str], Any],
    quiet: set[tuple[Path, str]],
    polling: dict[tuple[Path, str], Any],
    merged_items: list[str],
    retries: dict[tuple[Path, str], float],
    now: float,
) -> tuple[dict[str, str], set[str]]:
    """Return routine-recovery candidates and active remote claim branches for one repo."""
    from forge.workflows import runner_claim, stop_records as stops, work_queue

    unfinished_items, _ = work_queue.unfinished(top)
    shared_stops = stops._read(stops._path(top)).get("shared_stops", {})
    eligible_by_branch = {
        entry.branch: entry.item
        for entry in unfinished_items.values()
        if entry.kind in ("task", "fix") and entry.unstarted_row is None
        and (entry.remote_ref or entry.pr is not None or entry.item in shared_stops)
        and (top, entry.item) not in running and (top, entry.item) not in quiet
        and (top, entry.item) not in polling and not stops.stopped(top, entry.item)
        and entry.item not in merged_items
        and ((top, entry.item) not in retries or now >= retries[(top, entry.item)])
        and (entry.tree is None and not entry.local_ref or not stops.parked(top, entry.item, entry.tree))
    }
    published_routine = runner_claim.routine_candidates(top, eligible_by_branch, shared_stops)
    if published_routine:
        login_cache: list[str | None] = []
        published_routine = {
            item: branch for item, branch in published_routine.items()
            if (unfinished_items[item].tree is not None
                or not _assigned_to_other(top, item, login_cache))
        }
    active_claims = runner_claim.active_claimed_branches(top) if eligible_by_branch else set()
    return published_routine, active_claims


def claim_routine(
    top: Path,
    item: str,
    branch: str,
    *,
    has_tree: bool,
    active_claims: set[str],
    log: Callable[[Path, str], None],
) -> tuple[str, Any, str | None, bool, str]:
    """Inspect and acquire a remote recovery claim for a published routine candidate."""
    from forge.workflows import owner_choices, pr_lookup, runner_claim

    try:
        candidate = runner_claim.inspect_candidate(
            top, item, branch,
            pull_request=pr_lookup._pull_request,
            merger_fn=owner_choices.merger,
        )
        if candidate is None:
            if branch in active_claims or runner_claim.active_remote_claim(top, branch):
                return "wait", None, None, False, ""
            return ("skip" if not has_tree else "proceed"), None, None, False, ""
        claim = runner_claim.acquire(top, branch, candidate.head)
    except (repo.Refused, subprocess.CalledProcessError, ValueError) as exc:
        log(top, f"[runner] Recovery claim failed for {item}: {exc}\n")
        return "error", None, None, False, f"Forge could not claim {item} for recovery."
    if not claim:
        return "wait", None, None, False, ""
    recipient = candidate.shared.get("recipient_login")
    originating = runner_claim.is_originating_checkout(top, item, branch, candidate.head)
    return "proceed", claim, recipient, originating, ""


def refresh_after_tidy(
    top: Path,
    *,
    use_recovery: bool,
    quiet: set[tuple[Path, str]],
    forge_dir: Path,
    attempts: dict[tuple[Path, str], int],
    retries: dict[tuple[Path, str], float],
    now: float,
    retry_wait: Callable[[int], float],
    log: Callable[[Path, str], None],
) -> tuple[
    list[tuple[str, str, Path | None, dict[str, Any]]],
    dict[str, tuple[Path | None, str]] | None,
    set[str],
]:
    """Refresh work items and schedule any newly created pending cleanups after tidy_finished."""
    from forge.workflows import work_queue

    if not use_recovery:
        return work_queue.runner_local_started(top), None, set()
    pending_active, _ = retry_pending_cleanups(
        top, attempts, retries, now, retry_wait, log, schedule_only=True, quiet=quiet)
    local_items, plans, *_ = partition(top, inventory(top, remote=False), quiet, forge_dir)
    return local_items, plans, pending_active


def publish_owner_stop(top: Path, item: str, branch: str, message: str,
                       recipient_login: str | None, *, originating: bool,
                       remove_worktree: bool = True) -> bool:
    """Publish a newly raised owner decision to the pull request for its recorded owner."""
    from forge.workflows import runner_questions, stop_records as stops
    from forge.workflows import codex_records as codex

    pr = close._pull_request(top, branch)
    if not pr or pr.get("state") != "OPEN":
        return False
    tree = stops._worktree(top, item)
    head = pr.get("headRefOid") or (repo.git("rev-parse", "HEAD", cwd=tree) if tree != top else "")
    if not head:
        return False
    body, _, step = message.partition("\nNext: ")
    record: dict[str, Any] = {
        "branch": branch,
        "head": head,
        "kind": "owner",
        "reason": body.strip() or f"{item} needs the owner.",
        "next_step": step.strip() or "forge next",
        "recipient_login": recipient_login,
        "retry_at": None,
    }
    if tree != top:
        sig = stops._sig(top, item, tree)
        if source := runner_questions.source(top, item, tree, message, sig):
            record["question"] = {
                "id": source[0],
                "text": source[1],
                "first_accepted_at": None,
            }
    shared = share(top, item, record)
    if (remove_worktree and not originating and tree != top and tree.is_dir()
            and not codex.record(top, item).get("question")
            and repo.run("git", "rev-parse", "HEAD", cwd=tree).stdout.strip() == head
            and not repo.git("status", "--porcelain", cwd=tree)):
        if repo.run("git", "worktree", "remove", str(tree), cwd=top).returncode == 0:
            repo.run("git", "branch", "-D", branch, cwd=top)
    return shared
