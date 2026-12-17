"""Waiting through gh for every check on the pull request's head commit.

Every check on the head must be green, and each check forge.toml names must be there and succeed.
A check forge.toml doesn't name also passes when GitHub skipped it or called it neutral, as
GitHub's own merge box does (a job that runs only on tags is skipped on every pull request). A
named check that hasn't reported, or a GitHub API error, is "not green yet" with the reason.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from forge import citime, github_watch, repo
from forge.git import github
from forge.process_control import identity

REFUSALS = {
    "mixed_removal": ("Removed checks: {names}. Close refuses check removal with other changes.",
                      "land the removal in its own fix. Change only the checks list and test_place, "
                      "and keep only the changes from forge sync in the workflows and AGENTS.md. "
                      "Then close this change."),
    "red": ("Checks failed on the pull request: {names}.", "forge work {item}"),
    "timeout": ("On the pull request, the tests ran out of time{duration}.",
                "rerun the tests job, or split the suite, then forge close {item}"),
    "not_green": ("The checks are not green yet: {reason}.", "forge close {item}"),
    "connection": ("GitHub did not answer while Forge was checking status.", "forge close {item}"),
    "evidence_pending": ("Evidence is pending: {reason}.", "forge {command} {item}"),
    "wait_ended": ("The check wait ended: {reason}. No decision is needed. "
                   "Run forge land again to resume without restarting checks.", "forge land {item}"),
    "no_start": ("The review check failed to start on GitHub.",
                 "push a new commit or reopen the pull request on GitHub, so the check starts again"),
    "conflict": ("GitHub reports this pull request clashes with the default branch, so it runs no checks on it.",
                 "forge close {item}, which brings the default branch in"),
    "head_changed": ("The pull request has a new commit.", "forge close {item}, to check the new commit"),
}
PASS, PENDING, RED, SKIPPED, QUEUED = "pass", "pending", "red", "skipped", "queued"
POLL = float(os.environ.get("FORGE_CHECKS_POLL", "60"))
# One CLI process can wait before a push, after it, and again during merge.
_progress_at: float | None = None


def evidence_pending(item: str, reason: str, command: str = "close") -> None:
    repo.refuse(REFUSALS["evidence_pending"], reason=reason, command=command, item=item)


@contextmanager
def phase(top: Path, item: str, name: str):
    """A close can reach its decision before it publishes the final history."""
    with ExitStack() as timing:
        result = timing.enter_context(repo.record_run(top, item, "forge", phase=name))
        result["phase"] = name

        def finish(outcome: str = "completed") -> None:
            result["outcome"] = outcome
            timing.close()

        yield finish
        finish()


@contextmanager
def track_close(top: Path, item: str):
    from forge import stops

    with ExitStack() as recovery, stops.track_refusal(top, item, top):
        with phase(top, item, "close") as finish:
            try:
                yield finish
            except repo.Refused as error:
                # The refusal handler fetches failure logs before land resumes.
                if error.entry is REFUSALS["red"]:
                    recovery.enter_context(phase(top, item, "check_recovery"))
                raise


def publish_on_exit(top: Path, item: str, run: Callable[[], int]) -> int:
    """Flush newly saved records when close stops before its normal push."""
    from forge import close, review, runner_claim, story
    # Picking up the item already read this command's worktree snapshot.
    trees = story.worktree_entries(top)
    current = next(tree for tree in trees if Path(tree["worktree"]).resolve() == top.resolve())
    before, branch = current["HEAD"], current["branch"].removeprefix("refs/heads/")
    main = repo.forge_dir(top).parent.parent
    flush = True
    try:
        result = run()
        flush = result != 0
        return result
    except runner_claim.ClaimLost:
        flush = False
        raise
    except subprocess.CalledProcessError as error:
        # The push already exhausted its bounded retries; keep the records local.
        command = error.cmd[:2]
        flush = command != ["git", "push"]
        if command in (["git", "add"], ["git", "commit"], ["git", "push"]):
            problem = (error.stderr or str(error)).strip()
            action = "commit the item record" if flush else "push the branch"
            repo.refuse((f"Git could not {action}.\n{problem}", "forge close {item}"), item=item)
        raise
    finally:
        # Windows can keep the folder after Git removes the checkout registration.
        # Ask the surviving main checkout whether this branch still owns that folder.
        if (flush and (attached := repo.git("branch", "--list", branch, "--format=%(worktreepath)", cwd=main))
                and Path(attached).resolve() == top.resolve()):
            saved = repo.git("log", "--format=", "--name-only", f"{before}..HEAD", cwd=top).splitlines()
            remote = repo.run("git", "rev-parse", f"origin/{branch}", cwd=top)
            if (any(path.startswith(review.BOOKKEEPING) or repo.SIGNOFF.fullmatch(path) for path in saved)
                    and remote.stdout.strip() != repo.git("rev-parse", "HEAD", cwd=top)):
                close._push_ready(top, branch, reviewed=True)


def push_after_checks(top: Path, branch: str, *, reviewed: bool = False,
                      slot: Callable[[bool], None] | None = None, wait: bool = True) -> bool:
    """Wait before record pushes, but flush saved records even when the wait stops."""
    from forge import close, review
    item = (review.branch_item(branch, top) or (branch, {}))[0]
    if not wait:
        try:
            idle = after_code_ci(top, item, branch, repo.config(top), wait=False)
        except repo.Refused:
            # Keep the choice local if GitHub cannot confirm the code run is idle.
            return False
        if not idle:
            return False
        return close._push_ready(top, branch, reviewed=reviewed, wait=False)
    try:
        after_code_ci(top, item, branch, repo.config(top), slot)
    finally:
        close._push_ready(top, branch, reviewed=reviewed)
    return True


def _notice(message: str) -> None:
    global _progress_at
    now = time.monotonic()
    if _progress_at is None or now - _progress_at >= 300:
        print(message, flush=True)
        _progress_at = now


def required(top: Path, default: str, head: str = "HEAD") -> list[str] | None:
    """A check removal travels alone, apart from its records and synced check guidance."""
    from forge import fullrun, prcheck, review, story, sync

    after = story.show(top, head, "forge.toml")
    landed = story.show(top, f"origin/{default}", "forge.toml")
    if after == landed:
        return None
    base = repo.git("merge-base", f"origin/{default}", head, cwd=top)
    before = story.show(top, base, "forge.toml")
    old, new = (tomllib.loads(text or "") for text in (before, after))
    previous, current = old.get("checks", []), new.get("checks", [])
    removed = sorted(set(previous) - set(current))
    if not removed:
        return None
    files = repo.git("diff", "--name-only", "--no-renames", "-z",
                     base, head, cwd=top).split("\0")
    workflows = (prcheck.WORKFLOW_PATH, prcheck.REVIEW_WORKFLOW_PATH, fullrun.FALLBACK_PATH)
    others = [path for path in files if path and path not in ("forge.toml", *workflows)
              and not path.startswith(review.BOOKKEEPING)]
    affected_workflows = [workflow for workflow in workflows if workflow in files]
    sync_agents = others == ["AGENTS.md"] and repo.test_place(old) != repo.test_place(new)
    if affected_workflows or sync_agents:
        cfg = repo._config_text(after or "")
        if sync_agents and sync.synced(top, cfg, base, head, ["AGENTS.md"]):
            others.remove("AGENTS.md")
        if affected_workflows:
            shipped = {**prcheck.ships(top, cfg), **fullrun.ships(top, cfg)}
            for workflow in affected_workflows:
                expected = shipped.get(workflow)
                if workflow == fullrun.FALLBACK_PATH and expected == "":
                    expected = None
                if story.show(top, head, workflow) != expected:
                    others.append(workflow)
    for config in (old, new):
        for key in ("checks", "test_place"):
            config.pop(key, None)
    if others or old != new or set(current) - set(previous):
        repo.refuse(REFUSALS["mixed_removal"], names=", ".join(removed))
    landed = tomllib.loads(landed or "")
    return [name for name in landed.get("checks", []) if name in current]


def wait(top: Path, item: str, sha: str, names: list[str], *, branch: str,
         progress: bool = False, slot: Callable[[bool], None] | None = None,
         command: str = "close", home: Path | None = None,
         tests_pr: int | None = None) -> dict[str, Any] | None:
    """Wait for green checks on sha; land renews its deadline on observed check progress."""
    home = home or top  # where the item's own state file lives; top runs the gh and git calls
    worker_round = (repo.read_state(item, home) or {}).get("round", 0)
    shared = required(top, repo.default_branch(top), sha)
    if shared is not None and tests_pr is None:
        names = shared
    start, clock = repo.now(), time.monotonic()
    report_time = False
    failed = False

    # The waiting process: forge land --all leaves out a change only while that process runs.
    with repo.record_run(top, item, "ci", process=identity(os.getpid()), command=command,
                         round=worker_round) as result:
        result.update(outcome="unknown", state="unknown")
        try:
            with github.check_wait(top, slot, poll=POLL, item=item) as (admit, waiting, report_pools):
                with github_watch.subscribe(top, branch, sha, POLL) as watch:
                    tests_run = _wait(top, item, sha, names, branch, progress, result, waiting, admit,
                                      watch, report_pools=report_pools, retry_review=command == "close",
                                      tests_pr=tests_pr)
            report_time = True
        except repo.Refused as error:
            report_time = error.entry in (REFUSALS["red"], REFUSALS["timeout"])
            failed = report_time
            if error.entry is REFUSALS["red"]:
                result["outcome"] = "failed"
            result["reason"] = str(error).split("\n", 1)[0]
            raise
        except KeyboardInterrupt:
            if result["state"] in ("queued", "running"):
                result["outcome"] = "gave_up_" + result["state"]
            result["reason"] = "Interrupted by Ctrl-C."
            raise
        finally:
            if report_time:
                citime.report(top, branch, current=failed)
            repo.record_event(top, item, "CI result", commit=sha, start=start, **result)
            repo.record_timing(top, item, "CI wait", start, clock, result["outcome"], worker_round=worker_round)
    return tests_run


def let_finish(top: Path, item: str, sha: str, names: list[str], branch: str,
               slot: Callable[[bool], None] | None = None) -> None:
    """Wait while any check on sha, except Forge's own review, is queued or running. Close calls
    this before it pushes a record-only commit: that push cancels the run in progress, so the
    record's own run could not reuse its result. Waiting reuses _seen and the wait's slot idea
    (a running wait lends the land queue place back) and needs no change to the workflow.
    A workflow can be queued before its job checks exist. Inspect the branch's recent
    workflows too, including retries on earlier heads with the same code."""
    with github.check_wait(top, slot, poll=POLL, item=item) as (admit, waiting, report_pools):
        with github_watch.subscribe(top, branch, sha, POLL, pull=False) as watch:
            _let_finish(top, item, sha, names, branch, waiting, admit, watch=watch, report_pools=report_pools)


def _let_finish(top: Path, item: str, sha: str, names: list[str], branch: str,
                slot: Callable[[bool], None] | None, admit: Callable[[], None],
                *, wait: bool = True, watch: github_watch.Subscription | None = None,
                report_pools: Callable[..., None] | None = None) -> bool:
    explicit = "FORGE_CHECKS_WAIT" in os.environ
    timeout = float(os.environ.get("FORGE_CHECKS_WAIT", "600"))
    deadline = time.monotonic() + timeout
    same_code = {sha: True}
    retry_at = 0.0
    try:
        while True:
            if not retry_at:
                admit()
            retry_at = 0.0
            started = time.monotonic()
            if watch is not None:
                final_read = explicit and timeout > 0 and started >= deadline
                watch.begin_pass(fresh_since=deadline if final_read else None, keep_errors=final_read)
            try:
                seen, _, runs, _ = _seen(top, item, sha, names, watch=watch)
            except github_watch.ReadError as error:
                if not error.retry_at or time.monotonic() >= deadline:
                    _watch_refusal(item, error)
                retry_at = error.retry_at
                _rate_notice(retry_at)
                watch.pause(deadline, retry_at=retry_at)
                continue
            # This head predates the review record. Its review cannot be green yet.
            seen = [(name, PASS if name in ("forge-pr-check", "Review pull request") else state)
                    for name, state in seen]
            failed = False
            if wait:
                try:
                    if _recover(top, item, sha, names, runs, seen) and watch is not None:
                        watch.revalidate(active=True)
                    _pending(item, [name for name in names if name != "forge-pr-check"], seen)
                except repo.Refused as error:
                    if error.entry not in (REFUSALS["red"], REFUSALS["timeout"]):
                        raise
                    failed = True  # Still let an earlier same-code retry finish before publishing.
            states = [] if failed else [state for _, state in seen]
            # Active jobs already keep the wait open. Recovery also reads their workflow;
            # another read here can get ahead of its still-stale aggregate check.
            workflows = []
            if not any(state in (PENDING, QUEUED) for state in states):
                recent = _ask(top, item, ".workflow_runs",
                         "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                         "--raw-field", "per_page=30", "--raw-field", f"branch={branch}", paginate=False)
                for run in recent:
                    if run.get("event") == "pull_request_target":
                        continue
                    head = run.get("head_sha", sha)
                    if head == sha and failed:
                        continue  # This run reported red; only earlier retries can hold the records.
                    if head != sha and run.get("status") == "completed":
                        continue
                    if head not in same_code:
                        # Record pushes cancel the whole PR's workflow, including retries
                        # on an earlier head. Compare code once per immutable commit.
                        same_code[head] = repo.run(
                            "git", "diff", "--quiet", sha, head, "--", ".",
                            ":(exclude).factory/", ":(exclude)plans/spotted/", cwd=top).returncode == 0
                    if same_code[head]:
                        workflows.append(run)
            states.extend(QUEUED if run.get("status") == "queued" else PENDING
                          for run in workflows if run.get("status") != "completed")
            active = any(state in (PENDING, QUEUED) for state in states)
            # Missing checks belong to the final gate after push. Only existing
            # queued or running CI can be cancelled by publishing these records.
            if not wait or not active:
                return not active
            now = time.monotonic()
            if explicit and timeout > 0 and QUEUED in states:
                deadline = now + timeout
            left = float("inf") if active and not explicit else deadline - now
            if left <= 0 and started >= deadline:
                repo.refuse(REFUSALS["not_green"], item=item,
                            reason=f"GitHub has shown no check progress for {timeout / 60:g} minutes: "
                            "the code's checks are still queued or running")
            _notice("Waiting: the code's checks are still queued or running.")
            queued_pools, running_pools, unknown_queued = _pool_states(
                top, item, [] if failed else runs, [], workflows=workflows,
                ignore_names=frozenset({"forge-pr-check", "Review pull request"}))
            if report_pools is not None:
                report_pools(queued_pools, running_pools, unknown_queued, active=True)
            if slot is not None:
                slot(not github.all_ci_pools_blocked(top, queued_pools, unknown_queued))
            watch.pause(now + left)
    finally:
        if slot is not None:
            slot(False)


def after_code_ci(top: Path, item: str, branch: str, cfg: dict[str, Any],
                  slot: Callable[[bool], None] | None = None, *, wait: bool = True) -> bool:
    """Let the code's CI run end before close pushes only Forge's records on top of it."""
    from forge import close
    # Three dots: a replayed branch, whose remote head is no ancestor, shows its code and is skipped.
    # A branch with no remote head yet makes the diff fail, so nothing is running to wait for.
    changed = repo.run("git", "diff", "--name-only", "-z", "--no-renames", f"origin/{branch}...HEAD", cwd=top)
    paths = changed.stdout.split("\0")
    if (changed.returncode
            or any(path and not path.startswith((".factory/", "plans/spotted/"))
                   for path in paths)):
        return True
    remote, head = repo.git("rev-parse", f"origin/{branch}", "HEAD", cwd=top).splitlines()
    if remote == head or close.branch_pr(top, {"branch": branch}) is None:
        return True
    if not wait:
        return _let_finish(top, item, remote, cfg["checks"], branch, None, lambda: None, wait=False)
    let_finish(top, item, remote, cfg["checks"], branch, slot)
    return True


def _wait(top: Path, item: str, sha: str, names: list[str], branch: str, progress: bool,
          result: dict[str, Any], waiting: Callable[[bool], None], admit: Callable[[], None],
          watch: github_watch.Subscription, *, report_pools: Callable[..., None] | None = None,
          retry_review: bool = False, tests_pr: int | None = None) -> dict[str, Any] | None:
    # ponytail: an env override is the whole wait seam (tests set 0 to look once).
    timeout = float(os.environ.get("FORGE_CHECKS_WAIT", "1800" if progress else "600"))
    deadline = time.monotonic() + timeout
    previous = None
    queued_since = None
    requested: set[int] = set()
    review_retry = None
    retrying = False
    connection_delays = iter((1, 2, 4))
    rate_notice = 0.0
    retry_at = 0.0
    confirm_since = None
    matched_head = False
    while True:
        if not retry_at and confirm_since is None:
            admit()  # Retries and confirmation use the same admission.
        started = time.monotonic()
        final_read = timeout > 0 and started >= deadline
        watch.begin_pass(fresh_since=deadline if final_read else confirm_since, keep_errors=final_read)
        queued = False
        running = False
        queued_pools: set[str] = set()
        running_pools: set[str] = set()
        unknown_queued = False
        retry_at = 0.0
        try:
            try:
                tests_run = (_tests_workflow(top, item, sha, branch, tests_pr, watch)
                             if tests_pr is not None else None)
                seen, snapshot, check_runs, statuses = _seen(
                    top, item, sha, names, tests_run=tests_run, watch=watch)
                pr = watch.pull()
            except github_watch.ReadError as error:
                if error.retry_at:
                    raise
                _watch_refusal(item, error)
            if pr.get("headRefOid") == sha:
                matched_head = True
            elif matched_head and pr.get("headRefOid"):
                repo.refuse(REFUSALS["head_changed"], item=item)
            if progress and snapshot != previous:
                previous = snapshot
                deadline = time.monotonic() + timeout
            mergeable = pr.get("mergeable") if pr.get("headRefOid") == sha else None
            if mergeable == "CONFLICTING":
                repo.refuse(REFUSALS["conflict"], item=item)
            if tests_run is None:
                _cancel_superseded(top, item, check_runs, number=pr.get("number"), branch=branch,
                                   requested=requested)
            if tests_pr is None and not any(name == "forge-pr-check" or name == "Review pull request" and state != SKIPPED
                                            for name, state in seen):  # the pull_request workflow skips its own job of that name
                _no_start(top, item, sha, branch)  # before a red or timed-out test can hide it
            review_state = None
            if review_retry:
                run = _review_workflow(top, item, review_retry)
                if run.get("run_attempt") == 2 and run.get("status") == "completed":
                    review_retry = None
                else:
                    review_state = QUEUED if run.get("status") == "queued" else PENDING
            elif retry_review and tests_pr is None and pr.get("headRefOid") == sha:
                review_retry = _retry_failed_review(top, item, names, seen, statuses)
                if review_retry:
                    review_state = PENDING
            if review_state:
                retrying = True
                watch.revalidate(active=True)
            elif _recover(top, item, sha, names, check_runs, seen, workflow_run=tests_run):
                retrying = True
                watch.revalidate(active=True)  # Read the new attempt instead of cached failures.
            if review_state:
                # A fresh result on the current head can arrive before the old job finishes.
                reason = _pending(item, [], [("forge-pr-check", review_state)])
            else:
                reason = _pending(item, names, seen)  # Report failures even while siblings are active.
                active = [(name, state) for name, state in seen if state in (PENDING, QUEUED)]
                if active:
                    reason = _pending(item, [], active)
            if mergeable == "UNKNOWN":
                reason = reason or "GitHub has not determined whether this pull request can merge"
            queued = review_state == QUEUED or any(state == QUEUED for _, state in seen)
            running = review_state == PENDING or any(state == PENDING for _, state in seen)
            if queued or running:
                queued_pools, running_pools, unknown_queued = _pool_states(
                    top, item, check_runs, statuses, review_state=review_state)
                queued = queued or bool(queued_pools) or unknown_queued
                running = running or bool(running_pools)
            result["state"] = "running" if running else "queued" if queued else "unknown"
            if queued_pools or running_pools or unknown_queued:
                result["pools"] = {
                    pool: {"queued": pool in queued_pools, "running": pool in running_pools}
                    for pool in sorted(queued_pools | running_pools)
                }
                if unknown_queued:
                    result["unattributed_queued"] = True
        except github_watch.ReadError as error:
            retry_at = error.retry_at
            if rate_notice != retry_at:
                _rate_notice(retry_at)
                rate_notice = retry_at
            reason = str(error).rstrip(".")
            result["state"] = "unknown"
        except repo.Refused as error:
            if error.entry is REFUSALS["connection"]:
                delay = next(connection_delays, None)
                if delay is None or time.monotonic() + delay >= deadline:
                    raise
                if delay == 1:
                    print("Waiting for GitHub to answer. Forge will retry the check status.", flush=True)
                waiting(False)
                time.sleep(delay)
                continue
            if error.entry is not REFUSALS["not_green"]:
                watch.revalidate()  # A later gate must read fresh evidence after a refusal.
                raise
            if not progress:
                watch.revalidate()
                raise
            result["state"] = "unknown"
            reason = str(error).split("\n", 1)[0].removeprefix("The checks are not green yet: ").rstrip(".")
        else:
            connection_delays = iter((1, 2, 4))
            if not reason:
                # A check can pass before the PR head and the other checks are due again.
                if not final_read and confirm_since is None and watch.used_answers_before(started):
                    confirm_since = started
                    continue
                watch.revalidate()  # The next gate must check green answers again.
                result["outcome"] = "passed"
                return tests_run
        confirm_since = None
        if queued:
            now = time.monotonic()
            if queued_since is None:
                queued_since = now
            minute = int((now - queued_since) / 60)
            _notice(f"Waiting: checks queued for {minute} minutes during this wait; "
                    "shared runners may be busy or no runner may match the runner setting "
                    "in forge.toml.")
            if timeout > 0:
                deadline = now + timeout
        else:
            queued_since = None
            if running:
                _notice(f"Waiting: {reason}.")
                if "FORGE_CHECKS_WAIT" not in os.environ:
                    deadline = time.monotonic() + timeout
        # An explicit override still permits a bounded wait for operators.
        left = (float("inf") if (queued or running) and "FORGE_CHECKS_WAIT" not in os.environ
                else deadline - time.monotonic())
        # A read that crosses the deadline may have used answers due just after it began.
        if left <= 0 and started >= deadline:
            if result["state"] in ("queued", "running"):
                result["outcome"] = "gave_up_" + result["state"]
            if progress or running:
                reason = f"GitHub has shown no check progress for {timeout / 60:g} minutes: {reason}"
            if progress:
                repo.refuse(REFUSALS["wait_ended"], reason=reason, item=item)
            if retrying:
                evidence_pending(item, reason)
            repo.refuse(REFUSALS["not_green"], reason=reason, item=item)
        # Queued checks keep backpressure only on their own pools; free pools and local work can proceed.
        if not retry_at:
            if report_pools is not None:
                report_pools(queued_pools, running_pools, unknown_queued, active=True)
            waiting(not github.all_ci_pools_blocked(top, queued_pools, unknown_queued))
        watch.pause(time.monotonic() + left, retry_at=retry_at)


def _watch_refusal(item: str, error: github_watch.ReadError):
    if error.connection:
        repo.refuse(REFUSALS["connection"], item=item)
    repo.refuse(REFUSALS["not_green"], reason=str(error).rstrip("."), item=item)


def _rate_notice(deadline: float) -> None:
    when = datetime.fromtimestamp(time.time() + deadline - time.monotonic(), timezone.utc)
    print(f"GitHub rate limit reached. Wait until {when:%H:%M:%S UTC}, then continue.",
          file=sys.stderr, flush=True)


def own_runs(top: Path, item: str, sha: str) -> list[dict[str, Any]]:
    """Forge's own review runs on sha: forge.yml's pull_request_target run."""
    runs = _ask(top, item, ".workflow_runs", "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                "--raw-field", "per_page=100", "--raw-field", f"head_sha={sha}")
    return [run for run in runs if run.get("event") == "pull_request_target"
            and str(run.get("path", "")).partition("@")[0] == ".github/workflows/forge.yml"]


def _no_start(top: Path, item: str, sha: str, branch: str) -> None:
    """Stop when GitHub could not start Forge's review run for this branch's head commit."""
    try:
        runs = _ask(top, item, ".workflow_runs", "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                    "--raw-field", "per_page=100", "--raw-field", "event=pull_request_target",
                    "--raw-field", f"branch={branch}")
    except repo.Refused:
        return  # A failed side lookup must not end the wait; the check status itself still decides.
    if any(run.get("conclusion") == "startup_failure" and run.get("head_sha") == sha
           and str(run.get("path", "")).partition("@")[0] == ".github/workflows/forge.yml"
           for run in runs):
        repo.refuse(REFUSALS["no_start"])


def _tests_workflow(top: Path, item: str, sha: str, branch: str,
                    number: int, watch: github_watch.Subscription) -> dict[str, Any]:
    """An empty result keeps the tests wait pending until the workflow appears."""
    from forge import prcheck

    workflows = watch.rest(".workflow_runs", "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                           "--raw-field", "per_page=100", "--raw-field", f"head_sha={sha}")
    matches = []
    for run in workflows:
        if (run.get("event") != "pull_request"
                or str(run.get("path", "")).partition("@")[0] != prcheck.WORKFLOW_PATH
                or run.get("head_sha") != sha
                or not all(isinstance(run.get(key), int) for key in ("id", "check_suite_id", "run_attempt"))):
            continue
        pulls = run.get("pull_requests") or []
        if pulls and not any(pr.get("number") == number for pr in pulls):
            continue
        if not pulls and run.get("head_branch") != branch:
            continue
        matches.append(run)
    return max(matches, key=lambda run: (run.get("run_number", 0), run.get("run_attempt", 1)), default={})


def timeout_limit(top: Path, sha: str) -> int | None:
    """The generated test job's limit at the checked commit, when available locally."""
    if not sha:
        return None
    workflow = repo.run("git", "show", f"{sha}:.github/workflows/forge.yml", cwd=top)
    job = re.search(r"(?ms)^  tests:[ \t]*\n(.*?)(?=^  \S|\Z)", workflow.stdout)
    cap = re.search(r"(?m)^    timeout-minutes: (\d+)[ \t]*$", job[1]) if job else None
    return int(cap[1]) if cap else None


