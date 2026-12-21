"""CI pool classification, live wait state, and runner/land queue orchestration."""
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from forge.git import transport
from forge.state import locks
from forge.workflows import merge_checks, runner_log as mainred

CI_POOLS_FILE = "ci-pools.json"
_TEST_GROUP = re.compile(r"test group \d+ of \d+")
_RUNNER_CHECKS = frozenset({"docs-check", "tests-passed", "Review pull request", "forge-pr-check"})


def configured_ci_pools(cfg: dict[str, Any]) -> tuple[str, str, dict[str, str]]:
    """Return configured (runner, test_runner, casefolded->display map) from forge.toml."""
    runner = cfg.get("runner") or "ubuntu-24.04"
    test_runner = cfg.get("test_runner") or ""
    known = {runner.casefold(): runner}
    if test_runner:
        known.setdefault(test_runner.casefold(), test_runner)
    return runner, test_runner, known


def classify_ci_pool(name: str, labels: Any, runner: str, test_runner: str, known: dict[str, str]) -> str | None:
    """Attribute a CI check/job to one configured pool via job labels or Forge's generated names."""
    if isinstance(labels, list) and labels:
        matched = list(dict.fromkeys(
            known[label.casefold()] for label in labels
            if isinstance(label, str) and label.casefold() in known))
        return matched[0] if len(matched) == 1 else None
    if name == "tests" or name.startswith("tests (") or _TEST_GROUP.fullmatch(name):
        return test_runner or runner
    if name in _RUNNER_CHECKS:
        return runner
    return None


def target_pools(top: Path, tree: Path | None = None, *, base: str = "") -> set[str]:
    """Return the configured CI pool labels that closing/merging this item will target."""
    from forge.workflows import repo_runtime as repo
    from forge.workflows import proof

    where = tree or top
    cfg = repo.config(where)
    checks_list = cfg.get("checks") or []
    if not checks_list:
        return set()
    runner, test_runner, _ = configured_ci_pools(cfg)
    if not test_runner or test_runner.casefold() == runner.casefold():
        return {runner}
    docs_only = False
    if tree is not None and "tests" in checks_list:
        ref = base or f"origin/{repo.default_branch(where)}"
        try:
            docs_only = proof.docs_only(tree, ref)
        except Exception:
            docs_only = False
    pools: set[str] = set()
    for name in checks_list:
        if name == "tests" or name.startswith("tests (") or _TEST_GROUP.fullmatch(name):
            pools.add(runner if docs_only else test_runner)
        elif name in _RUNNER_CHECKS:
            pools.add(runner)
        else:
            pools.update((runner, test_runner))
    return pools


def ci_pools_path(cwd: Path) -> Path:
    return transport.forge_dir(cwd) / CI_POOLS_FILE


def _live_ci_entries(raw: Any) -> dict[str, dict[str, Any]]:
    from forge.adapters.process_control import _alive

    if not isinstance(raw, dict):
        return {}
    return {key: entry for key, entry in raw.items()
            if isinstance(entry, dict) and _alive(entry.get("process")) is not False}


def _write_ci_pool(folder: Path, wait_id: str, item: str, queued_pools: set[str],
                   running_pools: set[str], unknown_queued: bool, *, waiting: bool) -> bool:
    from forge.adapters.process_control import identity

    path = folder / CI_POOLS_FILE
    with locks._one_at_a_time(folder / "ci-pools"):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        data = _live_ci_entries(saved)
        before = data.get(wait_id)
        if waiting:
            data[wait_id] = {
                "item": item,
                "process": identity(os.getpid()),
                "queued_pools": sorted(queued_pools),
                "running_pools": sorted(running_pools),
                "unknown_queued": bool(unknown_queued),
                "waiting": True,
            }
        else:
            data.pop(wait_id, None)
        if before == data.get(wait_id) and len(data) == (len(saved) if isinstance(saved, dict) else 0):
            return False
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
        return True


