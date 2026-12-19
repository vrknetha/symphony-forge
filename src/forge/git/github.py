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
def check_wait(cwd, slot=None, *, poll, item="", write_ci_pool=None):
    """Keep quota admission separate from a borrowed land place."""
    folder = transport.forge_dir(cwd)
    held = None
    lent = False
    recorded = False
    wait_id = f"{os.getpid()}-{uuid4().hex}"
    state = {}

    def report_pools(queued_pools, running_pools, unknown_queued, *, active=True):
        nonlocal recorded
        if write_ci_pool is None:
            raise ValueError("Pass write_ci_pool to report CI pools.")
        changed = write_ci_pool(folder, wait_id, item, queued_pools, running_pools,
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