def cancelled_at_limit(run: dict[str, Any], limit: int | None) -> bool:
    """GitHub can cancel a test job rather than mark it timed out at its time limit."""
    name = str(run.get("name", ""))
    if (limit is None or run.get("status") != "completed" or run.get("conclusion") != "cancelled"
            or not (name == "tests" or name.startswith("tests (")
                    or re.fullmatch(r"test group \d+ of \d+", name))):
        return False
    seconds = _job_runtime_seconds(run)
    if seconds is None:
        return False
    return abs(seconds - limit * 60) <= 60


def _job_runtime_seconds(job: dict[str, Any]) -> float | None:
    """Return elapsed runner time only when GitHub confirms the job actually ran."""
    if not (job.get("runner_id") or any(step.get("started_at") for step in job.get("steps", []))):
        return None
    try:
        return (datetime.fromisoformat(job["completed_at"])
                - datetime.fromisoformat(job["started_at"])).total_seconds()
    except (KeyError, ValueError, TypeError):
        return None


def _action_job(top: Path, item: str, run: dict[str, Any]) -> dict[str, Any] | None:
    """Read the Actions job linked by a check run, if GitHub supplied one."""
    url = str(run.get("details_url", run.get("detailsUrl", "")))
    job_id = re.search(r"/actions/runs/\d+/job/(\d+)(?:\?|$)", url)
    if not job_id:
        return None
    jobs = _ask(top, item, "[.]", f"repos/{{owner}}/{{repo}}/actions/jobs/{job_id[1]}")
    return jobs[0] if jobs else None