def ci_pool_state(cwd: Path) -> dict[str, Any]:
    """Aggregate live per-pool queued/running state and active check-waiting items for this repo."""
    path = ci_pools_path(cwd)
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    entries = list(_live_ci_entries(saved).values())
    queued_pools: set[str] = set()
    running_pools: set[str] = set()
    unknown_queued = False
    waiting_items: set[str] = set()
    item_queued_pools: dict[str, set[str]] = {}
    item_unknown_queued: set[str] = set()
    for entry in entries:
        item = str(entry.get("item") or "")
        q = {p for p in entry.get("queued_pools") or [] if isinstance(p, str) and p}
        r = {p for p in entry.get("running_pools") or [] if isinstance(p, str) and p}
        unk = bool(entry.get("unknown_queued"))
        queued_pools.update(q)
        running_pools.update(r)
        if unk:
            unknown_queued = True
        if item:
            if entry.get("waiting"):
                waiting_items.add(item)
            if q:
                item_queued_pools.setdefault(item, set()).update(q)
            if unk:
                item_unknown_queued.add(item)
    return {
        "queued_pools": queued_pools,
        "running_pools": running_pools,
        "unknown_queued": unknown_queued,
        "waiting_items": waiting_items,
        "item_queued_pools": item_queued_pools,
        "item_unknown_queued": item_unknown_queued,
        "entries": entries,
    }


def pr_checks_listed(top: Path, branch: str) -> list[dict[str, Any]] | None:
    """The pull request's checks. gh exits non-zero when a check fails, so read what it printed either way."""
    from forge.workflows import repo_runtime as repo

    try:
        listed = json.loads(repo.run("gh", "pr", "checks", branch, "--json", "name,bucket,link",
                                     cwd=top).stdout)
    except ValueError:
        return None
    return listed if isinstance(listed, list) else None


def run_attempt(top: Path, run_id: str) -> int | None:
    """The run's latest attempt number, or None when gh can't say."""
    from forge.workflows import repo_runtime as repo

    done = repo.run("gh", "run", "view", run_id, "--json", "attempt", cwd=top)
    try:
        attempt = json.loads(done.stdout).get("attempt") if not done.returncode else None
    except (ValueError, AttributeError):
        return None
    return attempt if isinstance(attempt, int) else None


def busy_ci_pools(top: Path, state: dict[str, Any] | None = None) -> set[str]:
    """Pools at capacity; fail closed across all configured CI pools on unattributed queued checks."""
    state = ci_pool_state(top) if state is None else state
    if not state["unknown_queued"]:
        return set(state["queued_pools"])
    from forge.workflows import repo_runtime as repo

    runner, test_runner, _ = configured_ci_pools(repo.config(top))
    return {label for label in (runner, test_runner) if label} | set(state["queued_pools"])


def item_dependencies(top: Path, item: str, state: dict[str, Any]) -> list[str]:
    """Return stacked_on and story After dependencies for an item."""
    from forge import plan_scope
    from forge.state import item_records as task
    from forge.workflows import plan_records as story

    deps: list[str] = []
    if stacked := state.get("stacked_on"):
        deps.append(stacked)
    if "/" in item:
        key, part = item.split("/", 1)
        try:
            plan = story._plan(top, key)
            parts = task.rows(task.sections(plan))
        except Exception:
            parts = {}
        if part in parts:
            for dep in plan_scope.after_parts(top, key, parts[part], parts):
                if dep not in deps:
                    deps.append(dep)
    return deps


