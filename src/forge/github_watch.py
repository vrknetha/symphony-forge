"""Active GitHub waits share one reader in the repository's common Git directory."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from forge.git import github, transport
from forge.runner_events import EventWaiter
from forge.state import locks, run_files

_KEEP = 1800
_FIELDS = "mergeable,headRefOid,number,headRefName"


class ReadError(Exception):
    def __init__(self, message: str, *, connection: bool = False, retry_at: float = 0):
        super().__init__(message)
        self.connection = connection
        self.retry_at = retry_at


def _limit_due(limit, now):
    # The wall deadline survives a reboot. Within one clock epoch, either clock
    # can expire the delay, including after a suspend or a wall-clock adjustment.
    until = limit.get("until")
    if until is None:
        return 0
    due = now + (until - time.time())
    if limit.get("at", float("inf")) <= now:
        due = min(due, limit["due"])
    return due


@contextmanager
def subscribe(top: Path, branch: str, head: str, poll: float, *, number: int | None = None,
              pull: bool = True):
    """Register until the caller leaves its wait, including on refusal or Ctrl-C."""
    watch = Subscription(top, branch, head, poll, number)
    if not pull:
        yield watch
        return
    folder = watch.path.parent
    ticket = folder / f"github-watch-{uuid4().hex}.sub"
    with locks._one_at_a_time(folder / "github-watch-subscribers"):
        handle = ticket.open("w+b")
        try:
            if not locks._try_lock(handle):
                raise ReadError("Could not register for shared GitHub status")
            handle.write(b" " + json.dumps([watch.key, branch, number]).encode())
            handle.flush()
        except BaseException:
            handle.close()
            ticket.unlink(missing_ok=True)
            raise
    try:
        yield watch
    finally:
        with locks._one_at_a_time(folder / "github-watch-subscribers"):
            locks._unlock(handle)
            handle.close()
            ticket.unlink(missing_ok=True)


class Subscription:
    def __init__(self, top, branch, head, poll, number):
        self.top, self.branch, self.number = top, branch, number
        self.path = transport.forge_dir(top) / "github-watch.json"
        self.key = json.dumps([branch, head])
        self.commit_key = json.dumps([head])
        self.poll = max(0.01, poll)
        self.started = time.monotonic()
        self.fresh_since = None
        self.keep_errors = False
        self.readings = {}
        self.fetched_keys = set()
        self.fetched = False

    def begin_pass(self, *, fresh_since=None, keep_errors=False):
        """Use only the answers read in this pass to schedule the next wake."""
        self.fresh_since = fresh_since
        self.keep_errors = keep_errors
        self.readings.clear()
        self.fetched_keys.clear()

    def used_answers_before(self, since):
        return any(row["at"] < since for row in self.readings.values())

    @contextmanager
    def _reader(self):
        guard_path = self.path.with_suffix(".guard")
        with guard_path.open("a+b") as guard:
            if not locks._try_lock(guard):
                with EventWaiter(watch_files=False) as events:
                    deadline = time.monotonic() + 10
                    while not locks._try_lock(guard):
                        if time.monotonic() >= deadline:
                            raise ReadError("Could not get access to the shared check status within 10 seconds")
                        events.begin_pass()
                        events.watch_lock(guard_path)
                        events.wait(min(deadline, time.monotonic() + 0.5))
            try:
                yield run_files.read_record(self.path)
            finally:
                locks._unlock(guard)

    @contextmanager
    def _fetch_lock(self, lock_name):
        with locks._one_at_a_time(self.path.with_name(f"github-watch-{lock_name}.lock")):
            yield

    def _save(self, state):
        now = time.monotonic()
        state["targets"] = {key: entries for key, entries in state["targets"].items()
                            if any(0 <= now - row["at"] < _KEEP or row["due"] > now
                                   for row in entries.values())}
        run_files.write_record(self.path, **state)

    def _current(self, row, now):
        return (row and row["at"] <= now < row["due"]
                and row.get("revalidate", float("inf")) > self.started)

    def _limit(self, state, retry):
        now = time.monotonic()
        old = state.get("limit", {})
        if retry is not None:
            delay = min(300, max(60, old.get("delay", 30) * 2))
            duration = retry if retry > 0 else delay
            due = now + duration
            state["limit"] = {"at": now, "due": due, "until": time.time() + duration, "delay": delay}
            self._save(state)
        else:
            due = _limit_due(old, now)
        if due > now:
            raise ReadError("GitHub has limited requests. Forge will try again.", retry_at=due)

    def _record(self, entries, name, previous, body, etag, error="", *, connection=False):
        steady = not error and not previous.get("error") and body == previous.get("body")
        delay = min(self.poll * 4, previous["delay"] * 2) if steady else 1 if connection else self.poll
        now = time.monotonic()
        row = entries[name] = {"at": now, "due": now + delay, "delay": delay,
                               "body": body, "etag": etag, "error": error, "connection": connection}
        return row

    def _is_fresh(self, row):
        if not self._current(row, time.monotonic()):
            return False
        if self.fresh_since is not None and row["at"] < self.fresh_since:
            return bool(self.keep_errors and row.get("error"))
        return True

    def _read(self, key, name, fetch, lock_name):
        with self._reader() as state:
            row = state.get("targets", {}).get(key, {}).get(name, {})
            if self._is_fresh(row):
                self.fetched = False
                self.readings[key, name] = row
                if row["error"]:
                    raise ReadError(row["error"], connection=row["connection"])
                return row["body"]
        with self._fetch_lock(lock_name):
            with self._reader() as state:
                targets = state.setdefault("targets", {})
                entries = targets.setdefault(key, {})
                row = entries.get(name, {})
                if self._is_fresh(row):
                    self.fetched = False
                    self.readings[key, name] = row
                    if row["error"]:
                        raise ReadError(row["error"], connection=row["connection"])
                    return row["body"]
                self._limit(state, None)
                run_remote = fetch(state, row)
            apply_result = run_remote()
            with self._reader() as state:
                targets = state.setdefault("targets", {})
                entries = targets.setdefault(key, {})
                previous = entries.get(name, {})
                apply_result(state)
                row = entries[name]
                if row["body"] != previous.get("body") and not row["error"]:
                    state["limit"] = {}
                self._save(state)
            self.fetched = True
            self.fetched_keys.add((key, name))
            self.readings[key, name] = row
        if row["error"]:
            raise ReadError(row["error"], connection=row["connection"])
        return row["body"]

    def rest(self, field, endpoint, *options, paginate=True):
        """Return all pages of one list, using a validator only for single-page answers."""
        name = json.dumps([field, endpoint, options, paginate])
        lock_name = "rest-" + hashlib.sha256(f"{self.commit_key}:{name}".encode()).hexdigest()[:16]

        def request(*headers, pages):
            return github.watched_request(
                self.top, "api", *(["--paginate"] if pages else []),
                "--jq", f"{field}[]", *options, "--include", *headers, endpoint)

        def fetch(state, old):
            headers = ["-H", "If-None-Match: " + old["etag"]] if old.get("etag") else []

            def run_remote():
                done, status, text, etag, retry, more = request(*headers, pages=paginate and not headers)
                if retry is None and headers and paginate and more and status == 200:
                    # A formerly single-page result grew. Fetch the whole list without the old tag.
                    done, status, text, etag, retry, _ = request(pages=True)

                def apply_result(latest_state):
                    self._limit(latest_state, retry)
                    entries = latest_state["targets"].setdefault(self.commit_key, {})
                    current_old = entries.get(name, old)
                    body = None
                    final_etag = etag
                    if status == 304 and headers:
                        body, final_etag = current_old["body"], current_old["etag"]
                    elif done.returncode == 0 and status in (None, 200):
                        try:
                            # gh emits a JSON object per line, including across page boundaries.
                            stripped = text.strip()
                            body = json.loads(stripped) if stripped.startswith("[") else [
                                json.loads(line) for line in stripped.splitlines() if line.strip()]
                        except ValueError:
                            pass
                    good = isinstance(body, list) and all(isinstance(value, dict) for value in body)
                    self._record(entries, name, current_old, body if good else current_old.get("body"),
                                 final_etag if good else current_old.get("etag"),
                                 "" if good else _problem(done),
                                 connection=done.returncode == github.CONNECTION_FAILED)

                return apply_result

            return run_remote

        return self._read(self.commit_key, name, fetch, lock_name)

    def _active_pulls(self, targets):
        folder = self.path.parent
        with locks._one_at_a_time(folder / "github-watch-subscribers"):
            for ticket in folder.glob("github-watch-*.sub"):
                with ticket.open("r+b") as handle:
                    dead = locks._try_lock(handle)
                    if dead:
                        locks._unlock(handle)
                    else:
                        handle.seek(1)  # Windows locks the first byte only.
                        key, branch, number = json.load(handle)
                if dead:
                    ticket.unlink(missing_ok=True)
                    continue
                name = f"pull:{number}" if number else "pull"
                previous = targets.get(key, {}).get(name, {})
                value = previous.get("body") or {}
                if not number and value.get("state") != "CLOSED":
                    number = value.get("number")
                if type(number) is int and number > 0:
                    yield key, name, branch, number, previous

    def pull(self):
        """Read PR state for this target. Group due numbered PRs in the same query."""
        name = f"pull:{self.number}" if self.number else "pull"

        def fetch(state, old):
            targets = state["targets"]
            # Close deadlines often differ by a fraction of the interval.
            soon = time.monotonic() + min(2, self.poll / 4)
            due = {(key, field): (branch, number, row)
                   for key, field, branch, number, row in self._active_pulls(targets)
                   if (key, field) == (self.key, name) or not self._current(row, soon)}
            # Always include the requesting target in its batch, even with many active PRs.
            batch = sorted(due, key=lambda target: target != (self.key, name))[:20]
            numbers = sorted({due[target][1] for target in batch})
            if len(numbers) > 1 and (self.key, name) in due:
                def run_batch():
                    done, _, text, _, retry, _ = github.pull_batch(self.top, numbers)

                    def apply_batch(latest_state):
                        self._limit(latest_state, retry)
                        latest_targets = latest_state["targets"]
                        try:
                            pulls = json.loads(text)["data"]["repository"]
                        except (ValueError, KeyError, TypeError):
                            pulls = None
                        by_number = {}
                        if isinstance(pulls, dict):
                            nodes = (pulls.get("pullRequests") or {}).get("nodes")
                            if isinstance(nodes, list):
                                by_number = {node["number"]: node for node in nodes
                                             if isinstance(node, dict) and isinstance(node.get("number"), int)}
                        for key, field in batch:
                            branch, number, previous = due[key, field]
                            previous = latest_targets.get(key, {}).get(field, previous)
                            body = pulls.get(f"p{number}") if isinstance(pulls, dict) else None
                            if body is None:
                                body = by_number.get(number)
                            good = (isinstance(body, dict) and body.get("number") == number
                                    and body.get("headRefName") == branch and bool(body.get("headRefOid")))
                            if good and field == "pull":
                                body = {field_name: body[field_name] for field_name in _FIELDS.split(",")
                                        if field_name in body}
                            self._record(latest_targets.setdefault(key, {}), field, previous,
                                         body if good else previous.get("body"), None,
                                         "" if good else _problem(done),
                                         connection=done.returncode == github.CONNECTION_FAILED)

                    return apply_batch

                return run_batch

            selector = str(self.number) if self.number else self.branch
            fields = _FIELDS + ",state,mergeCommit" if self.number else _FIELDS

            def run_single():
                done, _, text, _, retry, _ = github.watched_request(
                    self.top, "pr", "view", selector, "--json", fields)

                def apply_single(latest_state):
                    self._limit(latest_state, retry)
                    entries = latest_state["targets"].setdefault(self.key, {})
                    current_old = entries.get(name, old)
                    try:
                        body = json.loads(text) if done.returncode == 0 else None
                    except ValueError:
                        body = None
                    good = (isinstance(body, dict)
                            and body.get("headRefName", self.branch) == self.branch
                            and (not self.number or body.get("number") == self.number))
                    self._record(entries, name, current_old,
                                 body if good else current_old.get("body"), None,
                                 "" if good else _problem(done),
                                 connection=done.returncode == github.CONNECTION_FAILED)

                return apply_single

            return run_single

        return self._read(self.key, name, fetch, "pull")

    def revalidate(self, *, active=False):
        """A new gate needs fresh evidence. A requested rerun expires current answers too."""
        with self._reader() as state:
            targets = state.get("targets", {})
            for key, name in self.readings:
                row = targets.get(key, {}).get(name)
                if row is None:
                    continue
                if active:
                    row["due"] = 0
                    row["delay"] = self.poll / 2
                else:
                    row["revalidate"] = time.monotonic()
            if self.readings:
                self._save(state)

    def pause(self, deadline, *, retry_at=0):
        """Wait for the relevant saved answer to change or its next remote read to be due."""
        with EventWaiter(prefer_kqueue=True) as events:
            try:
                events.watch_path(self.path)
            except OSError:
                pass
            entered = time.monotonic()
            fallback = entered + self.poll
            while True:
                events.begin_pass()
                state = run_files.read_record(self.path)
                targets = state.get("targets", {})
                entries = {(key, name): targets.get(key, {}).get(name) for key, name in self.readings}
                now = time.monotonic()
                limited = _limit_due(state.get("limit", {}), now)
                if limited > now:
                    due = limited
                elif retry_at:
                    return
                else:
                    if any(entries.get(name) and (
                            entries[name]["body"], entries[name]["error"]) != (row["body"], row["error"])
                           for name, row in self.readings.items()):
                        return
                    last_fetched = max(
                        (entries[target]["at"] for target in self.fetched_keys if entries.get(target)),
                        default=entered,
                    )
                    due = min((
                        entered + row["delay"]
                        if target in self.fetched_keys and entered - last_fetched < max(row["delay"], 1.0)
                        else row["due"]
                        for target, row in entries.items() if row and row["due"] > 0
                    ), default=fallback)
                until = min(deadline, due)
                if now >= until:
                    return
                events.wait(until)


def _problem(done):
    said = (done.stderr.strip() or done.stdout.strip() or "no readable answer").splitlines()[-1]
    return said if said.startswith("GitHub did not answer.") else f"GitHub did not answer: {said.rstrip('.')}"
