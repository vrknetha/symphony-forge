"""Active GitHub waits share one reader in the repository's common Git directory."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from forge.git import github, transport
from forge.adapters.runner_events import EventWaiter, _stat_sig
from forge.state import locks, run_files

_KEEP = 1800
_FIELDS = "mergeable,headRefOid,number,headRefName"
_OPEN_PULLS_ARGS = ("repos/{owner}/{repo}/pulls", "--method", "GET",
                    "--raw-field", "state=open", "--raw-field", "per_page=100")
_OPEN_PULLS_KEY = json.dumps(["open-pulls"])
_OPEN_PULLS_NAME = json.dumps([".", _OPEN_PULLS_ARGS[0], list(_OPEN_PULLS_ARGS[1:]), True])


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
              pull: bool = True, max_poll: float | None = None, include_state: bool = False):
    """Register until the caller leaves its wait, including on refusal or Ctrl-C."""
    watch = Subscription(top, branch, head, poll, number, max_poll=max_poll, include_state=include_state)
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
            handle.write(b" " + json.dumps([watch.key, branch, number, watch.pull_name]).encode())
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
    def __init__(self, top, branch, head, poll, number, *, max_poll: float | None = None,
                 include_state: bool = False):
        self.top, self.branch, self.number = top, branch, number
        self.path = transport.forge_dir(top) / "github-watch.json"
        self.key = json.dumps([branch, head])
        self.commit_key = json.dumps([head])
        self.poll = max(0.01, poll)
        self.max_poll = max(self.poll, max_poll if max_poll is not None else self.poll * 4)
        self.include_state = include_state
        self.pull_name = f"pull:{number}" if number else ("pull:state" if include_state else "pull")
        self.started = time.monotonic()
        self.fresh_since = None
        self.keep_errors = False
        self.readings = {}
        self.fetched_keys = set()
        self.fetched = False
        self.changed = False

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
        delay = min(self.max_poll, previous.get("delay", self.poll) * 2) if steady else 1 if connection else self.poll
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
                self.changed = False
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
                    self.changed = False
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
                changed = row["body"] != previous.get("body") and not row["error"]
                if changed:
                    state["limit"] = {}
                self._save(state)
            self.fetched = True
            self.changed = changed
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
                        payload = json.load(handle)
                        key, branch, number = payload[:3]
                        name = payload[3] if len(payload) > 3 else (f"pull:{number}" if number else "pull")
                if dead:
                    ticket.unlink(missing_ok=True)
                    continue
                previous = targets.get(key, {}).get(name, {})
                value = previous.get("body") or {}
                if not number and name == "pull":
                    number = value.get("number")
                if type(number) is int and number > 0:
                    yield key, name, branch, number, previous

    def pull(self):
        """Read PR state for this target. Group due numbered PRs in the same query."""
        name = self.pull_name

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

            if not self.number and self.include_state:
                from forge.workflows import release

                production = release.setting(self.top)
                fields = _FIELDS + ",state,mergeCommit,baseRefName"

                def run_branch_list():
                    done, _, text, _, retry, _ = github.watched_request(
                        self.top, "pr", "list", "--head", self.branch, "--state", "all", "--json", fields)

                    def apply_branch_list(latest_state):
                        self._limit(latest_state, retry)
                        entries = latest_state["targets"].setdefault(self.key, {})
                        current_old = entries.get(name, old)
                        try:
                            raw = json.loads(text) if done.returncode == 0 else None
                        except ValueError:
                            raw = None
                        good = isinstance(raw, list)
                        chosen = None
                        if good:
                            eligible = [
                                pr for pr in raw if isinstance(pr, dict)
                                and pr.get("headRefName", self.branch) == self.branch
                                and (production is None or pr.get("baseRefName") != production)
                            ]
                            rank = {"OPEN": 0, "MERGED": 1, "CLOSED": 2}
                            if eligible:
                                chosen = min(
                                    eligible,
                                    key=lambda pr: (rank.get(pr.get("state"), 3), -(pr.get("number") or 0)),
                                )
                            else:
                                chosen = {"headRefName": self.branch, "state": ""}
                        self._record(entries, name, current_old,
                                     chosen if good else current_old.get("body"), None,
                                     "" if good else _problem(done),
                                     connection=done.returncode == github.CONNECTION_FAILED)

                    return apply_branch_list

                return run_branch_list

            selector = str(self.number) if self.number else self.branch
            fields = _FIELDS + ",state,mergeCommit,baseRefName" if (self.number or self.include_state) else _FIELDS

            def run_single():
                done, _, text, _, retry, _ = github.watched_request(
                    self.top, "pr", "view", selector, "--json", fields)

                def apply_single(latest_state):
                    self._limit(latest_state, retry)
                    latest_targets = latest_state["targets"]
                    entries = latest_targets.setdefault(self.key, {})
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
                    if good:
                        for other_key, other_field in batch:
                            if (other_key, other_field) == (self.key, name):
                                continue
                            other_branch, other_number, other_prev = due[other_key, other_field]
                            if (other_branch != body.get("headRefName")
                                    or other_number != body.get("number")
                                    or (other_field != "pull" and "state" not in body)):
                                continue
                            other_body = ({field_name: body[field_name] for field_name in _FIELDS.split(",")
                                           if field_name in body} if other_field == "pull" else body)
                            other_entries = latest_targets.setdefault(other_key, {})
                            self._record(other_entries, other_field,
                                         other_entries.get(other_field, other_prev), other_body, None, "")

                return apply_single

            return run_single

        return self._read(self.key, name, fetch, "pull")

    def open_pulls(self, *, remote_branches: tuple[str, ...] = ()) -> list[dict]:
        """Read open pull requests with ETag support, track remote PR identities, and confirm merges."""
        from forge.workflows import repo_runtime as repo
        from forge.workflows import work_queue
        from forge.workflows import board_facts, release

        production = release.setting(self.top)
        cached_before = board_facts.cached_open_prs(self.top)
        raw = self.rest(".", *_OPEN_PULLS_ARGS)
        normalized = [_normalize_rest_pr(pr) for pr in raw if isinstance(pr, dict)]
        list_changed = self.changed

        current_open: dict[str, dict] = {}
        for pr in normalized:
            branch = pr.get("headRefName", "")
            if (isinstance(branch, str) and branch.startswith(work_queue._PREFIXES)
                    and type(pr.get("number")) is int and pr["number"] > 0
                    and pr.get("isCrossRepository") is not True
                    and (production is None or pr.get("baseRefName") != production)):
                current_open[branch] = pr

        newly_pending: set[str] = set()
        pending: list[tuple[str, int]] = []
        with self._reader() as state:
            remote_prs = state.setdefault("remote_prs", {})
            state_dirty = False
            for pr in cached_before:
                if not isinstance(pr, dict):
                    continue
                branch = pr.get("headRefName", "")
                if (isinstance(branch, str) and branch not in remote_prs
                        and branch.startswith(work_queue._PREFIXES)
                        and type(pr.get("number")) is int and pr["number"] > 0
                        and pr.get("isCrossRepository") is not True
                        and (production is None or pr.get("baseRefName") != production)):
                    remote_prs[branch] = {
                        "number": pr["number"], "head": pr.get("headRefOid", ""),
                        "state": "OPEN", "pending_confirm": False,
                    }
                    state_dirty = True
            for branch, pr in current_open.items():
                updated = {
                    "number": pr["number"], "head": pr.get("headRefOid", ""),
                    "state": "OPEN", "pending_confirm": False,
                }
                if remote_prs.get(branch) != updated:
                    remote_prs[branch] = updated
                    state_dirty = True
            for branch, info in list(remote_prs.items()):
                if not isinstance(info, dict) or branch in current_open:
                    continue
                if info.get("state") == "OPEN" and not info.get("pending_confirm"):
                    info["pending_confirm"] = True
                    newly_pending.add(branch)
                    state_dirty = True
                if info.get("pending_confirm") and type(info.get("number")) is int and info["number"] > 0:
                    pending.append((branch, info["number"]))
            if state_dirty:
                self._save(state)

        confirmed_any = False
        pending_branches = {branch for branch, _ in pending}
        for branch, number in pending:
            with subscribe(self.top, branch, "", self.poll, number=number,
                           max_poll=self.max_poll, include_state=True) as pr_watch:
                now = time.monotonic()
                if branch not in newly_pending and now < pr_watch.next_due():
                    continue
                pr_watch.begin_pass(fresh_since=now if branch in newly_pending else None)
                try:
                    body = pr_watch.pull()
                except ReadError:
                    continue
            if not isinstance(body, dict) or body.get("headRefName") != branch or body.get("number") != number:
                continue
            pr_state = body.get("state", "")
            base = body.get("baseRefName", "")
            head = body.get("headRefOid", "")
            tip = repo.run("git", "rev-parse", "--verify", f"origin/{branch}", cwd=self.top)
            local_tip = tip.stdout.strip() if tip.returncode == 0 else ""
            with self._reader() as state:
                remote_prs = state.setdefault("remote_prs", {})
                current = remote_prs.get(branch)
                if not isinstance(current, dict) or current.get("number") != number or not current.get("pending_confirm"):
                    continue
                if pr_state == "MERGED" and (production is None or (base and base != production)):
                    remote_prs[branch] = {
                        "number": number, "head": head, "state": "MERGED",
                        "pending_confirm": False, "local_tip": local_tip,
                    }
                    confirmed_any = True
                elif pr_state == "OPEN":
                    remote_prs[branch] = {
                        "number": number, "head": head, "state": "OPEN", "pending_confirm": False,
                    }
                else:
                    remote_prs[branch] = {
                        "number": number, "head": head, "state": pr_state or "CLOSED",
                        "pending_confirm": False,
                    }
                self._save(state)

        # Resolve outstanding remote-tracking branches that have no open snapshot or known PR identity.
        for branch in remote_branches:
            if branch in current_open or branch in pending_branches:
                continue
            with subscribe(self.top, branch, "", self.poll, number=None,
                           max_poll=self.max_poll, include_state=True) as pr_watch:
                if time.monotonic() < pr_watch.next_due():
                    continue
                pr_watch.begin_pass()
                try:
                    body = pr_watch.pull()
                except ReadError:
                    continue
            if not isinstance(body, dict) or body.get("headRefName") != branch:
                continue
            pr_state = body.get("state", "")
            base = body.get("baseRefName", "")
            head = body.get("headRefOid", "")
            number = body.get("number")
            if pr_state == "MERGED" and (production is None or (base and base != production)):
                tip = repo.run("git", "rev-parse", "--verify", f"origin/{branch}", cwd=self.top)
                local_tip = tip.stdout.strip() if tip.returncode == 0 else ""
                with self._reader() as state:
                    remote_prs = state.setdefault("remote_prs", {})
                    remote_prs[branch] = {
                        "number": number, "head": head, "state": "MERGED",
                        "pending_confirm": False, "local_tip": local_tip,
                    }
                    self._save(state)
                confirmed_any = True
            elif pr_state == "OPEN" and type(number) is int and number > 0 and (production is None or base != production):
                with self._reader() as state:
                    remote_prs = state.setdefault("remote_prs", {})
                    remote_prs[branch] = {
                        "number": number, "head": head, "state": "OPEN", "pending_confirm": False,
                    }
                    self._save(state)

        self.changed = list_changed or confirmed_any
        if self.changed:
            board_facts.save_open_snapshot(self.top, normalized)
        return normalized

    def open_pulls_due(self, remote_branches: tuple[str, ...] = ()) -> float:
        now = time.monotonic()
        state = run_files.read_record(self.path)
        limited = _limit_due(state.get("limit", {}), now)
        targets = state.get("targets", {})
        row = targets.get(_OPEN_PULLS_KEY, {}).get(_OPEN_PULLS_NAME, {})
        due = row.get("due", 0.0) if isinstance(row, dict) else 0.0
        dues = [max(limited, due)]
        remote_prs = state.get("remote_prs", {})
        for branch, info in remote_prs.items():
            if isinstance(info, dict) and info.get("pending_confirm") and type(info.get("number")) is int:
                p_row = targets.get(json.dumps([branch, ""]), {}).get(f"pull:{info['number']}", {})
                p_due = p_row.get("due", 0.0) if isinstance(p_row, dict) else 0.0
                dues.append(max(limited, p_due))
        for branch in remote_branches:
            info = remote_prs.get(branch)
            if isinstance(info, dict) and (info.get("state") == "OPEN" or info.get("pending_confirm")):
                continue
            b_row = targets.get(json.dumps([branch, ""]), {}).get("pull:state", {})
            b_due = b_row.get("due", 0.0) if isinstance(b_row, dict) else 0.0
            dues.append(max(limited, b_due))
        return min(dues)

    def next_due(self, name: str | None = None, *, key: str | None = None) -> float:
        now = time.monotonic()
        state = run_files.read_record(self.path)
        limited = _limit_due(state.get("limit", {}), now)
        row = state.get("targets", {}).get(key or self.key, {}).get(name or self.pull_name, {})
        due = row.get("due", 0.0) if isinstance(row, dict) else 0.0
        return max(limited, due)

    def cached_pull(self) -> tuple[dict | None, float, str]:
        now = time.monotonic()
        state = run_files.read_record(self.path)
        limited = _limit_due(state.get("limit", {}), now)
        row = state.get("targets", {}).get(self.key, {}).get(self.pull_name, {})
        if not isinstance(row, dict) or not row:
            return None, limited, ""
        return row.get("body"), max(limited, row.get("due", 0.0)), row.get("error", "")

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


def _normalize_rest_pr(pr: dict) -> dict:
    if "headRefName" in pr:
        return pr
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    head_repo = (head.get("repo") or {}).get("full_name") if isinstance(head.get("repo"), dict) else None
    base_repo = (base.get("repo") or {}).get("full_name") if isinstance(base.get("repo"), dict) else None
    return {
        "number": pr.get("number"),
        "headRefName": head.get("ref", ""),
        "headRefOid": head.get("sha", ""),
        "baseRefName": base.get("ref", ""),
        "state": (pr.get("state") or "open").upper(),
        "isCrossRepository": bool(head_repo and base_repo and head_repo != base_repo),
        "body": pr.get("body") or "",
        "url": pr.get("html_url") or pr.get("url") or "",
        "isDraft": bool(pr.get("draft", False)),
        "createdAt": pr.get("created_at", ""),
        "updatedAt": pr.get("updated_at", ""),
    }


def _watch_file(top: Path) -> Path:
    from forge.workflows import repo_runtime as repo

    return repo._common_path(top) / "forge" / "github-watch.json"


def waiters_marker(top: Path) -> Path:
    return _watch_file(top).with_name("github-watch-waiters")


@contextmanager
def watch_waiter(top: Path):
    """Register an active offline wait listener so a running watcher refreshes open PRs."""
    folder = _watch_file(top).parent
    if not folder.is_dir():
        yield
        return
    ticket = folder / f"github-waiter-{uuid4().hex}.sub"
    marker = waiters_marker(top)
    handle = None
    try:
        with locks._one_at_a_time(folder / "github-watch-subscribers"):
            handle = ticket.open("w+b")
            if not locks._try_lock(handle):
                handle.close()
                handle = None
                ticket.unlink(missing_ok=True)
            else:
                handle.write(b" 1")
                handle.flush()
                marker.touch()
    except OSError:
        if handle is not None:
            handle.close()
            handle = None
        ticket.unlink(missing_ok=True)
    try:
        yield
    finally:
        if handle is not None:
            try:
                with locks._one_at_a_time(folder / "github-watch-subscribers"):
                    locks._unlock(handle)
                    handle.close()
                    ticket.unlink(missing_ok=True)
                    marker.touch()
            except OSError:
                pass


def has_wait_listener(top: Path) -> bool:
    """Whether any live `forge next --wait` process is waiting on this repo."""
    folder = _watch_file(top).parent
    if not folder.is_dir():
        return False
    alive = False
    try:
        with locks._one_at_a_time(folder / "github-watch-subscribers"):
            for ticket in folder.glob("github-waiter-*.sub"):
                try:
                    with ticket.open("r+b") as handle:
                        dead = locks._try_lock(handle)
                        if dead:
                            locks._unlock(handle)
                except OSError:
                    continue
                if dead:
                    ticket.unlink(missing_ok=True)
                else:
                    alive = True
    except OSError:
        return False
    return alive


def is_merged_tip(top: Path, branch: str, head: str) -> bool:
    """Whether the shared watch cache has an authoritative MERGED record for `branch`."""
    if not head:
        return False
    from forge.workflows import release

    production = release.setting(top)
    state = run_files.read_record(_watch_file(top))
    remote = state.get("remote_prs", {}).get(branch)
    if (isinstance(remote, dict) and remote.get("state") == "MERGED"
            and not remote.get("pending_confirm")
            and (remote.get("head") == head or remote.get("local_tip") == head)):
        return True
    for entries in state.get("targets", {}).values():
        if not isinstance(entries, dict):
            continue
        for row in entries.values():
            if not isinstance(row, dict) or row.get("error"):
                continue
            body = row.get("body")
            if (isinstance(body, dict) and body.get("headRefName") == branch
                    and body.get("state") == "MERGED"
                    and body.get("headRefOid") == head
                    and (production is None or (body.get("baseRefName") and body.get("baseRefName") != production))):
                return True
    return False


class WaitWatcher:
    """Passive shared-watcher open-PR reader for `forge next --wait` when the local runner is idle."""

    def __init__(self, top: Path, events, prs_cache: Path, *, poll: float, max_poll: float):
        self._top = top
        self._events = events
        self._prs_cache = prs_cache
        self._poll = max(0.01, poll)
        self._max_poll = max(self._poll, max_poll)
        self._cm: Any = None
        self._watch: Subscription | None = None
        self._due: float | None = None

    def _ensure(self, now: float, remote_branches: tuple[str, ...] = ()) -> Subscription:
        if self._watch is None:
            self._cm = subscribe(self._top, "", "open-pulls", self._poll, pull=False, max_poll=self._max_poll)
            self._watch = self._cm.__enter__()
            cached_due = self._watch.open_pulls_due(remote_branches)
            self._due = max(cached_due, now + self._poll)
        return self._watch

    def next_due(self, now: float, remote_branches: tuple[str, ...] = ()) -> float:
        self._ensure(now, remote_branches)
        assert self._due is not None
        return self._due

    def poll_if_due(self, now: float, remote_branches: tuple[str, ...] = ()) -> tuple[bool, float]:
        watch = self._ensure(now, remote_branches)
        assert self._due is not None
        if now < self._due:
            return False, self._due
        watch.begin_pass()
        before_cache = _stat_sig(self._prs_cache)
        try:
            watch.open_pulls(remote_branches=remote_branches)
        except ReadError as exc:
            next_at = exc.retry_at or watch.open_pulls_due(remote_branches) or (now + self._poll)
            self._due = max(next_at, now + 0.01)
            return False, self._due
        if self._events is not None:
            self._events.note_if_changed(self._prs_cache, before_cache)
        next_at = watch.open_pulls_due(remote_branches) or (now + self._poll)
        self._due = max(next_at, now + 0.01)
        return watch.changed, self._due

    def close(self) -> None:
        if self._cm is not None:
            self._cm.__exit__(None, None, None)
            self._cm = None
            self._watch = None
            self._due = None


def cached_open_pulls(top: Path) -> list[dict]:
    """Read open pull requests from the shared watch cache without calling GitHub."""
    state = run_files.read_record(_watch_file(top))
    by_branch: dict[str, dict] = {}
    for entries in state.get("targets", {}).values():
        if not isinstance(entries, dict):
            continue
        for name, row in entries.items():
            if not isinstance(row, dict) or row.get("error"):
                continue
            body = row.get("body")
            if isinstance(body, list) and "repos/{owner}/{repo}/pulls" in name:
                for pr in body:
                    if isinstance(pr, dict):
                        normalized = _normalize_rest_pr(pr)
                        if normalized.get("headRefName") and normalized.get("state", "OPEN") == "OPEN":
                            by_branch[normalized["headRefName"]] = normalized
            elif (isinstance(body, dict) and body.get("headRefName")
                  and body.get("state", "OPEN") == "OPEN" and "body" in body):
                by_branch[body["headRefName"]] = body
    return list(by_branch.values())


def pr_number(detail: str) -> int | None:
    parts = detail.rstrip("/").rsplit("/pull/", 1)
    return int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else None


def item_branch(item: str) -> str:
    return f"task/{item.replace('/', '-')}" if "/" in item else f"fix/{item}"


class RunnerWatch:
    """Manage active GitHub watch subscriptions for the background runner."""

    def __init__(self, events, *, poll: float, max_poll: float, on_error=None):
        self._events = events
        self._poll = poll
        self._max_poll = max_poll
        self._on_error = on_error
        self._subs: dict[tuple[Path, str], tuple[str, Any, Subscription]] = {}
        self._open_subs: dict[Path, tuple[Any, Subscription]] = {}
        self._open_due: dict[Path, float] = {}
        self._watched_repos: set[Path] = set()
        self._watched_waiters: set[Path] = set()

    def _log(self, top: Path, branch: str, err: str) -> None:
        if err and self._on_error is not None:
            self._on_error(top, f"[runner] GitHub read failed for {branch}: {err}\n")

    def _watch_file_for(self, top: Path, path: Path, kind: str) -> None:
        if self._events is None:
            return
        report = (lambda msg, repo_top=top: self._on_error(repo_top, msg)) if self._on_error else None
        self._events._ensure_watch(("repo", (top, kind)), path, tag=("repo", top), on_error=report)

    def watch_waiters(self, top: Path) -> None:
        if top not in self._watched_waiters:
            self._watch_file_for(top, waiters_marker(top), "gh-waiters")
            self._watched_waiters.add(top)

    def sync(self, top: Path, item: str, branch: str, *, number: int | None = None) -> Subscription:
        key = (top, item)
        existing = self._subs.get(key)
        if existing is not None and existing[0] == branch and (number is None or existing[2].number == number):
            return existing[2]
        if existing is not None:
            self.unwatch(top, item)
        cm = subscribe(top, branch, "", self._poll, number=number,
                       max_poll=self._max_poll, include_state=True)
        watch = cm.__enter__()
        self._subs[key] = (branch, cm, watch)
        if top not in self._watched_repos:
            self._watch_file_for(top, watch.path, "gh-watch")
            self._watched_repos.add(top)
        return watch

    def unwatch(self, top: Path, item: str) -> None:
        entry = self._subs.pop((top, item), None)
        if entry is not None:
            entry[1].__exit__(None, None, None)

    def unwatch_open_pulls(self, top: Path) -> None:
        self._open_due.pop(top, None)
        entry = self._open_subs.pop(top, None)
        if entry is not None:
            entry[0].__exit__(None, None, None)

    def sync_open_pulls(self, remembered: list[Path], remembered_set: set[Path], now: float) -> bool:
        for stale in list(self._open_subs.keys() - remembered_set):
            self.unwatch_open_pulls(stale)
        for top in remembered:
            self.watch_waiters(top)
            if has_wait_listener(top):
                self._open_due[top] = self.poll_open_pulls(top, now)
            else:
                self.unwatch_open_pulls(top)
        return bool(self._open_due)

    def merge_deadline(self, deadline: float | None) -> float | None:
        if not self._open_due:
            return deadline
        open_due = min(self._open_due.values())
        return open_due if deadline is None else min(deadline, open_due)

    def poll_open_pulls(self, top: Path, now: float) -> float:
        entry = self._open_subs.get(top)
        if entry is None:
            cm = subscribe(top, "", "open-pulls", self._poll, pull=False, max_poll=self._max_poll)
            watch = cm.__enter__()
            self._open_subs[top] = (cm, watch)
        else:
            watch = entry[1]
        due = watch.open_pulls_due()
        if now < due:
            return due
        watch.begin_pass()
        before = _stat_sig(watch.path) if self._events is not None else None
        try:
            watch.open_pulls()
        except ReadError as exc:
            if self._events is not None:
                self._events.note_if_changed(watch.path, before)
            self._log(top, "open pull requests", str(exc))
            next_at = exc.retry_at or watch.open_pulls_due() or (now + watch.poll)
            return max(next_at, now + 0.01)
        if self._events is not None:
            self._events.note_if_changed(watch.path, before)
        next_at = watch.open_pulls_due() or (now + watch.poll)
        return max(next_at, now + 0.01)

    def close(self) -> None:
        for key in list(self._subs):
            self.unwatch(*key)
        for top in list(self._open_subs):
            self.unwatch_open_pulls(top)

    def poll(self, top: Path, item: str, now: float, *, due_at: float = 0.0,
             stop_on_closed: bool = True) -> tuple[str | None, float]:
        from forge.workflows import release

        entry = self._subs.get((top, item))
        if entry is None:
            return None, now
        branch, _, watch = entry
        production = release.setting(top)
        body, cached_due, _ = watch.cached_pull()
        if (watch.number is not None and isinstance(body, dict) and body.get("headRefName") == branch
                and body.get("number") == watch.number
                and (production is None or (body.get("baseRefName") and body.get("baseRefName") != production))):
            cached_state = body.get("state")
            if cached_state == "MERGED" or (stop_on_closed and cached_state == "CLOSED"):
                return cached_state, cached_due
        stale_terminal = (watch.number is None and isinstance(body, dict)
                          and body.get("state") in ("MERGED", "CLOSED"))
        target_due = due_at if stale_terminal else max(due_at, cached_due)
        if now < target_due:
            return "OPEN", target_due
        watch.begin_pass(fresh_since=now if stale_terminal else None)
        before = _stat_sig(watch.path) if self._events is not None else None
        try:
            fresh = watch.pull()
        except ReadError as exc:
            if self._events is not None:
                self._events.note_if_changed(watch.path, before)
            self._log(top, branch, str(exc))
            next_at = exc.retry_at or watch.next_due() or (now + watch.poll)
            return None, max(next_at, now + 0.01)
        if self._events is not None:
            self._events.note_if_changed(watch.path, before)
        state = fresh.get("state", "") if isinstance(fresh, dict) else ""
        if (production is not None and isinstance(fresh, dict)
                and fresh.get("baseRefName") == production):
            # A numbered PR targeting the production branch cannot settle work on the default branch.
            if watch.number is not None:
                self.unwatch(top, item)
                cm = subscribe(top, branch, "", self._poll, number=None,
                               max_poll=self._max_poll, include_state=True)
                self._subs[(top, item)] = (branch, cm, cm.__enter__())
            return "OPEN", now + self._poll
        if not stop_on_closed and state == "CLOSED" and watch.number is not None:
            # Retire a closed dependency PR pin so later polls can see a reopened or replacement PR.
            self.unwatch(top, item)
            cm = subscribe(top, branch, "", self._poll, number=None,
                           max_poll=self._max_poll, include_state=True)
            self._subs[(top, item)] = (branch, cm, cm.__enter__())
            return state, now + self._poll
        next_at = watch.next_due() or (now + watch.poll)
        return state, max(next_at, now + 0.01)

    def check_once(self, top: Path, branch: str, *, number: int | None = None) -> str | None:
        from forge.workflows import release

        production = release.setting(top)
        with subscribe(top, branch, "", self._poll, number=number,
                       max_poll=self._max_poll, include_state=True) as watch:
            watch.begin_pass(fresh_since=time.monotonic() if number is None else None)
            try:
                body = watch.pull()
            except ReadError as exc:
                self._log(top, branch, str(exc))
                return None
            if not isinstance(body, dict):
                return ""
            if production is not None and body.get("baseRefName") == production:
                return ""
            return body.get("state", "")