def needs_ci_submission(top: Path, item: str, tree: Path | None, state: dict[str, Any], *,
                        base: str, is_ready: bool, pr: dict[str, Any] | None = None,
                        merged: bool = False) -> bool:
    """Whether landing/merging this item will submit new CI work instead of using existing green checks."""
    from forge.workflows import repo_runtime as repo
    from forge.workflows import board_reads as board

    if merged:
        return False
    if not is_ready or tree is None:
        return True
    branch = state.get("branch") or ""
    default = repo.default_branch(top)
    if pr is not None:
        if pr.get("baseRefName") and pr.get("baseRefName") != default:
            return True
        if pr.get("mergeStateStatus") == "BEHIND":
            return True
        if board._checks(pr, repo.config(tree)["checks"])[0] != "pass":
            return True
    elif state.get("stacked_on"):
        return True
    head = repo.run("git", "rev-parse", "HEAD", cwd=tree).stdout.strip()
    if not head:
        return True
    if pr is not None and pr.get("headRefOid") and pr.get("headRefOid") != head:
        return True
    if branch:
        remote = repo.run("git", "rev-parse", f"origin/{branch}", cwd=tree)
        if remote.returncode != 0 or remote.stdout.strip() != head:
            return True
    default_tip = repo.run("git", "rev-parse", base, cwd=top).stdout.strip()
    if not default_tip:
        return True
    return repo.run("git", "merge-base", "--is-ancestor", default_tip, head, cwd=tree).returncode != 0


def land_pool_entry(top: Path, item: str, tree: Path | None, state: dict[str, Any], *,
                    base: str, is_ready: bool, pr: dict[str, Any] | None = None,
                    merged: bool = False) -> tuple[tuple[Any, ...], set[str]]:
    """Return (metadata, active CI pools) for a land-queue item."""
    raw = target_pools(top, tree, base=base)
    active = raw if needs_ci_submission(top, item, tree, state, base=base, is_ready=is_ready, pr=pr, merged=merged) else set()
    return (tree, state, is_ready, pr, merged, raw), active


def refresh_land_pools(top: Path, default: str, item_pools: dict[str, set[str]],
                       item_meta: dict[str, tuple[Any, ...]], finished: set[str]) -> None:
    """Re-evaluate ready-PR CI pool exemptions after another merge advances the default branch."""
    from forge.workflows import repo_runtime as repo

    repo.run("git", "fetch", "-q", "origin", default, cwd=top)
    base = f"origin/{default}"
    for other, (tree, state, is_ready, active_pr, was_merged, raw) in item_meta.items():
        if other not in finished and not item_pools.get(other):
            if needs_ci_submission(top, other, tree, state, base=base, is_ready=is_ready, pr=active_pr, merged=was_merged):
                item_pools[other] = raw


def land_pool_blocked(item: str, item_pools: dict[str, set[str]], item_meta: dict[str, tuple[Any, ...]],
                      busy_pools: set[str], ready_to_merge: set[str], running: dict[str, Any],
                      slots: dict[str, str], slot_wait: str) -> bool:
    """Block CI admissions targeting busy pools, and serialize exempted ready merges while a pool is busy."""
    if item_pools[item] & busy_pools:
        return True
    if busy_pools and not item_pools[item] and (item_meta[item][5] & busy_pools):
        return any(other != item and other in running and slots.get(other) != slot_wait and not item_pools[other]
                   for other in ready_to_merge)
    return False


def ci_wait_detail(pools: list[str] | set[str], *, unknown: bool = False) -> tuple[str, str]:
    names = sorted(pools)
    destination = f"CI pool {names[0]}" if len(names) == 1 else f"CI pools {', '.join(names)}"
    reason = "queued checks cannot be matched to one pool" if unknown else "checks are queued"
    return destination, reason


