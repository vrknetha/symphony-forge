"""GitHub reads, quota recovery and admission for check waits."""
import json
import math
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from forge.git import transport
from forge.state import locks
from forge.state.settings import REFUSALS

wait_for_reset = False  # Shared command setup enables this only for close, merge and land.
CONNECTION_FAILED = 75  # A retryable connection failed even after the read retries.


def _quota(cwd, fresh=False):
    """One quota lookup per 45 seconds across this repository's worktrees, including failures."""
    cache = transport.forge_dir(cwd) / "github-quota.json"
    with locks._one_at_a_time(cache):
        try:
            saved = json.loads(cache.read_text(encoding="utf-8"))
            # A fresh reading still reuses a lookup that just failed: the endpoint refused us a moment ago.
            if 0 <= time.monotonic() - saved["at"] < 45 and (not fresh or not saved["resources"]):
                return saved["resources"]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        done = transport.run("gh", "api", "rate_limit", cwd=cwd, timeout=60)
        try:
            resources = json.loads(done.stdout)["resources"] if done.returncode == 0 else {}
            if not isinstance(resources, dict):
                resources = {}
        except (ValueError, KeyError, TypeError):
            resources = {}
        temp = cache.with_suffix(".tmp")
        temp.write_text(json.dumps({"at": time.monotonic(), "resources": resources}), encoding="utf-8")
        temp.replace(cache)
        return resources


def _numbers(resources):
    """The quota a wait follows: remaining and limit for REST and GraphQL, with each reset time."""
    parts = []
    for label, name in (("REST", "core"), ("GraphQL", "graphql")):
        try:
            quota = resources[name]
            parts.append(f"{label} {quota['remaining']}/{quota['limit']}, resets "
                         + datetime.fromtimestamp(int(quota["reset"]), timezone.utc).strftime("%H:%M:%S UTC"))
        except (KeyError, TypeError, ValueError):
            parts.append(f"{label} unavailable")
    return "; ".join(parts)


def _wait_until(cwd, ready, say, fresh=False, wake=None, stream=None):
    """Shared quota wait: recheck every 15 seconds (the shared lookup is at most 45 seconds old,
    so the quota is read at least once a minute), print the numbers at least every two minutes.
    `wake` gives the monotonic time the wait ends, so the last sleep does not overshoot it."""
    said_at = None
    while True:
        resources = _quota(cwd, fresh)
        fresh = False
        if ready(resources):
            return
        if said_at is None or time.monotonic() - said_at >= 120:
            print(say(resources), file=stream, flush=True)
            said_at = time.monotonic()
        time.sleep(15 if wake is None else max(0, min(15, wake() - time.monotonic())))


