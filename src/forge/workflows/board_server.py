"""`forge board`'s live page: a server on 127.0.0.1 at a free port that answers only with this run's
token and stops after 30 minutes without a page. A request serves the last snapshot while the cheaply checked
inputs are unchanged; otherwise one background thread rebuilds only the changed rows, a request
waits at most REBUILD_WAIT and then gets the last snapshot marked as updating, and `/events` says
"changed" when a new one exists, "failed" when a rebuild fails and "recovered" when the next one works.
The last snapshot and its rows are saved, so a restart is instant.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import select
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from forge.workflows import repo_runtime as repo
import copy
import functools
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from forge import __version__
from forge.workflows import approval, board_cto, board_facts, board_graph, codex, item_time, lane_state as machine, native, plan_scope, review_cause, status_facts, task
from forge.workflows import plan_records as story
from forge.workflows.board_reads import (
    STATE, STATUS, _checks, _day, _display_names, _event_history, _machine_history, _machine_prs,
    _read, _read_rounds, _rollup, _stage_seconds, _starters, _step, _steps, _when, active_runs, repo_root,
)
from forge.workflows import board_item_time, board_reads

PLAN = re.compile(r"/plan/([A-Z][A-Z0-9-]*)")
APP = Path(__file__).resolve().parent.parent / "board_app"
ASSET = re.compile(r"/([a-z-]+)\.(js|css)")
KINDS = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}
# Nothing on the page loads from or talks to another origin, and nothing inline runs.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Files under Forge's folder the board never reads: the derivation's own writes, which would rebuild
# forever, and test runs' per-test results, which the test lane rewrites all the time.
WRITTEN = re.compile(r"(-cache\.json|-cache\.lock|^test-results-.*\.txt|^known-issues-pr-\d+\.json|"
                     r"^check-wait-.*\.(?:json|guard)|^github-check-wait-.*\.lock|"
                     r"^(?:work-intake|land|test)-.*\.log|prs-week-[\d-]+\.json|viewer-login\.json|"
                     r"known-issues\.json|board-snapshot\.json|\.guard|\.tmp|\.new)$")
UNREADABLE = "The board could not read the work. The terminal that runs it shows why."
SAY_LIMIT = 5  # lines of errors on the terminal in all; see Snapshots.say
# ponytail: the tests' seams, like FORGE_CHECKS_WAIT
FETCH_WAIT = float(os.environ.get("FORGE_BOARD_FETCH_WAIT", "60"))
# How long a request waits for a rebuild before it gets the last snapshot marked as updating.
REBUILD_WAIT = float(os.environ.get("FORGE_BOARD_REBUILD_WAIT", "0.5"))
TICK = 1.0  # seconds between the events stream's input checks
IDLE_WAIT = 30 * 60  # seconds without an open page before the server stops
DENIED = "This board link is not valid. Open the board again to get a new link."
ASSIGN_WAIT = 300  # seconds `forge assign` may take, a fetch and a push included
ASSIGNING = threading.Lock()  # one assignment at a time: two would commit in the same story checkout
ASSIGN_FAILED = "Forge could not give this work. The terminal that runs the board shows why."
TOOL_FAILED = ("A git step failed. Check the network connection, then try again. "
               "The terminal that runs the board shows the details.")
# Text a person should not have to read: commands, flags, quoted names and tools' own errors.
TOOL_TEXT = re.compile(r"\b(?:forge|git|gh|uv|npm|python3?)\s+[a-z-]|--[a-z]|`|\b(?:failed|fatal|error):", re.I)


def reason(text: str) -> str:
    """A refusal's problem line for the page, without its `Next:` line. From the first sentence
    that holds command or tool text on, it says in plain words that a git step failed."""
    first = text.strip().splitlines()[0] if text.strip() else ""
    if not first or first.startswith(("Traceback", "Next:")):
        return ASSIGN_FAILED
    kept = []
    for sentence in re.split(r"(?<=[.!?])\s+", first):
        if TOOL_TEXT.search(sentence):
            return " ".join([*kept, TOOL_FAILED])
        kept.append(sentence)
    return first


def assign(top: Path, key: str, login: str) -> dict[str, Any]:
    """Runs `forge assign` as its own process and gives the page its outcome in plain words."""
    with ASSIGNING:
        try:
            done = subprocess.run([sys.executable, "-c", "from forge.cli import main; raise SystemExit(main())",
                                   "assign", "--", key, login], cwd=top, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, encoding="utf-8", timeout=ASSIGN_WAIT)
        except subprocess.TimeoutExpired:
            return {"ok": False, "message": "Forge took too long to give this work. Try again in a moment."}
    if done.returncode:
        print(done.stderr, end="", file=sys.stderr, flush=True)  # the terminal keeps the whole refusal
        return {"ok": False, "message": reason(done.stderr)}
    return {"ok": True, "message": reason(done.stdout)}


def _meta_digest(view: dict[str, Any]) -> str:
    """Digest of board summaries outside per-item rows, ignoring live wall-clock/load counters."""
    team = view.get("team") or {}
    stable_team = {k: v for k, v in team.items() if k not in ("in_progress", "blocked")}
    if isinstance(stable_team.get("needs_you"), list):
        stable_team["needs_you"] = [
            {k: v for k, v in row.items() if k not in ("idle_seconds", "waiting_seconds")}
            if isinstance(row, dict) else row
            for row in stable_team["needs_you"]
        ]
    stable = {
        "releases": view.get("releases"),
        "known_issues": view.get("known_issues"),
        "queue": view.get("queue"),
        "dependency_maps": view.get("dependency_maps"),
        "events": view.get("events"),
        "signoff": view.get("signoff"),
        "review_repeats": view.get("review_repeats"),
        "escapes": view.get("escapes"),
        "daily_start_to_merge": view.get("daily_start_to_merge"),
        "team": stable_team,
        "item_ids": [row["id"] for parent in view.get("items") or [] for row in (parent, *(parent.get("children") or []))],
    }
    return hashlib.sha1(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()


class Snapshots:
    """The last Now snapshot and the untrimmed views, rebuilt only when their inputs change."""

    def __init__(self, top: Path):
        self.top = top
        self.common = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top))
        self.repo_root = repo_root(top)
        self.saved = self.common / "forge" / "board-snapshot.json"
        self.lock = threading.Lock()  # one derivation at a time: they share the row cache
        self.done = threading.Condition()
        self.viewers, self.closed_at = 0, time.monotonic()
        self.wanted = threading.Event()
        self.forced, self.cache = False, {"rows": {}, "rebuilt": []}
        self.inputs: tuple[str, str] | None = None
        # When the newest finished rebuild began, and what stopped it, if anything.
        self.finished, self.failed, self.said = 0.0, None, 0
        self.version, self.body, self.updating = 0, b"", b""  # updating: the same snapshot, marked so
        self.view_digest = ""
        self.published_rows: dict[str, str | None] = {}
        self.history_cache: tuple[tuple[str, str], dict[str, Any]] | None = None
        self.pages: dict[bool, tuple[tuple[str, str, int], dict[str, Any], dict[str, Any] | None, dict[str, tuple[str | None, str | None]] | None]] = {}
        self.cto_cache: dict[tuple[tuple[str, str, int], int], dict[str, Any]] = {}
        try:  # the last run's snapshot and rows, so a restart shows the board at once and rebuilds warm
            saved = json.loads(self.saved.read_text(encoding="utf-8"))
            if saved["forge"] == __version__:
                self.cache["rows"], self.inputs = saved["rows"], tuple(saved["inputs"])
                self.published_rows = self._row_fingerprints(saved["view"])
                self.publish(saved["view"])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # no saved board, or one from another Forge: the first request waits for a build

    def _watched_lanes(self) -> bytes:
        lanes = machine._repos_file().parent / "agent-runs.json"  # rewritten on every read, so by content
        if not lanes.is_file():
            return b"[]"
        raw = lanes.read_bytes()
        try:
            entries = json.loads(raw)
        except ValueError:
            return raw
        if not isinstance(entries, list):
            return raw
        own = [entry for entry in entries
               if not isinstance(entry, dict) or not entry.get("repo_root") or entry.get("repo_root") == self.repo_root]
        return json.dumps(own, sort_keys=True).encode("utf-8")

    def watched(self) -> tuple[str, str]:
        """Two digests: git's refs and worktree HEADs, then everything else the board reads."""
        refs, rest = hashlib.sha1(), hashlib.sha1()
        files = [(refs, self.common / "packed-refs"), (refs, self.common / "HEAD"), (refs, self.common / "config")]
        files += [(refs, head) for head in (self.common / "worktrees").glob("*/HEAD")]
        forge_base = self.common / "forge"
        for digest, base in ((refs, self.common / "refs"), (rest, forge_base)):
            for folder, dirs, names in os.walk(base):
                in_threads = False
                if base == forge_base:
                    rel_dir = Path(folder).relative_to(forge_base).as_posix()
                    in_threads = rel_dir == "threads" or rel_dir.startswith("threads/")
                    if rel_dir == "threads":
                        dirs[:] = [d for d in dirs if d != "ask"]
                files += [(digest, Path(folder, name)) for name in names
                          if (name.endswith((".lock", ".log")) if in_threads else not WRITTEN.search(name))]
        for digest, path in sorted(files, key=lambda pair: str(pair[1])):
            try:
                found = path.stat()
            except OSError:  # removed while we looked: the next check sees it gone
                continue
            digest.update(f"{path}\0{found.st_mtime_ns}\0{found.st_size}\n".encode())
        rest.update(json.dumps(self.local_files()).encode())
        rest.update(self._watched_lanes())  # scoped to this repo so other repos' ticks skip rebuilds
        return refs.hexdigest(), rest.hexdigest()

    def local_files(self) -> list[tuple[str, str, int, int]]:
        """The files the board reads from each checkout's disk, uncommitted edits included, with their
        times and sizes: settings, the roadmap, and each Forge branch's own records and plan. Checkouts
        come from git's files, without a git process."""
        # ponytail: a Forge branch's edits to other items' records are not watched (tens of thousands of
        # files on a big repo); watch them too if a worker ever edits another item's record.
        found = []
        for tree, head in [(self.common.parent, self.common / "HEAD"),
                           *((None, head) for head in (self.common / "worktrees").glob("*/HEAD"))]:
            try:  # gitdir names the checkout's .git file, absolute or relative to this folder
                tree = tree or (head.parent / head.with_name("gitdir").read_text(encoding="utf-8").strip()).parent
                branch = head.read_text(encoding="utf-8").strip().removeprefix("ref: refs/heads/")
            except OSError:  # removed while we looked: the next check sees it gone
                continue
            kind, _, name = branch.partition("/")
            paths = [tree / "forge.toml", tree / "plans/roadmap.json"]
            if kind == "fix":
                paths.append(tree / f".factory/fixes/{name}.json")
            elif kind == "story":
                paths += [*(tree / f".factory/stories/{name}").rglob("*.json"), tree / f"plans/{name}.md",
                          tree / f"plans/{name}.read.md"]
            elif kind == "task":
                paths += [path for path in (tree / ".factory/stories").glob("*/tasks/*.json")
                          if f"{path.parent.parent.name}-{path.stem}" == name]
            elif kind == "forge":  # migrate's branch rewrites every record
                paths += (tree / ".factory").rglob("*.json")
            for path in paths:
                with contextlib.suppress(OSError):  # removed while we looked: the next check sees it gone
                    found.append((branch, path.relative_to(tree).as_posix(), (seen := path.stat()).st_mtime_ns,
                                  seen.st_size))
        return found

    def now(self) -> tuple[int, bytes]:
        """The Now view. When an input changed, a request waits up to REBUILD_WAIT for a rebuild
        that read inputs at least as new as it saw; past that it gets the last snapshot marked as
        updating, and the events stream says "changed" once the rebuild is done."""
        asked = time.monotonic()
        if self.watched() == self.inputs:
            return self.version, self.body
        self.wanted.set()
        with self.done:
            fresh = self.done.wait_for(lambda: self.finished >= asked, timeout=None if not self.body else REBUILD_WAIT)
            if fresh and self.failed is not None:
                raise self.failed
            return self.version, self.body if fresh else self.updating

    def changed(self) -> int:
        """The newest snapshot's version, asking for a rebuild when an input changed; never waits."""
        if self.watched() != self.inputs:
            self.wanted.set()
        return self.version

    def publish(self, view: dict[str, Any]) -> None:
        self.version = view["snapshot"]["version"]
        self.view_digest = _meta_digest(view)
        self.body = json.dumps(view).encode("utf-8")
        self.updating = json.dumps({**view, "snapshot": {**view["snapshot"], "updating": True}}).encode("utf-8")

    def _row_fingerprints(self, view: dict[str, Any]) -> dict[str, str | None]:
        """Map each visible row id to its cached input digest (None if live/uncached)."""
        rows = self.cache["rows"]
        return {
            row["id"]: (entry[0] if isinstance(entry, (list, tuple)) and entry else None)
            for parent in view.get("items") or []
            for row in (parent, *(parent.get("children") or []))
            for entry in (rows.get(row["id"]),)
        }

    def _history(self, refs_digest: str, local_files: list[tuple[str, str, int, int]]) -> dict[str, Any]:
        key = (refs_digest, hashlib.sha1(json.dumps(local_files).encode("utf-8")).hexdigest())
        if self.history_cache is None or self.history_cache[0] != key:
            self.history_cache = (key, _machine_history(self.top))
        return self.history_cache[1]

    def keep_building(self) -> None:
        """Rebuilds whenever a request saw changed inputs or the minute's fetch asked for one."""
        while True:
            self.wanted.wait()
            self.wanted.clear()
            started, seen, failed = time.monotonic(), self.watched(), None
            try:
                forced = self.forced
                if forced or seen != self.inputs:
                    self.forced = False
                    self.build(seen, forced_only=forced and seen == self.inputs)
            except Exception as error:  # the waiting request shows it; this thread keeps building
                if repr(error) != repr(self.failed):  # once for a failure that lasts
                    self.say(error)
                failed = error
            with self.done:
                self.finished, self.failed = started, failed
                self.done.notify_all()

    def say(self, error: Exception) -> None:
        """One short line on the terminal for a failure, and no more than SAY_LIMIT in all. The output can be a pipe
        that nobody reads, which holds about four kilobytes on Windows: a print that waits for room would block the
        builder for good, and the board would never recover. This much always fits."""
        if self.said < SAY_LIMIT:
            self.said += 1
            line = " ".join(f"{type(error).__name__}: {error}".split())[:200]
            print(f"The board could not read the work. {line}", file=sys.stderr, flush=True)

    def build(self, seen: tuple[str, str], *, forced_only: bool = False) -> None:
        with self.lock:
            with repo.command_cache():
                local = self.local_files()
                history = self._history(seen[0], local)
                self.cache.update(rebuilt=[], local=local)
                view = machine_board(self.top, history, cache=self.cache)
            digest = _meta_digest(view)
            row_hashes = self._row_fingerprints(view)
            all_cached = all(value is not None for value in row_hashes.values())
            if (forced_only and self.body and all_cached
                    and row_hashes == self.published_rows and digest == self.view_digest):
                with self.done:
                    self.inputs = seen
                return
            view["snapshot"] = {"version": self.version + 1, "rows_rebuilt": self.cache["rebuilt"]}
            rows = json.dumps({"forge": __version__, "inputs": seen, "rows": self.cache["rows"], "view": view})
        with self.done:
            self.published_rows = row_hashes
            self.publish(view)
            self.inputs = seen
        with contextlib.suppress(OSError):  # a failed write only costs the next start its head start
            spare = self.saved.with_name(self.saved.name + ".tmp")
            spare.write_text(rows, encoding="utf-8")
            os.replace(spare, self.saved)

    def _untrimmed_entry(self, *, summary: bool = False) -> tuple[
        tuple[str, str, int], dict[str, Any], dict[str, Any] | None,
        dict[str, tuple[str | None, str | None]] | None, dict[str, Any]
    ]:
        refs_digest = self.watched()[0]
        with self.lock:
            local = self.local_files()
            local_digest = hashlib.sha1(json.dumps(local).encode("utf-8")).hexdigest()
            key = (refs_digest, local_digest, self.version)
            current = self.pages.get(summary)
            if current is None or current[0] != key:
                with repo.command_cache():
                    history = self._history(refs_digest, local)
                    sources: dict[str, Any] | None = {} if summary else None
                    authors: dict[str, tuple[str | None, str | None]] | None = {} if summary else None
                    view = machine_board(self.top, history, trim=False, summary=summary,
                                         cache=None if summary else self.cache,
                                         time_sources=sources, row_authors=authors)
                    current = (key, view, sources, authors)
                    self.pages[summary] = current
            else:
                history = self._history(refs_digest, local)
            return current[0], current[1], current[2], current[3], history

    def untrimmed(self, *, summary: bool = False) -> dict[str, Any]:
        """Every item, finished ones included, cached until a ref or snapshot changes."""
        return self._untrimmed_entry(summary=summary)[1]

    def item_time_report(self, query: dict[str, list[str]]) -> dict[str, Any]:
        def load_summary() -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
            _, view, sources, _, history = self._untrimmed_entry(summary=True)
            return view, sources, history

        with repo.command_cache():
            return board_item_time.report(self.top, query, load_summary=load_summary)

    def cto_report(self, last: int) -> dict[str, Any]:
        key, view, _, authors, history = self._untrimmed_entry(summary=True)
        cache_key = (key, last)
        with self.lock:
            cached = self.cto_cache.get(cache_key)
            if cached is not None:
                return cached
            with repo.command_cache():
                report = board_cto.summary(self.top, view, last=last, history=history, row_authors=authors)
            if any(k[0] != key for k in self.cto_cache):
                self.cto_cache.clear()
            self.cto_cache[cache_key] = report
            return report

    def plan(self, key: str) -> str:
        with self.lock, repo.command_cache():
            return story._plan(self.top, key)

    def keep_fetching(self) -> None:
        """At most once a minute: the remote's refs, then GitHub's facts with them."""
        while True:
            time.sleep(FETCH_WAIT)
            with self.done:
                if not self.viewers:
                    continue
            # Not repo.run: its command cache belongs to the rebuild running now.
            repo.fetch_tags(cwd=self.top, prune=True, execute=lambda *args, **kw: subprocess.run(
                args, stdin=subprocess.DEVNULL, capture_output=True, text=True, **kw))
            with self.done:
                if self.viewers:  # a fetch already in progress can finish after the last page closes
                    self.forced = True
                    self.wanted.set()