def ci_queue_wait(top: Path, item: str, status: str, action: str, tree: Path | None, base: str,
                  ci_state: dict[str, Any], busy_pools: set[str] | None = None, *,
                  state: dict[str, Any] | None = None, pr: dict[str, Any] | None = None
                  ) -> tuple[str, str, tuple[str, str] | None]:
    """Apply active per-pool CI wait destination and reason to a work queue item."""
    busy = busy_ci_pools(top, ci_state) if busy_pools is None else busy_pools
    if status == "Waiting" and action == "Wait for the checks to finish.":
        if item in ci_state["item_unknown_queued"]:
            wait = ci_wait_detail(busy, unknown=True)
            return "Waiting", f"Wait for {wait[0]} ({wait[1]}).", wait
        if queued := ci_state["item_queued_pools"].get(item):
            wait = ci_wait_detail(queued)
            return "Waiting", f"Wait for {wait[0]} ({wait[1]}).", wait
    if (status in ("Can start now", "In review") and item not in ci_state["waiting_items"]
            and action in ("Check the changes.", "Merge the changes.", "Check the story outcome.",
                           "Act on the review when it finishes.") and busy):
        if action == "Merge the changes." and not needs_ci_submission(
                top, item, tree, state or {}, base=base, is_ready=True, pr=pr):
            return status, action, None
        needed = target_pools(top, tree, base=base)
        if blocked := needed & busy:
            unknown = ci_state["unknown_queued"] and not (needed & ci_state["queued_pools"])
            wait = ci_wait_detail(blocked, unknown=unknown)
            return "Waiting", f"Wait for {wait[0]} ({wait[1]}).", wait
    return status, action, None


def apply_queue_waits(top: Path, item: str, status: str, action: str, tree: Path | None, base: str,
                      repo_disk_wait: tuple[str, str] | None, slot_waits: dict[str, tuple[str, str]],
                      ci_state: dict[str, Any], format_wait, *, state: dict[str, Any] | None = None,
                      pr: dict[str, Any] | None = None) -> tuple[str, str, tuple[str, str] | None]:
    """Apply repo disk, local/SSH slot, or CI pool waits to a work queue row."""
    if status == "Can start now" and repo_disk_wait is not None:
        return "Waiting", format_wait(*repo_disk_wait), repo_disk_wait
    if status == "Waiting" and (slot := slot_waits.get(item)) and action == format_wait(*slot):
        return status, action, slot
    return ci_queue_wait(top, item, status, action, tree, base, ci_state, state=state, pr=pr)


class RunnerCI:
    """Per-pass CI pool state for runner.py: yields merge priority and enforces pool/conflict blocks."""

    def __init__(self, top: Path, default: str, local: dict[str, Any], running: dict[Any, Any],
                 merge_ready: set[str], *, events=None, forge_dir: Path | None = None) -> None:
        self.top, self.default = top, default
        if events is not None and forge_dir is not None:
            events._ensure_watch(("ci_pools", top), forge_dir / CI_POOLS_FILE, tag=("repo", top))
        state = ci_pool_state(top)
        self.busy_pools = busy_ci_pools(top, state)
        ci_waiting = state["waiting_items"]
        merge_ready.difference_update(ci_waiting)
        if self.busy_pools:
            blocked = {item for item in merge_ready if (top, item) not in running
                       and needs_ci_submission(top, item, local[item][1], local[item][2],
                                               base=f"origin/{default}", is_ready=True)
                       and bool(target_pools(top, local[item][1], base=f"origin/{default}") & self.busy_pools)}
            merge_ready.difference_update(blocked)
        self.waiting_trees = {name: local[name][1] for name in ci_waiting
                              if name in local and local[name][1] is not None}
        self.files_cache: dict[str, set[str]] = {}

    def gate(self, item: str, tree: Path | None, state: dict[str, Any], *,
             in_local: bool, was_merged: bool, merge_ready: set[str], needs_build) -> tuple[bool, bool]:
        """Return (skip, build_only) for a runner candidate."""
        if in_local and runner_conflicts_with_waiting(
                self.top, self.default, item, tree, state, self.waiting_trees, self.files_cache):
            return True, False
        base = f"origin/{self.default}"
        pool_busy = (not was_merged and bool(self.busy_pools)
                     and needs_ci_submission(self.top, item, tree, state, base=base, is_ready=item in merge_ready)
                     and bool(target_pools(self.top, tree, base=base) & self.busy_pools))
        build_only = (bool(merge_ready) and item not in merge_ready) or pool_busy
        needs_local_build = (needs_build(tree, item, state) if tree is not None
                             else state.get("status") not in ("reviewing", "fixing", "waiting for checks", "ready"))
        if build_only and (was_merged or not needs_local_build):
            return True, True
        return False, build_only