def _pool_states(top: Path, item: str, runs: list[dict[str, Any]], statuses: list[dict[str, Any]], *,
                 review_state: str | None = None, workflows: list[dict[str, Any]] = (),
                 ignore_names: frozenset[str] = frozenset()) -> tuple[set[str], set[str], bool]:
    def fetch(field: str, endpoint: str) -> list[dict[str, Any]] | None:
        try:
            return _ask(top, item, field, endpoint, paginate=False)
        except repo.Refused:
            return None

    return github.pool_states(top, runs, statuses, fetch, review_state=review_state,
                              workflows=workflows, ignore_names=ignore_names)


def _review_workflow(top: Path, item: str, run_id: str) -> dict[str, Any]:
    runs = _ask(top, item, "[.]", f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}")
    return runs[0] if runs else {}


def _retry_failed_review(top: Path, item: str, names: list[str],
                         seen: list[tuple[str, str]], statuses: list[dict[str, Any]]) -> str | None:
    from forge import prcheck
    from forge.close_remote import write

    failed = [i for i, (name, state) in enumerate(seen)
              if state in (RED, SKIPPED) and any(
                  name == want or name.startswith(want + " (") for want in names)]
    if len(failed) != 1:
        return None
    index = failed[0]
    first_status = len(seen) - len(statuses)
    if index < first_status or seen[index] != ("forge-pr-check", RED):
        return None
    status = statuses[index - first_status]
    run_link = re.search(r"/actions/runs/(\d+)(?:/job/\d+)?(?:\?|$)",
                         str(status.get("target_url", "")))
    if not run_link:
        return None
    run_id = run_link[1]
    workflow = _review_workflow(top, item, run_id)
    event = workflow.get("event")
    path = str(workflow.get("path", "")).partition("@")[0]
    if not ((event == "pull_request_target" and path == prcheck.WORKFLOW_PATH)
            or (event == "workflow_run" and path == prcheck.REVIEW_WORKFLOW_PATH)):
        return None
    if workflow.get("status") != "completed":
        receipt = repo.forge_dir(top) / "reruns" / f"{run_id}-1"
        return run_id if workflow.get("run_attempt") == 2 or receipt.is_file() else None
    if workflow.get("run_attempt") == 1 and workflow.get("conclusion") == "failure":
        def observed():
            try:
                current = _review_workflow(top, item, run_id)
            except repo.Refused:
                return None
            attempt, state = current.get("run_attempt"), current.get("status")
            if type(attempt) is int and state:
                return attempt > 1 or state != "completed"
            return None

        done = write(top, ("run", "rerun", run_id, "--failed"), observed, item,
                     "GitHub's restart of the review job",
                     receipt=repo.forge_dir(top) / "reruns" / f"{run_id}-1")
        if done is None or not done.returncode:
            return run_id
    return None