def handler(snapshots: Snapshots, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            pass  # request lines carry the token; the terminal never shows them

        def send(self, status: int, kind: str, body: bytes, **headers: str) -> None:
            self.send_response(status)
            for name, value in {"Content-Type": kind, "Content-Length": str(len(body)),
                                "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                # The token is in the address; a followed link must never carry it.
                                "Referrer-Policy": "no-referrer", **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def say(self, status: int, message: str) -> None:
            self.send(status, "application/json", json.dumps({"error": message}).encode("utf-8"))

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if not hmac.compare_digest(query.get("token", [""])[0].encode(), token.encode()):
                self.send(403, "text/plain; charset=utf-8", DENIED.encode("utf-8"))
                return
            try:
                self.route(url.path, query)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the page closed or reloaded
            except repo.Refused as refusal:
                self.say(500, why(refusal))
            except Exception as error:
                if error is not snapshots.failed:  # the builder has said that one
                    snapshots.say(error)
                self.say(500, UNREADABLE)

        def do_POST(self) -> None:
            url = urlsplit(self.path)
            if not hmac.compare_digest(parse_qs(url.query).get("token", [""])[0].encode(), token.encode()):
                self.send(403, "text/plain; charset=utf-8", DENIED.encode("utf-8"))
                return
            if url.path != "/assign":
                self.say(404, "The board has no page here.")
                return
            try:
                size = int(self.headers.get("Content-Length") or 0)
                asked = json.loads(self.rfile.read(size)) if 0 < size <= 4096 else None
            except ValueError:
                asked = None
            if not (isinstance(asked, dict) and isinstance(asked.get("key"), str) and isinstance(asked.get("login"), str)):
                self.say(400, "The board sent a request Forge cannot read. Reload the page and try again.")
                return
            try:
                answer = assign(snapshots.top, asked["key"], asked["login"].strip())
                self.send(200, "application/json", json.dumps(answer).encode("utf-8"))
            except (BrokenPipeError, ConnectionResetError):
                pass  # the page closed or reloaded

        def route(self, path: str, query: dict[str, list[str]]) -> None:
            if path == "/":  # the shell's own files carry the token too: every route checks it
                page = (APP / "shell.html").read_text(encoding="utf-8").replace("{{token}}", token).encode("utf-8")
                self.send(200, "text/html; charset=utf-8", page, **{"Content-Security-Policy": CSP})
            elif (asset := ASSET.fullmatch(path)) and (APP / path[1:]).is_file():
                self.send(200, KINDS[asset[2]], (APP / path[1:]).read_bytes())
            elif path == "/board.json":
                self.board(query)
            elif plan := PLAN.fullmatch(path):
                text = snapshots.plan(plan[1])
                if not text:
                    self.say(404, "This story has no plan yet.")
                else:
                    self.send(200, "text/plain; charset=utf-8", text.encode("utf-8"))
            elif path == "/events":
                self.events()
            else:
                self.say(404, "The board has no page here.")

        def board(self, query: dict[str, list[str]]) -> None:
            page = query.get("page", ["now"])[0]
            if page == "now":
                self.send(200, "application/json", snapshots.now()[1])
            elif page == "item-time":
                report = snapshots.item_time_report(query)
                self.send(400 if "error" in report else 200, "application/json", json.dumps(report).encode("utf-8"))
            elif page == "cto":
                raw_last = query.get("last", ["30"])[0]
                try:
                    last = int(raw_last)
                except ValueError:
                    last = 0
                if not 1 <= last <= 200:
                    self.say(400, "Choose a sample size between 1 and 200.")
                    return
                report = snapshots.cto_report(last)
                self.send(200, "application/json", json.dumps(report).encode("utf-8"))
            elif page in ("releases", "insights"):
                self.send(200, "application/json", json.dumps(snapshots.untrimmed(summary=True)).encode("utf-8"))
            elif page == "status":  # small: what a page whose events stream is down asks, not the whole board
                error = snapshots.failed
                body = {"version": snapshots.changed(), "reason": None if error is None else why(error)}
                self.send(200, "application/json", json.dumps(body).encode("utf-8"))
            elif page == "item":
                item = query.get("id", [""])[0]
                rows = [row for parent in snapshots.untrimmed()["items"] for row in (parent, *parent["children"])]
                found = next((row for row in rows if row["id"] == item), None)
                if found is None:
                    self.say(404, "No item by that name is on the board.")
                else:
                    self.send(200, "application/json", json.dumps({"item": found}).encode("utf-8"))
            else:
                self.say(404, "The board has no page by that name.")

        def events(self) -> None:
            """Says "changed" each time a new snapshot exists, and the page then reads /board.json. A failed
            rebuild makes no snapshot, so it says "failed" with the reason, and "recovered" when one works."""
            with snapshots.done:
                snapshots.viewers += 1
            try:
                self.stream()
            finally:
                with snapshots.done:
                    snapshots.viewers -= 1
                    if not snapshots.viewers:
                        snapshots.closed_at = time.monotonic()

        def stream(self) -> None:
            self.send_response(200)
            for name, value in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"),
                                ("X-Content-Type-Options", "nosniff")):
                self.send_header(name, value)
            self.end_headers()
            sent, quiet, told = snapshots.changed(), 0.0, None  # told: the failure's reason the page was last sent
            self.wfile.write(b"retry: 10000\n\n")
            self.wfile.flush()
            while True:
                # An events request sends no more input. Readability means the page
                # closed, so stop watching before asking for another rebuild.
                if select.select([self.connection], [], [], TICK)[0]:
                    return
                version, error = snapshots.changed(), snapshots.failed
                reason = None if error is None else why(error)
                quiet += TICK
                if version != sent or reason != told:  # a failure with another reason is told again
                    if version != sent:
                        self.wfile.write(f"event: changed\ndata: {version}\n\n".encode())
                    if reason != told:
                        self.wfile.write(b"event: recovered\ndata: ok\n\n" if reason is None
                                         else f"event: failed\ndata: {reason}\n\n".encode())
                    sent, told, quiet = version, reason, 0.0
                elif quiet >= 15:  # a comment line, so a closed page ends this thread
                    self.wfile.write(b": still here\n\n")
                    quiet = 0.0
                self.wfile.flush()

    return Handler


def why(error: Exception) -> str:
    """The one line a page shows for a read that failed: a refusal's own first line, else a pointer to the terminal."""
    return str(error).splitlines()[0] if isinstance(error, repo.Refused) else UNREADABLE


def serve(top: Path) -> int:
    print("Reading the work for the board…", flush=True)
    snapshots = Snapshots(top)
    threading.Thread(target=snapshots.keep_building, daemon=True).start()
    token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(snapshots, token))
    server.daemon_threads = True
    server.timeout = TICK
    url = f"http://127.0.0.1:{server.server_address[1]}/?token={token}"
    print(f"The board is live at {url}\nIt stops after 30 minutes with no page open, or when you press Ctrl-C.",
          flush=True)
    threading.Thread(target=snapshots.keep_fetching, daemon=True).start()
    if sys.stdout.isatty():  # ponytail: open it for a person at a terminal; never in a pipe or a test
        webbrowser.open(url)
    try:
        while True:
            server.handle_request()
            with snapshots.done:
                if not snapshots.viewers and time.monotonic() - snapshots.closed_at >= IDLE_WAIT:
                    print("The board stopped because no page was open for 30 minutes.", flush=True)
                    break
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    print("The board has stopped.")
    return 0


def board(args: Any) -> int:
    from forge import known_issues

    top = repo.root()
    with repo.command_cache(snapshot=True):
        repo.forge_dir(top)
        repo.default_branch(top)
        def local_history():
            from forge import backfill, time_records
            _event_history(top)
            for pr in backfill.people(top):
                time_records.view_body(pr.get("body") or "")
            reads[1].result()
            known_issues.inventory(top)
        with ThreadPoolExecutor(max_workers=4) as pool:
            if args.json:
                reads = pool.submit(_machine_prs, top), pool.submit(board_facts.prs, top)
                local = pool.submit(local_history)
            if (args.json or args.out) and repo.fetch_tags(cwd=top, prune=True).returncode:
                print("Could not refresh work from GitHub; showing the local git records.", file=sys.stderr)
            if args.json:
                view = machine_board(top, reads=reads)
                local.result()
                print(json.dumps(view))
                return 0
    if not args.out:
        return serve(top)
    out = Path(args.out)  # every item, finished ones included: what the live page's other pages read
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(json.dumps(machine_board(top, trim=False)).encode("utf-8"))  # same bytes on Windows
    print(f"Wrote the board to {out}")
    return 0


machine_board = board_item_time.machine_board