def runner_conflicts_with_waiting(top: Path, default: str, item: str, tree: Path | None,
                                  state: dict[str, Any], waiting_trees: dict[str, Path],
                                  files_cache: dict[str, set[str]]) -> bool:
    """Keep dependency, stacking and overlapping-file conflicts blocked while a ready PR yields merge priority."""
    from forge import spotted
    from forge.workflows import repo_runtime as repo
    from forge.git.item_records import merged as _merged

    deps = item_dependencies(top, item, state)
    stacked = state.get("stacked_on")
    for dep in deps:
        if (waiting_trees or dep != stacked) and not _merged(f"origin/{default}", dep, top):
            return True
    if not waiting_trees or tree is None:
        return False

    def changed_files(name: str, where: Path) -> set[str] | None:
        if name not in files_cache:
            try:
                files_cache[name] = {
                    path for path in repo.git("diff", "--name-only", "-z", "--no-renames",
                                              f"origin/{default}...HEAD", cwd=where).split("\0")
                    if path and path != spotted.PATH and not path.startswith(".factory/")
                }
            except (FileNotFoundError, NotADirectoryError):
                return None
            except subprocess.CalledProcessError:
                if (where / ".git").exists():
                    raise
                return None
        return files_cache[name]

    mine = changed_files(item, tree)
    if mine is None:
        return True
    if not mine:
        return False
    for other, other_tree in waiting_trees.items():
        if other == item:
            continue
        theirs = changed_files(other, other_tree)
        if theirs is not None and (mine & theirs):
            return True
    return False