def _recover(top: Path, item: str, sha: str, names: list[str],
             runs: list[dict[str, Any]], seen: list[tuple[str, str]], *,
             workflow_run: dict[str, Any] | None = None) -> bool:
    # Ungrouped test timeouts keep their manual recovery, before any retry can start.
    _tests_timeout(top, item, sha, names, runs, seen, groups=False)
    recovered = _rerun_cancelled(top, item, sha, seen, runs, names, workflow_run=workflow_run)
    if not recovered:
        _tests_timeout(top, item, sha, names, runs, seen)
    return recovered


def _tests_timeout(top: Path, item: str, sha: str, names: list[str],
                   runs: list[dict[str, Any]], seen: list[tuple[str, str]], *, groups: bool = True) -> None:
    if "tests" not in names:
        return
    candidates = [(index, run) for index, run in enumerate(runs) if run.get("status") == "completed"
                  and run.get("conclusion") in ("timed_out", "cancelled")
                  and (run.get("name") == "tests"
                       or str(run.get("name", "")).startswith("tests (")
                       or groups and re.fullmatch(r"test group \d+ of \d+", str(run.get("name", ""))))]
    if not candidates:
        return
    limit = timeout_limit(top, sha)
    timed_out: dict[int, str] = {}
    for index, run in candidates:
        job = run if run.get("runner_id") or run.get("steps") else _action_job(top, item, run)
        seconds = _job_runtime_seconds(job) if job is not None else None
        if run["conclusion"] == "cancelled":
            if job is None or not cancelled_at_limit(
                    {**run, **job, "status": run["status"], "conclusion": "cancelled"}, limit):
                continue
        minutes = limit if limit is not None else round(seconds / 60) if seconds is not None else None
        timed_out[index] = f" after {minutes} minutes" if minutes is not None else ""
    if not timed_out:
        return
    ignored = set(timed_out)
    suites = {runs[index].get("check_suite", {}).get("id") for index in timed_out
              if re.fullmatch(r"test group \d+ of \d+", str(runs[index].get("name", "")))}
    if suites:
        # The generated tests aggregate fails when a group times out.
        ignored.update(index for index, run in enumerate(runs)
                       if run.get("name") == "tests" and run.get("conclusion") == "failure"
                       and run.get("check_suite", {}).get("id") in suites)
    # _seen lists check runs first, then commit statuses. Keep every independent
    # failure, including one from another workflow with the same check name.
    _pending(item, names, [entry for index, entry in enumerate(seen) if index not in ignored])
    repo.refuse(REFUSALS["timeout"], duration=next(iter(timed_out.values())), item=item)