@contextmanager
def check_wait(cwd, slot=None, *, poll, item=""):
    """Keep quota admission separate from a borrowed land place."""
    folder = transport.forge_dir(cwd)
    held = None
    lent = False
    recorded = False
    wait_id = f"{os.getpid()}-{uuid4().hex}"
    state = {}

    def report_pools(queued_pools, running_pools, unknown_queued, *, active=True):
        nonlocal recorded
        changed = _write_ci_pool(folder, wait_id, item, queued_pools, running_pools,
                                 unknown_queued, waiting=active)
        recorded = active
        if changed and slot is not None and getattr(slot, "_pools", False):
            slot("pools")

    def release():
        nonlocal held
        if held is not None:
            locks._unlock(held)
            held.close()
            held = None

    def waiting(value):
        nonlocal lent
        if slot is not None and value != lent:
            if not value:
                release()  # Other land children may hold every land place while waiting for quota.
            lent = value
            slot(value)

    def admit():
        def ready(resources):
            nonlocal held
            limits = []
            for name, per_poll in (("core", 6), ("graphql", 2)):
                # One poll spends about three REST requests (pages and queue recovery) and
                # one GraphQL PR read; the numbers carry a margin of two. FORGE_CHECKS_POLL
                # sets how many polls run each minute.
                try:
                    quota = resources[name]
                    remaining = max(0, int(quota["remaining"]))
                    minutes = max(1, math.ceil((int(quota["reset"]) - time.time()) / 60))
                    # One place stays open while any quota remains. No wait polls faster than
                    # once a second, however FORGE_CHECKS_POLL is set (tests set it to 0.01).
                    limits.append(max(1 if remaining else 0,
                                      int(remaining // (minutes * per_poll * 60 / max(poll, 1)))))
                except (KeyError, TypeError, ValueError):
                    limits.append(1)  # An unavailable quota permits only one wait.
            state["allowed"] = min(limits)
            with locks._one_at_a_time(folder / "github-check-waits"):
                # Renew before each poll. Count every holder, including places
                # above a newly reduced budget, before admitting another wait.
                release()
                paths = sorted(folder.glob("github-check-wait-*.lock"))
                active, free = 0, None
                for path in paths:
                    with path.open("a+b") as candidate:
                        if locks._try_lock(candidate):
                            locks._unlock(candidate)
                            free = path
                        else:
                            active += 1
                state["active"] = active
                if active < state["allowed"]:
                    candidate = (free or folder / f"github-check-wait-{len(paths)}.lock").open("a+b")
                    if locks._try_lock(candidate):
                        held = candidate
                        return True
                    candidate.close()
            return False

        _wait_until(cwd, ready, lambda resources: (
            "Waiting for GitHub API quota before another check wait. " + _numbers(resources)
            + f". Places in use {state['active']}, allowed {state['allowed']}. Checking again each minute."))

    try:
        admit()
        yield admit, waiting, report_pools
    finally:
        if recorded:
            report_pools(set(), set(), False, active=False)
        release()
        waiting(False)


def run(args, execute, cwd):
    if not wait_for_reset or args[1:3] == ("api", "rate_limit"):
        return execute()
    name = "graphql" if args[1:3] == ("api", "graphql") else "core"

    while True:
        done = execute()
        said = done.stderr + done.stdout
        if not done.returncode or not RATE_LIMITED.search(said):
            return done
        failed_at, failed_time = time.monotonic(), time.time()
        due, primary, shown = None, False, False  # `due`: wall-clock time the wait ends

        def ready(resources):
            nonlocal due, primary
            try:
                quota = resources[name]
                remaining, reset = int(quota["remaining"]), int(quota["reset"]) + 3
            except (ValueError, KeyError, TypeError, AttributeError):
                remaining, reset = None, 0  # An unavailable lookup still permits the one-minute retry.
            if due is None:  # The reading taken just after the failure says which limit it was.
                primary = remaining == 0 and reset > failed_time
                due = reset if primary else failed_time + 60
            if remaining is None:  # A failed refresh falls back to the one-minute retry.
                primary, due = False, min(due, failed_time + 60)
            # The wall clock may not move with the monotonic one, so count the wait on the latter.
            return bool(primary and remaining) or time.monotonic() - failed_at >= due - failed_time

        def say(resources):
            nonlocal shown
            if shown:
                return f"Still waiting for GitHub API quota: {_numbers(resources)}. Checking again each minute."
            shown = True
            when = datetime.fromtimestamp(due, timezone.utc).strftime("%H:%M:%S UTC")
            return f"{_numbers(resources)}. GitHub rate limit reached. Wait until {when}, then continue."

        _wait_until(cwd, ready, say, fresh=True, stream=sys.stderr,
                    wake=lambda: failed_at + due - failed_time)


DIAL_FAILURE = re.compile(
    r'\b(?:Get|Post|Patch|Put|Delete) "[^"\r\n]+": (?:proxyconnect tcp: )?dial tcp[46]?:')

RATE_LIMITED = re.compile(
    r"\brate limit\b.*\bexceeded\b|\bexceeded\b.*\brate limit\b|\bHTTP\s+429\b", re.I | re.S)
_HTTP = re.compile(r"^HTTP/\S+ (\d{3})[^\n]*\n", re.M)


def response_parts(text):
    """Separate headers from gh's JSON output. A paginated read can have several header blocks."""
    text = text.replace("\r\n", "\n")
    pages = []
    matches = list(_HTTP.finditer(text))
    for index, page in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        # Keep the status line's newline to also handle a response with no headers.
        lines, _, body = text[page.end() - 1:end].partition("\n\n")
        headers = {name.lower(): value.strip() for line in lines.splitlines()
                   for name, sep, value in [line.partition(":")] if sep}
        pages.append((int(page[1]), headers, body))
    return pages or [(None, {}, text)]


def watched_request(cwd, *args):
    """Leave rate scheduling to the shared reader, which sees the response headers."""
    command = ("gh", *args)
    done = request(command, lambda: transport.run(*command, cwd=cwd, timeout=60))
    pages = response_parts(done.stdout)
    status, headers, _ = pages[-1]
    body = "\n".join(page for _, _, page in pages)
    more = 'rel="next"' in pages[0][1].get("link", "")
    etag = headers.get("etag") if len(pages) == 1 and not more else None
    limited = (status == 429 or status == 403 and (
        "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0")
        or done.returncode and RATE_LIMITED.search(done.stderr + body))
    retry = None
    if limited:
        retry = 0
        after = headers.get("retry-after")
        if after:
            try:
                retry = float(after) if after.isdecimal() else parsedate_to_datetime(after).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                pass
        if headers.get("x-ratelimit-remaining") == "0":
            try:
                retry = max(retry, int(headers["x-ratelimit-reset"]) - time.time() + 3)
            except (KeyError, ValueError):
                pass
        if status is None and not retry:
            # gh pr view cannot print headers. Reuse GitHub's quota lookup for those reads.
            pool = "graphql" if args[:2] == ("api", "graphql") or args[0] == "pr" else "core"
            quota = _quota(cwd, fresh=True).get(pool, {})
            try:
                if int(quota["remaining"]) == 0:
                    retry = max(0, int(quota["reset"]) - time.time() + 3)
            except (KeyError, TypeError, ValueError):
                pass
    return done, status, body, etag, retry, more


def pull_batch(cwd, numbers):
    fields = "number headRefName headRefOid baseRefName mergeable state mergeCommit { oid }"
    pulls = " ".join(f"p{number}: pullRequest(number:{number}) {{ {fields} }}" for number in numbers)
    query = ("query($owner:String!, $name:String!) { repository(owner:$owner, name:$name) { "
             + pulls + " } }")
    return watched_request(cwd, "api", "graphql", "-F", "owner={owner}", "-F", "name={repo}",
                           "-f", "query=" + query, "--include")


def request(args: tuple[str, ...], execute) -> subprocess.CompletedProcess[str]:
    """Retry reads, and writes only when the connection could not be opened."""
    if args[1:3] == ("api", "rate_limit"):
        return execute()  # Cache a failed lookup too; never spend retries on the quota endpoint.
    api = args[1:2] == ("api",)
    read = (args[1:3] in (("pr", "list"), ("pr", "view"), ("pr", "checks"),
                         ("run", "list"), ("run", "view"),
                         ("release", "list"), ("release", "view")))
    if api:
        # gh infers POST from fields; our GraphQL query is a read despite that POST.
        read = (not any(flag in args for flag in ("-f", "-F", "--field", "--raw-field", "--input"))
                or ("graphql" in args and any(re.match(r"query=\s*(?:\{|query\b)", arg)
                                              for arg in args)))
        if "--method" in args or "-X" in args:
            flag = "--method" if "--method" in args else "-X"
            read = args[args.index(flag) + 1].upper() == "GET"
    if not read and not wait_for_reset:
        return execute()
    jq = args[args.index("--jq") + 1] if "--jq" in args else None
    job_log = api and re.fullmatch(r"repos/[^/]+/[^/]+/actions/jobs/\d+/logs", args[-1])
    structured = (api and not job_log) or "--json" in args
    for pause in (1, 2, 4, None):
        done = execute()
        could_not_connect = done.returncode and DIAL_FAILURE.search(done.stderr)
        if not read:
            # An unreadable response could hide a successful write.
            if not could_not_connect or pause is None:
                return done
            time.sleep(pause)
            continue
        said = done.stderr + done.stdout
        pages = response_parts(done.stdout) if "--include" in args else []
        status = pages[-1][0] if pages else None
        if status in (304, 401, 403, 404, 429) or (done.returncode and re.search(
                r"\bHTTP\s+(?:401|403|404|429)\b", said, re.I)):
            return done
        unreadable = False
        if structured and done.returncode == 0:
            text = ("\n".join(body for _, _, body in pages) if pages else done.stdout).strip()
            try:
                if ((jq is None and api and "--paginate" in args and "--slurp" not in args)
                        or (jq is not None and jq.endswith("[]"))):
                    decoder = json.JSONDecoder()
                    while text:
                        _, end = decoder.raw_decode(text)
                        text = text[end:].lstrip()
                elif jq is None:
                    json.loads(text)
                else:
                    unreadable = text.startswith("<")
            except ValueError:
                unreadable = True
        # A subprocess timeout already exhausted the caller's time limit for the read.
        connection_failed = could_not_connect or (done.returncode and any(text in said for text in transport.NETWORK))
        transient = connection_failed or unreadable or (structured and (done.stdout.lstrip().startswith("<")
                                                   or done.stderr.lstrip().startswith("<"))) or (done.returncode and (
            re.search(r"\bHTTP\s+5\d\d\b", said, re.I)
            or re.search(r"\bunexpected EOF\b|\binvalid character\b", said, re.I)
            or "looking for beginning of value" in said
            or "unexpected end of JSON input" in said))
        if not transient:
            return done
        if pause is None:
            return subprocess.CompletedProcess(done.args, CONNECTION_FAILED if connection_failed else 1, "",
                                               REFUSALS["no_github"][0] + "\n")
        time.sleep(pause)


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
    from forge import repo, review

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
            docs_only = review.docs_only(tree, ref)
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
    from forge.process_control import _alive

    if not isinstance(raw, dict):
        return {}
    return {key: entry for key, entry in raw.items()
            if isinstance(entry, dict) and _alive(entry.get("process")) is not False}


def _write_ci_pool(folder: Path, wait_id: str, item: str, queued_pools: set[str],
                   running_pools: set[str], unknown_queued: bool, *, waiting: bool) -> bool:
    from forge.process_control import identity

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
    from forge import repo

    try:
        listed = json.loads(repo.run("gh", "pr", "checks", branch, "--json", "name,bucket,link",
                                     cwd=top).stdout)
    except ValueError:
        return None
    return listed if isinstance(listed, list) else None


def run_attempt(top: Path, run_id: str) -> int | None:
    """The run's latest attempt number, or None when gh can't say."""
    from forge import repo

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
    from forge import repo

    runner, test_runner, _ = configured_ci_pools(repo.config(top))
    return {label for label in (runner, test_runner) if label} | set(state["queued_pools"])


def item_dependencies(top: Path, item: str, state: dict[str, Any]) -> list[str]:
    """Return stacked_on and story After dependencies for an item."""
    from forge import plan_scope, story, task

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
    from forge import board, repo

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
    from forge import repo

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
    from forge import repo, spotted, task

    deps = item_dependencies(top, item, state)
    stacked = state.get("stacked_on")
    for dep in deps:
        if (waiting_trees or dep != stacked) and not task._merged(f"origin/{default}", dep, top):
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
    from forge import repo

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