def pool_states(top: Path, runs: list[dict[str, Any]], statuses: list[dict[str, Any]],
                fetch, *, review_state: str | None = None,
                workflows: list[dict[str, Any]] = ()) -> tuple[set[str], set[str], bool]:
    """Track queued and running CI state per configured pool, failing closed on unattributed queued work."""
    from forge.workflows import repo_runtime as repo

    runner, test_runner, known = configured_ci_pools(repo.config(top))
    queued_pools: set[str] = set()
    running_pools: set[str] = set()
    unknown_queued = False
    run_jobs: dict[str, list[dict[str, Any]] | None] = {}

    def jobs_for_run(run_id: str) -> list[dict[str, Any]] | None:
        if run_id not in run_jobs:
            run_jobs[run_id] = fetch(".jobs", f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/jobs?per_page=100")
        return run_jobs[run_id]

    def job_labels(entry: dict[str, Any]) -> Any:
        if isinstance(entry.get("labels"), list) and entry["labels"]:
            return entry["labels"]
        url = str(entry.get("details_url", entry.get("detailsUrl", "")))
        match = re.search(r"/actions/runs/(\d+)/job/(\d+)(?:\?|$)", url)
        if not match:
            return None
        run_id, job_id = match[1], match[2]
        if listed := jobs_for_run(run_id):
            for job in listed:
                if str(job.get("id")) == job_id or (job.get("id") is None and job.get("name") == entry.get("name")):
                    if isinstance(job.get("labels"), list) and job["labels"]:
                        return job["labels"]
        direct = fetch("[.]", f"repos/{{owner}}/{{repo}}/actions/jobs/{job_id}")
        return direct[0].get("labels") if direct else None

    def record(name: str, is_queued: bool, labels: Any) -> None:
        nonlocal unknown_queued
        pool = classify_ci_pool(name, labels, runner, test_runner, known)
        if is_queued:
            if pool:
                queued_pools.add(pool)
            else:
                unknown_queued = True
        elif pool:
            running_pools.add(pool)

    for entry in runs:
        name = str(entry.get("name") or "")
        if entry.get("status") == "completed":
            continue
        record(name, entry.get("status") == "queued", job_labels(entry))
    for status in statuses:
        if status.get("state") == "pending":
            record(str(status.get("context") or ""), False, None)
    if review_state == "queued":
        queued_pools.add(runner)
    elif review_state == "pending":
        running_pools.add(runner)
    for workflow in workflows:
        if workflow.get("status") == "completed":
            continue
        is_queued = workflow.get("status") == "queued"
        listed = jobs_for_run(str(workflow["id"])) if isinstance(workflow.get("id"), int) else None
        active = [job for job in (listed or []) if job.get("status") != "completed"]
        if active:
            for job in active:
                record(str(job.get("name") or ""), job.get("status") == "queued", job.get("labels"))
        elif is_queued:
            unknown_queued = True
    return queued_pools, running_pools, unknown_queued


PYTEST_TIMEOUT = r"Failed: Timeout (?:>[^\s]+s|\(>[^\s]+s\) from pytest-timeout\.)"


def _product_failure(text: str) -> bool:
    text = mainred.clean_log(text)
    progress = "".join(re.findall(
        r"(?m)^[ \t]*(?:[^\n]*\.py[ \t]+)?([.FEsxXR]+)(?:[ \t]+\[[ \t]*\d+%\])?[ \t]*$", text))
    reports = re.findall(r"\b(?:FAILED|ERROR)\b[^\n]*", text)
    timeouts = sum(bool(re.fullmatch(r"FAILED [^\n]+ - " + PYTEST_TIMEOUT, report.strip()))
                   for report in reports)
    # A completed test-body timeout accounts for its own F. Any other progress
    # failure still blocks when a later hang prevents pytest's final traceback.
    # Inspect failure reports, not rendered source such as threading.py's RuntimeError.
    return ("E" in progress or progress.count("F") > timeouts or len(reports) > timeouts
            or bool(re.search(r"AssertionError|Error: expect|"
                              r"\bE\s+(?:\w*(?:Error|Exception):|assert\b|Failed: (?!Timeout (?:>|\(>)))", text)))


def _infrastructure(text: str) -> bool:
    return not _product_failure(text) and (_workerd(text) or bool(re.search(
        r"The (?:self-hosted |hosted )?runner[^\n]*lost communication|"
        r"the runner lost its network|The job(?: running on runner [^\n]*)? (?:has )?exceeded the maximum execution time|"
        r"The runner[^\n]*(?:shutdown|shut down)|" + PYTEST_TIMEOUT, text, re.I)))


def _workerd(text: str) -> bool:
    return bool(re.search(
        r"\b(?:workerd|workers pool|workers runtime)\b.{0,800}"
        r"(?:\b(?:crash(?:ed)?|startup failed|failed to start)\b|WebSocket.{0,100}\b1009\b)",
        mainred.clean_log(text), re.I | re.S))


def _job_log(top: Path, job: str, run: str = "", conclusion: str = "") -> str | None:
    """Read test output, or GitHub's runner-loss annotation when no log survived."""
    from forge.workflows import repo_runtime as repo

    # gh's failed-step filter omits cancelled jobs and cancelled steps of a timed-out job.
    option = "--log" if conclusion in ("cancelled", "timed_out") else "--log-failed"
    log = repo.run("gh", "run", "view", *([run] if run else []), "--job", job, option, cwd=top)
    text = log.stdout
    if _product_failure(text):
        return text
    if not log.returncode and (conclusion in ("cancelled", "timed_out") or _infrastructure(text)):
        return text
    if log.returncode and "log not found" not in (log.stderr + log.stdout).lower():
        return None
    try:
        jobs = merge_checks._ask(top, "", "[.]", f"repos/{{owner}}/{{repo}}/actions/jobs/{job}")
        url = jobs[0].get("check_run_url") if jobs else None
        annotations = merge_checks._ask(top, "", ".", f"{url}/annotations") if url else []
    except repo.Refused:
        annotations = []
    evidence = "\n".join(str(entry.get("message", "")) for entry in annotations)
    if _infrastructure(evidence):
        return text + "\n" + evidence
    return text if not log.returncode or conclusion == "cancelled" else None


def _interruption(top: Path, run: str, *, exhausted_attempt: int | None = None,
                  tests_only: bool = False) -> bool:
    from forge.workflows import repo_runtime as repo

    attempt = ("--attempt", str(exhausted_attempt)) if exhausted_attempt is not None else ()
    shown = repo.run("gh", "run", "view", run, "--json", "jobs", *attempt, cwd=top)
    try:
        jobs = json.loads(shown.stdout)["jobs"] if not shown.returncode else []
    except (ValueError, KeyError, TypeError):
        jobs = []
    if tests_only:
        jobs = [job for job in jobs if job.get("name") == "tests"
                or re.fullmatch(r"test group \d+ of \d+", job.get("name", ""))]
    failed = [job for job in jobs if job.get("conclusion") in
              ("failure", "cancelled", "timed_out", "startup_failure")]
    if not failed:
        return False
    groups = any(re.fullmatch(r"test group \d+ of \d+", job.get("name", "")) for job in failed)
    for job in failed:
        if groups and job.get("name") == "tests":
            continue  # The generated aggregate can fail its shell check after a failed group.
        conclusion = job.get("conclusion", "")
        text = _job_log(top, str(job.get("databaseId", "")), run, conclusion)
        interrupted = conclusion == "cancelled" or (conclusion == "timed_out" and exhausted_attempt is None)
        if text is None or _product_failure(text) or not (interrupted or _infrastructure(text)):
            return False
    return True


def _restart(top: Path, item: str, runs: list[str], attempt: int, *, confirmed: bool = False,
             tests_only: bool = False) -> str:
    """Return the run that is still waiting, or gh for a refusal."""
    from forge.workflows import repo_runtime as repo

    folder = repo.forge_dir(top) / "reruns"
    receipts = {run: folder / f"{run}-{attempt}" for run in runs}
    if not confirmed and not all(receipts[run].is_file() or _interruption(top, run, tests_only=tests_only)
                                 for run in runs):
        return "gh"
    for run in runs:
        def observed():
            shown = repo.run("gh", "run", "view", run, "--json", "attempt,status", cwd=top)
            state = json.loads(shown.stdout) if not shown.returncode else {}
            if type(state.get("attempt")) is not int or not state.get("status"):
                return None
            return state["attempt"] > attempt or state["status"] != "completed"

        done = merge_checks.write(top, ("run", "rerun", run, "--failed"), observed, item,
                                  "GitHub's restart of the failed jobs", receipt=receipts[run])
        if done is not None and done.returncode:
            problem = (done.stderr or done.stdout).strip()
            if re.search(r"HTTP\s+(401|403)|permission|not accessible by integration",
                         problem, re.I):
                raise repo.Refused("GitHub refused permission to restart the failed jobs.",
                                   f"sign in with a GitHub account that can restart workflow runs, then forge close {item}")
            raise repo.Refused(f"GitHub refused to restart the failed jobs. {problem}",
                               f"forge close {item}")
    # ponytail: FORGE_CHECKS_WAIT is the wait seam, as in checks.wait (tests set 0 to look once).
    poll = float(os.environ.get("FORGE_CHECKS_POLL", "60"))
    deadline = time.monotonic() + float(os.environ.get("FORGE_CHECKS_WAIT", "600"))
    for run in runs:
        while (run_attempt(top, run) or 0) <= attempt:
            left = deadline - time.monotonic()
            if left <= 0:
                return run
            time.sleep(min(poll, left))
    return ""