def _rerun_cancelled(top: Path, item: str, sha: str, seen: list[tuple[str, str]],
                     runs: list[dict[str, Any]], names: list[str], *,
                     workflow_run: dict[str, Any] | None = None) -> bool:
    """Retry cancellations twice and test-only failures once, sharing run_attempt.
    A newer run of the same workflow and event takes precedence."""
    cancelled = [index for index, run in enumerate(runs)
                 if run.get("status") == "completed" and run.get("conclusion") == "cancelled"]
    groups = [index for index, run in enumerate(runs)
              if re.fullmatch(r"test group \d+ of \d+", str(run.get("name", "")))]
    failed = [index for index, run in enumerate(runs) if seen[index][1] == RED
              and (index in groups or run.get("name") == "tests")]
    retry_suites = {runs[index].get("check_suite", {}).get("id") for index in cancelled + failed}
    cancelled_suites = {runs[index].get("check_suite", {}).get("id") for index in cancelled}
    # A retry's dependent aggregate can show its earlier failure until the workflow ends.
    suites = {runs[index].get("check_suite", {}).get("id") for index in groups} - {None}
    retryable = [index for index in cancelled + failed
                 if runs[index].get("check_suite", {}).get("id") is not None]
    if not retryable:
        return False
    # _pending applies the required-check rule to skipped and neutral checks too.
    _pending(item, names, [entry for index, entry in enumerate(seen) if index not in retryable])
    workflows = ([workflow_run] if workflow_run is not None else
                 _ask(top, item, ".workflow_runs", "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                      "--raw-field", "per_page=100", "--raw-field", f"head_sha={sha}"))
    decided: dict[Any, str | None] = {}
    waiting = ""
    for index in retryable:
        suite = runs[index].get("check_suite", {}).get("id")
        current = next((run for run in workflows if suite is not None and run.get("check_suite_id") == suite), None)
        if current is None or not isinstance(current.get("id"), int):
            continue  # Without its run, nothing can start it again: it stays red.
        if suite not in decided:
            newer = [run for run in workflows if run.get("workflow_id") == current.get("workflow_id")
                     and run.get("event") == current.get("event")
                     and (run.get("run_number") or 0) > (current.get("run_number") or 0)]
            decided[suite] = None
            attempt = current.get("run_attempt") or 1
            if newer:  # The newer run's own checks decide; until they finish, the check is not done.
                decided[suite] = PASS if all(run.get("status") == "completed" for run in newer) else PENDING
            elif current.get("status") != "completed":
                decided[suite] = PENDING  # A rerun is already going; GitHub keeps the run and counts attempts.
            else:
                from forge import land
                run_id = str(current["id"])
                can_retry = ((attempt == 1 and (suite not in suites or suite in retry_suites))
                             or (attempt == 2 and suite in cancelled_suites))
                if can_retry:
                    late = land._restart(top, item, [run_id], attempt, tests_only=workflow_run is not None)
                elif land._interruption(top, run_id, exhausted_attempt=attempt, tests_only=workflow_run is not None):
                    waiting = "fresh GitHub checks for this revision are missing"
                    decided[suite], late = PENDING, "gh"
                else:
                    late = "gh"
                    if suite in suites and suite in retry_suites:
                        _pending(item, [], seen)
                if late and late != "gh":
                    waiting = "GitHub has not started the failed test jobs again"
                    decided[suite] = PENDING
                if not late:
                    if suite not in cancelled_suites:
                        print("Started the failed test jobs again once; waiting for them.", flush=True)
                    else:
                        print(f"Run {current['id']} was cancelled. Started it again; waiting for it.", flush=True)
                    decided[suite] = PENDING
        if decided[suite]:
            seen[index] = (seen[index][0], decided[suite])
    if waiting:
        _pending(item, names, seen)
        evidence_pending(item, waiting)
    return any(decided.values())


def _matches(name: str, names: list[str]) -> list[str]:
    return [want for want in names if name == want or name.startswith(want + " (")]


def _pending(item: str, names: list[str], seen: list[tuple[str, str]]) -> str:
    # A matrix job reports as "tests (ubuntu-latest)", and so on; each counts as its named
    # check, and every one must pass. Checks forge.toml doesn't name go by their own name.
    groups: dict[str, list[str]] = {want: [] for want in names}
    for name, state in seen:
        matches = _matches(name, names)
        if state == SKIPPED:
            state = RED if matches else PASS
        for want in matches or [name]:
            groups.setdefault(want, []).append(state)
    red, missing, pending = [], [], []
    for want, states in groups.items():
        if not states:
            missing.append(want)
        elif RED in states:  # failed, cancelled or timed out (a named one skipped too): red
            red.append(want)
        elif PENDING in states or QUEUED in states:
            pending.append(want)
    if red:
        repo.refuse(REFUSALS["red"], names=", ".join(red), item=item)
    return "; ".join([f"{name} has not reported" for name in missing]
                     + [f"{name} is still {'running' if PENDING in groups[name] else 'queued'}"
                        for name in pending])


def queued_reason(top: Path, sha: str, item: str = "", *, number: int | None = None, branch: str = "") -> str:
    """Doctor recovers queued runs, then diagnoses runner activity after five minutes."""
    now = datetime.fromisoformat(repo.now())
    queued = False
    queued_names = set()
    untimed_suites = set()
    checks = _ask(top, item, ".check_runs",
                  f"repos/{{owner}}/{{repo}}/commits/{sha}/check-runs?per_page=100")
    checks = [check for check in checks if check.get("head_sha", sha) == sha]
    if _cancel_superseded(top, item, checks, number=number, branch=branch):
        return ""
    for check in checks:
        if check.get("status") != "queued" or check.get("head_sha", sha) != sha:
            continue
        try:
            if datetime.fromisoformat(check["started_at"]) <= now - timedelta(minutes=5):
                queued = True
                queued_names.add(check.get("name", ""))
        except (KeyError, ValueError, TypeError):
            if suite := check.get("check_suite", {}).get("id"):
                untimed_suites.add(suite)
    if not queued and not untimed_suites:
        return ""
    since = now - timedelta(days=7)
    cutoff = since.isoformat(timespec="seconds").replace("+00:00", "Z")
    until = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    # Separate query fields avoid cmd.exe interpreting an ampersand in a gh.cmd argument.
    runs = _ask(top, item, ".workflow_runs",
                "repos/{owner}/{repo}/actions/runs", "--method", "GET",
                "--raw-field", "per_page=100", "--raw-field", f"created={cutoff}..{until}",
                paginate=False)
    # Queued checks may have no start time; their linked current workflow attempt has one.
    for run in runs[:100]:
        if run.get("check_suite_id") not in untimed_suites or run.get("status") != "queued":
            continue
        try:
            if since <= datetime.fromisoformat(run["run_started_at"]) <= now - timedelta(minutes=5):
                queued = True
                queued_names.update(check.get("name", "") for check in checks
                                    if check.get("status") == "queued"
                                    and check.get("check_suite", {}).get("id") == run["check_suite_id"])
        except (KeyError, ValueError, TypeError):
            pass
    if not queued:
        return ""
    cfg = repo.config(top)
    runners = {key: cfg[key] for key in ("runner", "test_runner") if cfg.get(key)}
    missing = {}
    started_labels = set()
    # One newest-first page of runs and one page of latest jobs per run bound the lookup.
    for run in runs[:100]:
        if run.get("conclusion") == "success":
            continue
        try:
            if not since <= datetime.fromisoformat(run["created_at"]) <= now:
                continue
        except (KeyError, ValueError, TypeError):
            continue
        jobs = _ask(top, item, ".jobs",
                    f"repos/{{owner}}/{{repo}}/actions/runs/{run['id']}/jobs?per_page=100",
                    paginate=False)
        if run.get("head_sha") == sha:
            # The matrix's result job and a single test job both appear as "tests".
            labels = {label.casefold() for job in jobs if job.get("status") == "queued"
                      and job.get("name") in queued_names for label in job.get("labels") or []}
            missing.update({key: runner for key, runner in runners.items() if runner.casefold() in labels})
        for job in jobs:
            if not job.get("runner_id"):
                continue
            try:
                if datetime.fromisoformat(job["started_at"]) <= now:
                    started_labels.update(label.casefold() for label in job.get("labels") or [])
            except (KeyError, ValueError, TypeError):
                pass
        if all(runner.casefold() in started_labels for runner in runners.values()):
            return ""
    # Keep the ordinary runner diagnosis when the sampled jobs supply no current labels.
    if not missing:
        missing = {"runner": cfg["runner"]}
    missing = {key: runner for key, runner in missing.items() if runner.casefold() not in started_labels}
    if not missing:
        return ""
    settings = ", ".join(f"{key} = {json.dumps(runner)}" for key, runner in sorted(missing.items()))
    return ("Checks have been queued for at least five minutes: likely missing runner; "
            "no matching job started in this repo's sampled non-successful runs from the "
            f"last seven days using {settings} in forge.toml")


def _cancel_superseded(top: Path, item: str, checks: list[dict[str, Any]], *,
                       number: int | None, branch: str, requested: set[int] | None = None) -> bool:
    """Recover only the selected PR's generated forge.yml concurrency groups."""
    suites = {check.get("check_suite", {}).get("id") for check in checks
              if check.get("status") == "queued"} - {None}
    if not suites or not (number or branch):
        return False
    if requested is None:
        requested = set()

    def belongs(run: dict[str, Any]) -> bool:
        # Never borrow identity from a commit-scoped check suite. Empty PR lists
        # are usable only with the selected PR's head branch, not its commit.
        prs = {pr.get("number") for pr in run.get("pull_requests") or []}
        return ((prs == {number} if prs else run.get("head_branch") == branch)
                and str(run.get("path", "")).partition("@")[0] == ".github/workflows/forge.yml")
    try:
        # Read active runs only, including old blockers outside doctor's history window.
        runs = {run["id"]: run for status in ("queued", "pending", "in_progress")
                for run in _ask(top, item, ".workflow_runs", "repos/{owner}/{repo}/actions/runs",
                                "--method", "GET", "--raw-field", "per_page=100",
                                "--raw-field", f"status={status}") if isinstance(run.get("id"), int)}
    except repo.Refused:
        return False  # Recovery is optional when GitHub cannot supply run identities.
    pending: dict[int, int] = {}
    for current in runs.values():
        if (current.get("check_suite_id") not in suites
                or not belongs(current)
                or current.get("status") not in ("queued", "pending")
                or current.get("event") not in ("pull_request", "pull_request_target")
                or not current.get("workflow_id") or not current.get("name") or not current.get("head_branch")
                or not isinstance(current.get("run_number"), int)):
            continue
        same = [run for run in runs.values()
                if belongs(run) and all(run.get(key) == current[key] for key in ("workflow_id", "event", "head_branch"))
                and (run.get("name") or "").casefold() == current["name"].casefold()
                and isinstance(run.get("run_number"), int)]
        if any(run["run_number"] > current["run_number"] for run in same):
            continue  # A stale head must not cancel runs on behalf of a superseded run.
        for run in same:
            if (run["run_number"] >= current["run_number"]
                    or run.get("status") not in ("queued", "pending", "in_progress")
                    or run["id"] in requested):
                continue
            done = repo.run("gh", "run", "cancel", str(run["id"]), cwd=top, timeout=60)
            if done.returncode == 0:
                requested.add(run["id"])
                pending[run["id"]] = current["id"]
            else:
                print(f"Could not cancel older run {run['id']}: {done.stderr.strip() or done.stdout.strip()}.",
                      flush=True)
    if pending:
        time.sleep(2)
    for run_id, current_id in pending.items():
        shown = repo.run("gh", "run", "view", str(run_id), "--json", "status", cwd=top, timeout=60)
        try:
            status = json.loads(shown.stdout).get("status") if shown.returncode == 0 else None
        except (ValueError, AttributeError):
            status = None
        if status in ("queued", "pending", "in_progress"):
            state = "in progress" if status == "in_progress" else "queued"
            print(f"Run {run_id} is still {state} after cancellation. "
                  "If needed, use GitHub's force-cancel endpoint: "
                  f"gh api -X POST repos/{{owner}}/{{repo}}/actions/runs/{run_id}/force-cancel", flush=True)
        elif status == "completed":
            print(f"Cancelled older run {run_id}. Waiting for run {current_id}.", flush=True)
        else:
            print(f"Requested cancellation of older run {run_id}. GitHub did not confirm its status.", flush=True)
    return bool(pending)


def observe(top: Path, item: str, sha: str, names: list[str], runs: list[dict[str, Any]]) -> None:
    """Record fresh GitHub evidence only. A cached reply cannot extend a vanished attempt."""
    at = repo.now()
    finished = repo.command_fact(("completed checks", item, sha), top, set)
    for run in runs:
        name = str(run.get("name"))
        grouped = "tests" in names and (name == "docs-check" or re.fullmatch(r"test group \d+ of \d+", name))
        if not run.get("id") or not (grouped or _matches(name, names)):
            continue
        # GitHub gives each rerun a new check run ID even when it omits run_attempt.
        # GitHub IDs can exceed the time record's limit for numeric counts and durations.
        check_id = str(run["id"])
        attempt = run.get("run_attempt") or run.get("attempt") or check_id
        identity = (check_id, attempt)
        if identity in finished:
            continue
        end = run.get("completed_at") if run.get("status") == "completed" else None
        if end:
            finished.add(identity)
        repo.record_event(top, item, "CI check observation", at=at, commit=sha,
                          check_id=check_id, attempt=attempt, required=True,
                          started_at=run.get("started_at"), completed_at=end)


def _status_runs(top: Path, item: str, sha: str, runs: list[dict[str, Any]],
                 statuses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """GitHub creates a new status ID for the result of a pending status."""
    latest = repo.command_fact(("commit statuses", item, sha), top, dict)
    previous = latest.copy()
    latest.clear()
    for row in statuses:
        if not row.get("id") or row.get("sha", sha) != sha:
            continue
        name = row.get("context")
        key = (name, row.get("target_url"))
        prior = previous.get(key)
        terminal = row.get("state") in ("success", "failure", "error")
        attempt = row.get("run_attempt") or row.get("attempt")
        start = row.get("started_at") or row.get("created_at")
        end = row.get("completed_at") or row.get("updated_at") or row.get("created_at")
        if prior and (prior["source"] == row["id"] or terminal and prior["status"] == "pending"):
            if not attempt or attempt == prior["attempt"]:
                attempt, start = prior["attempt"], prior["started_at"] or start
        elif name == "forge-pr-check" and terminal and start == end and not prior:
            # The generated workflow starts after tests and may post only its result.
            start = max((r["completed_at"] for r in runs if r.get("name") == "tests"
                         and r.get("status") == "completed" and r.get("completed_at")), default=start)
        latest[key] = {"id": f"status:{name}", "source": row["id"], "name": name,
                       "attempt": attempt or str(row["id"]), "started_at": start,
                       "status": "completed" if terminal else "pending", "completed_at": end}
    return list(latest.values())


def _seen(top: Path, item: str, sha: str, names: list[str], *,
          tests_run: dict[str, Any] | None = None, watch: github_watch.Subscription | None = None
          ) -> tuple[list[tuple[str, str]], list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Check outcomes on sha and the fields that show a run starting, ending or being replaced."""
    endpoint = f"repos/{{owner}}/{{repo}}/commits/{sha}"
    if tests_run == {}:
        return [], [], [], []
    def read(field: str, url: str) -> list[dict[str, Any]]:
        return watch.rest(field, url) if watch else _ask(top, item, field, url)

    # Every page: a failed matrix job on page two must still count.
    runs = read(".check_runs", f"{endpoint}/check-runs?per_page=100")
    fresh_runs = not watch or watch.fetched
    runs = [run for run in runs if run.get("head_sha", sha) == sha]
    if tests_run is not None:
        # Other workflows can report identical job names. The aggregate belongs to
        # this suite and its groups come from this attempt, including partial retries.
        suite = tests_run["check_suite_id"]
        runs = [run for run in runs if run.get("name") == "tests"
                and run.get("check_suite", {}).get("id") == suite]
        attempt = tests_run["run_attempt"]
        jobs = read(".jobs",
                    f"repos/{{owner}}/{{repo}}/actions/runs/{tests_run['id']}/attempts/{attempt}/jobs?per_page=100")
        # GitHub can still show the previous aggregate while a rerun starts.
        aggregate = next((job for job in jobs if job.get("name") == "tests"), None)
        if aggregate and aggregate.get("check_run_url"):
            runs = [run for run in runs if run.get("url") == aggregate["check_run_url"]
                    or str(run.get("id")) == aggregate["check_run_url"].rsplit("/", 1)[-1]]
        runs.extend({**job, "check_suite": {"id": suite}} for job in jobs
                    if re.fullmatch(r"test group \d+ of \d+", job.get("name", "")))
        statuses = []
    else:
        if fresh_runs:
            observe(top, item, sha, names, runs)
        statuses = read(".statuses", f"{endpoint}/status?per_page=100")
        status_runs = _status_runs(top, item, sha, runs, statuses)
        if not watch or watch.fetched:
            observe(top, item, sha, names, status_runs)
    if any(not entry.get(field) for entries, field in ((runs, "name"), (statuses, "context"))
           for entry in entries):
        repo.refuse(REFUSALS["not_green"], item=item, reason="GitHub reported no check name")
    snapshot = sorted(json.dumps([entry.get(field) for field in fields])
                      for entries, fields in (
                          (runs, ("id", "name", "status", "conclusion", "started_at", "completed_at")),
                          (statuses, ("id", "context", "state", "created_at")))
                      for entry in entries)
    seen = ([(str(run.get("name")), QUEUED if run.get("status") == "queued"
              else PENDING if run.get("status") != "completed"
              else PASS if run.get("conclusion") == "success"
              else SKIPPED if run.get("conclusion") in ("skipped", "neutral") else RED)
             for run in runs]
            + [(str(status.get("context")), {"success": PASS, "pending": PENDING}.get(
                status.get("state"), RED)) for status in statuses])
    return seen, snapshot, runs, statuses


def _ask(top: Path, item: str, field: str, endpoint: str, *options: str,
         paginate: bool = True) -> list[dict[str, Any]]:
    # --paginate with "<field>[]" prints one JSON object per line across all pages.
    done = repo.run("gh", "api", *(["--paginate"] if paginate else []),
                    "--jq", f"{field}[]", *options, endpoint, cwd=top, timeout=60)
    if done.returncode == github.CONNECTION_FAILED:
        repo.refuse(REFUSALS["connection"], item=item)
    try:
        text = done.stdout.strip()
        found = (json.loads(text) if text.startswith("[")
                 else [json.loads(line) for line in text.splitlines() if line.strip()]
                 ) if done.returncode == 0 else None
    except ValueError:
        found = None
    if not isinstance(found, list) or not all(isinstance(entry, dict) for entry in found):
        said = (done.stderr.strip() or done.stdout.strip() or "no readable answer").splitlines()[-1]
        reason = said if said.startswith("GitHub did not answer.") else f"GitHub did not answer: {said.rstrip('.')}"
        repo.refuse(REFUSALS["not_green"], reason=reason.rstrip("."),
                    item=item)
    return found
