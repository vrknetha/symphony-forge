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

from forge import repo
import copy
import functools
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from forge import __version__
from forge.workflows import approval, board_facts, board_graph, codex, item_time, lane_state as machine, native, plan_scope, review_cause, status_facts, story, task
from forge.workflows.board import (
    STATE, STATUS, _checks, _day, _display_names, _event_history, _machine_history, _machine_prs,
    _read, _read_rounds, _rollup, _stage_seconds, _starters, _step, _steps, _when, active_runs, repo_root,
)
from forge.workflows import board, board_item_time

PLAN = re.compile(r"/plan/([A-Z][A-Z0-9-]*)")
APP = Path(__file__).resolve().parent.parent / "board_app"
ASSET = re.compile(r"/([a-z-]+)\.(js|css)")
KINDS = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8"}
# Nothing on the page loads from or talks to another origin, and nothing inline runs.
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Files under Forge's folder the board never reads: the derivation's own writes, which would rebuild
# forever, and test runs' per-test results, which the test lane rewrites all the time.
WRITTEN = re.compile(r"(-cache\.json|^test-results-.*\.txt|prs-week-[\d-]+\.json|viewer-login\.json|known-issues\.json|board-snapshot\.json|"
                     r"\.guard|\.tmp|\.new)$")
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


class Snapshots:
    """The last Now snapshot and the untrimmed views, rebuilt only when their inputs change."""

    def __init__(self, top: Path):
        self.top = top
        self.common = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top))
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
        self.pages: dict[bool, tuple[str, dict[str, Any]]] = {}  # summary and item views by refs fingerprint
        try:  # the last run's snapshot and rows, so a restart shows the board at once and rebuilds warm
            saved = json.loads(self.saved.read_text(encoding="utf-8"))
            if saved["forge"] == __version__:
                self.cache["rows"], self.inputs = saved["rows"], tuple(saved["inputs"])
                self.publish(saved["view"])
        except (OSError, ValueError, KeyError, TypeError):
            pass  # no saved board, or one from another Forge: the first request waits for a build

    def watched(self) -> tuple[str, str]:
        """Two digests: git's refs and worktree HEADs, then everything else the board reads."""
        refs, rest = hashlib.sha1(), hashlib.sha1()
        files = [(refs, self.common / "packed-refs"), (refs, self.common / "HEAD"), (refs, self.common / "config")]
        files += [(refs, head) for head in (self.common / "worktrees").glob("*/HEAD")]
        for digest, base in ((refs, self.common / "refs"), (rest, self.common / "forge")):
            for folder, _, names in os.walk(base):
                files += [(digest, Path(folder, name)) for name in names if not WRITTEN.search(name)]
        for digest, path in sorted(files, key=lambda pair: str(pair[1])):
            try:
                found = path.stat()
            except OSError:  # removed while we looked: the next check sees it gone
                continue
            digest.update(f"{path}\0{found.st_mtime_ns}\0{found.st_size}\n".encode())
        rest.update(json.dumps(self.local_files()).encode())
        lanes = machine._repos_file().parent / "agent-runs.json"  # rewritten on every read, so by content
        rest.update(lanes.read_bytes() if lanes.is_file() else b"[]")  # the first read writes "[]"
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
        self.body = json.dumps(view).encode("utf-8")
        self.updating = json.dumps({**view, "snapshot": {**view["snapshot"], "updating": True}}).encode("utf-8")

    def keep_building(self) -> None:
        """Rebuilds whenever a request saw changed inputs or the minute's fetch asked for one."""
        while True:
            self.wanted.wait()
            self.wanted.clear()
            started, seen, failed = time.monotonic(), self.watched(), None
            try:
                if self.forced or seen != self.inputs:
                    self.forced = False
                    self.build(seen)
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

    def build(self, seen: tuple[str, str]) -> None:
        with self.lock:
            with repo.command_cache():
                self.cache.update(rebuilt=[], local=self.local_files())
                view = machine_board(self.top, cache=self.cache)
            view["snapshot"] = {"version": self.version + 1, "rows_rebuilt": self.cache["rebuilt"]}
            rows = json.dumps({"forge": __version__, "inputs": seen, "rows": self.cache["rows"], "view": view})
        with self.done:
            self.publish(view)
            self.inputs = seen
        with contextlib.suppress(OSError):  # a failed write only costs the next start its head start
            spare = self.saved.with_name(self.saved.name + ".tmp")
            spare.write_text(rows, encoding="utf-8")
            os.replace(spare, self.saved)

    def untrimmed(self, *, summary: bool = False) -> dict[str, Any]:
        """Every item, finished ones included, cached until a ref changes."""
        refs = self.watched()[0]
        with self.lock:
            current = self.pages.get(summary)
            if current is None or current[0] != refs:
                with repo.command_cache():
                    current = refs, machine_board(self.top, trim=False, summary=summary,
                                                        cache=None if summary else self.cache)
                    self.pages[summary] = current
            return current[1]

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
                with snapshots.lock, repo.command_cache():
                    report = board_item_time.report(snapshots.top, query, machine_board_fn=machine_board)
                self.send(400 if "error" in report else 200, "application/json", json.dumps(report).encode("utf-8"))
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


COMMANDS = [{
    "words": "board", "run": "board", "changes_state": False,
    "help": "Open the live board page on this computer",
    "args": [(('--json',), {"action": "store_true", "help": "Print the machine view"}),
             (('--out',), {"metavar": "PATH", "help": "write every item's facts here as JSON instead"})],
    "position": 60,
    "listing": "| `forge board` | Opens the live board page on this computer; stops after 30 minutes with no page open or Ctrl-C (`--out <path>` writes every item's facts as JSON instead) |",
}]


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


def machine_board(top: Path, history: Item | None = None, trim: bool = True, cache: Item | None = None,
                  reads: tuple[Any, Any] | None = None, *, summary: bool = False,
                  time_sources: dict[str, tuple[Item, str, str]] | None = None) -> Item:
    """Stories and fixes, with tasks one level down. No invented run times or occurrence ids.
    `trim` leaves out work finished more than seven days ago; the page keeps it. With the live page's
    `cache`, only rows whose inputs changed are derived again, listed in `cache["rebuilt"]`."""
    from forge import workqueue
    from forge.workflows import backfill, escapes, intake, known_issues, nextstep, releases, time_records
    snapshot = _when(repo.now())
    lanes = item_time.live_lanes(top)
    repo.forge_dir(top)
    repo.default_branch(top)
    trees = story.worktrees(top)
    configuration = functools.cache(lambda path: nextstep._report_config(path, {}))
    # Fetch independent GitHub views while local Git supplies the state snapshot.
    with ThreadPoolExecutor(max_workers=4) as pool:
        checks_read, github_read = reads or (pool.submit(_machine_prs, top), pool.submit(board_facts.prs, top))
        viewer_read = pool.submit(board_facts._cached, top, "viewer-login", lambda _: task.github_login(top), stale=True)
        dates_read = (pool.submit(releases.dates, top) if any(
            releases.VERSION.fullmatch(tag) for tag in repo.git("tag", "--list", cwd=top).splitlines()) else None)
        authors_read = pool.submit(_starters, top)
        history = history if history is not None else _machine_history(top)
        prs, github = checks_read.result(), github_read.result()
        viewer = viewer_read.result()
        if dates_read is not None:
            dates_read.result()
        authors_read.result()
    if not trim:
        history = {**history, "expired": set()}
    landed = history["landed"]
    best: dict[str, tuple[Item, Path | str]] = {}
    step_counts = history["step_counts"]
    merged = set()
    for rel, state, where in history["copies"]:
        if where == landed:
            merged.add(rel)
        if (rel not in best or step_counts[id(state)] > step_counts[id(best[rel][0])] or
                step_counts[id(state)] == step_counts[id(best[rel][0])] and where == trees.get(state.get("branch"))):
            best[rel] = state, where
    by_branch = {p.get("headRefName"): p for p in prs}
    # Older open PRs keep their number, but deliberately have unknown checks.
    people_prs = board_facts.prs(top, people=True)
    past_people = backfill.people(top)
    by_branch = {**{pr["headRefName"]: pr for pr in past_people}, **by_branch}
    people_branches = {}
    for pr in [*past_people, *(people_prs or {}).get("open", []), *board_facts.merged_prs(people_prs)]:
        if isinstance(branch := pr.get("headRefName"), str):
            previous = people_branches.get(branch, {})
            people_branches[branch] = {**pr, **{
                field: pr.get(field) or previous.get(field) for field in ("author", "mergedBy")}}
    names = {("email", email): name for email, name in _display_names(top).items()}
    for pr in sorted([*people_branches.values(), *past_people],
                     key=lambda pr: pr.get("mergedAt") or "", reverse=True):
        for actor in (pr.get("author"), pr.get("mergedBy")):
            if actor and actor.get("name"):
                board_facts.person(actor, names=names)
        actors = time_records.view_body(pr.get("body") or "")
        for field in ("started_by", "approved_by"):
            board_facts.person(actors, field=field, names=names)
    for pr in github.get("open", []) if github is not None else board_facts.cached_open_prs(top):
        if isinstance(pr.get("headRefName"), str):
            by_branch[pr["headRefName"]] = {**by_branch.get(pr["headRefName"], {}), **pr}
    finished_prs = board_facts.merged_prs(github)
    remembered = {branch for branch, pr in people_branches.items() if pr.get("author") or pr.get("mergedBy")}
    merged_prs = {pr["headRefName"] for pr in finished_prs}
    # The upgrade's six-week history is visible immediately, including older finished rows.
    history = {**history, "expired": history["expired"] - {
        rel for rel, (state, _) in best.items()
        if state.get("branch") in remembered | merged_prs}}
    by_branch.update({p["headRefName"]: p for p in finished_prs})
    merged_details = {p["headRefName"]: p for p in finished_prs}
    # Rows and counts must read the same published drop or restore, even with a stale worktree.
    for rel, (state, where) in list(best.items()):
        if fix := STATE.fullmatch(rel)["fix"]:
            if rel not in merged and state.get("branch") not in merged_prs:
                state = nextstep.at_ref(top, fix, state, by_branch.get(state.get("branch")))
            best[rel] = state, where
    story_states = intake.board_story_states(top, history)
    best.update(story_states)
    dropped = {STATE.fullmatch(rel)["key"] for rel, (state, _) in story_states.items() if state.get("status") == "dropped"}
    promoted = {state["from_fix"] for state, _ in best.values() if state.get("from_fix")}
    best = {rel: pair for rel, pair in best.items()
            if pair[0].get("status") != "dropped" and STATE.fullmatch(rel)["fix"] not in promoted
            and STATE.fullmatch(rel)["key"] not in dropped}
    readiness: dict[str, Item] = {}
    person_waits: dict[str, list[Item]] = {}  # each part's and fix's waits on a person, for Needs you
    roadmap = {s["key"]: s for s in repo.roadmap(top) if s.get("status") != "superseded" and s["key"] not in dropped}
    completed = {key: state for key, state in history["stories"].items() if state.get("status") == "done"}
    completed.update({key: state for key, state in roadmap.items() if state.get("status") == "done"})
    completed.update({STATE.fullmatch(rel)["key"]: state for rel, (state, _) in best.items()
                      if rel.endswith("/story.json") and state.get("status") == "done"})
    recorded, by_item = _event_history(top)
    story_event_dates: dict[str, list[Any]] = {}
    for event in recorded:
        key, separator, _ = str(event.get("item", "")).partition("/")
        if separator:
            story_event_dates.setdefault(key, []).append(event.get("at"))
    timings = time_records.read(top, "timings")

    refs = [line.split("\0") for line in repo.git(
        "for-each-ref", "--format=%(refname:short)%00%(committerdate:iso-strict)%00%(objectname)"
        "%00%(objecttype)%00%(taggerdate:iso-strict)%00%(refname)",
        "refs/heads", "refs/remotes/origin", "refs/tags", cwd=top).splitlines()]
    tag_refs = [(ref.removeprefix("refs/tags/"), kind, at) for _, _, _, kind, at, ref in refs
                if ref.startswith("refs/tags/")]
    refs = [(name, date, tip) for name, date, tip, _, _, ref in refs if not ref.startswith("refs/tags/")]
    branch_dates = {name: date for name, date, _ in refs}
    tips = {name: tip for name, _, tip in refs}
    timing_dates: dict[str, list[str]] = {}
    timings_by_item: dict[Any, list[Item]] = {}
    for timing in timings:
        timings_by_item.setdefault(timing.get("item"), []).append(timing)
        start = _when(timing.get("start"))
        if start:
            end = start + timedelta(seconds=timing.get("seconds") or 0)
            timing_dates.setdefault(timing.get("item"), []).append(end.isoformat())

    owners = {}

    @functools.cache
    def story_read(key: str) -> tuple[str, Item]:
        """A story's plan read and task rows: the same for the story and each of its parts."""
        where = landed if key in completed else story.plan_ref(top, key, history)  # finished: the landed plan
        if where == f"story/{key}":
            where = trees.get(where) or where
        notes = _read(top, where, f"plans/{key}.read.md", history)
        plan = story._plan(top, key, landed if key in completed else None, history)
        owners[key] = task.owner(plan)
        assignments = task.rows(task.sections(plan))
        if not story._record(notes)[0]:
            return "none", assignments
        text = _read(top, where, f"plans/{key}.md", history)
        digest = repo.blob_hash(text)
        try:
            story.gate(key, f"plans/{key}.md", notes, digest, text, top)
            return "passed", assignments
        except repo.Refused:
            return "blocked", assignments

    forge_files = repo.forge_dir(top)
    people = "" if cache is None else repo.blob_hash(json.dumps(sorted(map(str, names.items()))))  # in every row
    files = [] if cache is None else [  # Forge's per-item records: locks, turn logs, approvals
        (path.relative_to(forge_files).as_posix(), path.stat().st_mtime_ns)
        for path in forge_files.rglob("*") if path.is_file()]
    docs = {} if cache is None else {name: repo.blob_hash(text) for name, text in history.get("docs", {}).items()}
    local = [] if cache is None else [entry for entry in cache.get("local", [])  # records and plans on disk
                                      if entry[1] not in ("forge.toml", "plans/roadmap.json")]
    starters = {} if cache is None else _starters(top)

    def row(item: str, kind: str, title: str, state: Item, where: Path | str) -> Item:
        own = item.split("/")[0]
        observed = readiness.get(own, {}).get("dependency_events", {}).get(item)
        if cache is None:
            return derive(item, kind, title, state, where, observed)
        # ponytail: substring matches can rebuild extra rows (SHOP-1 in SHOP-10).
        # Include readiness observations because a different story can release this part.
        inputs = json.dumps([
            observed,
            # A story's next step reads the default branch, so a story row also rebuilds when it moves.
            item, kind, title, state, str(where), tips.get(str(where)) if where != landed else None,
            tips.get(landed) if kind == "story" else None, [entry for entry in local if own in entry[0] + entry[1]],
            [(name, blob) for name, blob in docs.items() if own in name],
            completed.get(own), starters.get(repo.state_path(item)), people,
            [(branch, pr) for branch, pr in people_branches.items() if own in branch],
            [(ref, tip) for ref, tip in tips.items() if own in ref],
            [(branch, pr) for branch, pr in by_branch.items() if own in str(branch)],
            sorted(rel for rel in merged if own in rel), [(rel, at) for rel, at in history["dates"].items() if own in rel],
            [(rel, part) for rel, (part, _) in best.items() if own in rel],
            [(name, e) for name, e in by_item.items() if own in str(name)],
            [(name, t) for name, t in timings_by_item.items() if own in str(name)],
            [f for f in files if own in f[0]], [lane for lane in lanes.values() if own in str(lane.get("item"))]], sort_keys=True, default=str)
        kept, inputs = cache["rows"].get(item), repo.blob_hash(inputs)
        if kept and kept[0] == inputs:
            made, ready, waits, owner = copy.deepcopy(kept[1])
            if owner is not None:  # the story's owner, which its unstarted parts read after the rows
                owners.setdefault(own, owner)
            if facts := made.get("accounting_facts"):
                made.update(item_time.account(top, item, *facts[:3], now=snapshot, ended_at=None,
                                              summary=facts[3], dependency_phase=item_time.dependency_phase(item, readiness)))
            if made["idle_since"] and (now := _when(repo.now())) and _when(made["idle_since"]):
                made["idle_seconds"] = max(0, (now - _when(made["idle_since"])).total_seconds())
                made["stalled"] = made["idle_seconds"] > 86400
        else:
            made = derive(item, kind, title, state, where, observed)
            ready, waits = readiness.get(item), person_waits.get(item)
            cache["rebuilt"].append(item)
            running = made["worker"] or made["tests"] or made["activity"]["status"] == "running"
            kept = [made, ready, waits, owners.get(own)]
            cache["rows"][item] = None if running else (inputs, copy.deepcopy(kept))
        if ready is not None:
            readiness[item] = ready
        if waits is not None:
            person_waits[item] = waits
        return made

    def derive(item: str, kind: str, title: str, state: Item, where: Path | str, observed: list[Item] | None) -> Item:
        if kind == "story" and item in completed:
            state = {**state, **completed[item], "status": "done"}
        elif kind == "task" and item.split("/")[0] in completed:
            state = {**state, "status": "merged"}
        if kind != "story" and repo.state_path(item) in merged:
            state = {**state, "status": "merged"}
        branch = state.get("branch") or (f"task/{item.replace('/', '-')}" if kind == "task"
                                         else f"{kind}/{item}")
        if kind != "story" and branch in merged_prs:
            state = {**state, "status": "merged"}
        tree = trees.get(branch)
        pr = by_branch.get(branch)
        state = nextstep.at_ref(top, item, state, pr) if kind != "story" else state
        finished = state.get("status") in ("done", "merged")
        finished_at = (merged_details.get(branch, {}).get("mergedAt") or state.get("finished")
                       or (history["dates"].get(repo.state_path(item)) if finished and kind != "story" else None)
                       or item_time.finished_event(by_item.get(item, [])))
        if time_sources is not None:
            time_sources[item] = state, branch, (pr or {}).get("body") or ""
        read_key = item.split("/")[0] if kind != "fix" else None
        plan_read, assignments = story_read(read_key) if read_key else ("none", {})
        owner = (task.developer(assignments.get(item.split("/")[-1], {})) if kind == "task" else None) or owners.get(read_key)
        if summary and finished:
            blocked = nextstep.review.blocking(state.get("review") or {})
            return {"id": item, "kind": kind, "title": title, "stage": state["status"], "children": [],
                    "owner": owner, "developer_login": board_facts.person(owner, names=names)["login"],
                    "merged_at": finished_at, "waits_on": None, "activity": {"status": "idle"},
                    "gates": {"plan_read": {"status": plan_read}, "ci": {"status": "none"},
                              "review": {"status": "blocked" if blocked else "none"}}}
        cfg = configuration(tree or top)
        checks, events, failures = _checks(pr, cfg["checks"])
        plan_text = ""
        if state.get("status") == "done" or (state.get("status") == "merged" and not tree):
            lines = [f"{title} is finished."]
        elif not state and kind == "story":
            lines = [f"{title} needs a story doc.", f'Next: forge story new {item} {json.dumps(title)}']
        else:
            try:
                if kind == "story":
                    plan_text = _read(top, tree or where, f"plans/{item}.md", history)
                if kind == "story" and item in history.get("story advice", {}):
                    lines, readiness[item] = history["story advice"][item]
                else:
                    lines = (nextstep._item(item, title, state, top, tree, by_branch, {}) if kind != "story"
                             else nextstep._story(top, item, tree, plan_text,
                                                  title, trees, merged_prs, by_branch, {}, history,
                                                  readiness.setdefault(item, {}))[0])
            except (repo.Refused, subprocess.CalledProcessError):
                lines = [f"Couldn't check the next step for {title}; check the connection, then run forge next."]
        review = state.get("review") or {}
        dismissed = {d.get("finding") for d in review.get("dismissals", [])
                     if isinstance(d, dict)}
        findings = [{"title": f.get("title") or "Untitled finding", "priority": f.get("priority")} for n, f in
                    enumerate(review.get("findings", []), 1)
                    if isinstance(f, dict) and n not in dismissed]
        worker, activity = None, observed if observed is not None else by_item.get(item, [])
        if (not finished and not (kind == "story" and any(e.get("kind") == "read" for e in activity))
                and native.lock_alive(codex._item_file(
                    top, item, ".lock", "Grill" if kind == "story" else "Build")) is not False):
            family = state.get("worker")
            role = "grill" if kind == "story" else "build" if kind == "task" else "lite"
            if family == "codex" and kind != "story":
                turns = codex._item_file(top, item, ".log", "Build")
                for line in turns.read_text(encoding="utf-8").splitlines() if turns.is_file() else []:
                    try:
                        turn = json.loads(line)
                        if isinstance(turn, dict) and turn.get("kind") in ("Build", "Fix", "Lite"):
                            role = turn["kind"].lower()
                    except ValueError:
                        continue
            try:
                models = ({} if family not in ("codex", "claude") else
                          repo.models(cfg, role, family) if kind == "story" else
                          repo.worker_models(cfg, role, family))
                if kind == "task":
                    key, tid = item.split("/")
                    spec = task.rows(task.sections(_read(top, where, f"plans/{key}.md"))).get(tid) or {}
                    if family in ("codex", "claude") and repo.user_facing(cfg, spec):
                        models = repo.design_models(cfg, family)
                elif (family in ("codex", "claude") and kind == "fix"
                      and state.get("allow_large") == "Prototype before sign-off"
                      and repo.is_prototype(tree or top, cfg)):
                    models = repo.design_models(cfg, family)
                model = models.get("model")
            except repo.Refused:
                model = None
            worker = {"kind": "read" if kind == "story" else "build", "model": model,
                      "started_at": None}
        active = [] if finished else active_runs(top, item, activity, state.get("round") if kind != "story" else None)
        agents = [e for e in active if e.get("kind") in ("work", "worker", "read", "review")
                  and (kind == "story" or "round" not in state or e.get("round") == state["round"])]
        if agents:
            agent = agents[-1]
            worker = {"kind": {"work": "build", "worker": "build"}.get(agent["kind"], agent["kind"]),
                      "tool": agent.get("family"), "model": agent.get("model"),
                      "effort": agent.get("effort"), "round": agent.get("round"),
                      "started_at": agent.get("at"),
                      "step": next((e.get("step") for e in reversed(activity)
                                    if e.get("run_id") == agent["id"] and e.get("step")), None)}
            for key in ("model", "effort"):
                worker[key] = next((e[key] for e in reversed(activity)
                                    if e.get("run_id") == agent["id"] and key in e), worker[key])
        now = snapshot
        elapsed = lambda at: max(0, (now - _when(at)).total_seconds()) if now and _when(at) else None
        if worker:
            worker["elapsed"] = elapsed(worker.get("started_at"))
        dates = ([] if active or worker or finished else
                 [e.get("at") for e in activity] + [s.get("at") for s in _steps(state)]
                 + timing_dates.get(item, [])
                 + [branch_dates.get(branch), branch_dates.get("origin/" + branch)])
        if kind == "story" and not (active or worker or finished):
            dates.extend(story_event_dates.get(item, []))
            prefix = f".factory/stories/{item}/tasks/"
            dates.extend(s.get("at") for rel, (part, _) in best.items() if rel.startswith(prefix)
                         for s in _steps(part))
            dates.extend(at for rel, at in history["dates"].items() if rel.startswith(prefix))
            part_branches = {f"task/{item}-{tid.strip('` ')}" for tid in task.rows(task.sections(plan_text))}
            part_branches.update(part.get("branch") or f"task/{item}-{STATE.fullmatch(rel)['task']}"
                                 for rel, (part, _) in best.items() if rel.startswith(prefix))
            dates.extend(merged_details.get(branch, {}).get("mergedAt") for branch in part_branches)
            dates.extend(at for part, times in timing_dates.items() if str(part).startswith(item + "/")
                         for at in times)
            dates.extend(branch_dates.get(ref) for branch in part_branches
                         for ref in (branch, "origin/" + branch))
        idle_since = (max((at for at in dates if _when(at)), key=_when, default=None)
                      or history["dates"].get(repo.state_path(item))) if not active and not worker and not finished else None
        test_runs = [e for e in active if e.get("kind") == "test"]
        tests = None
        if test_runs:
            current = test_runs[-1]
            tests = {"started_at": current.get("at"), "elapsed": elapsed(current.get("at"))}
            tests.update(next(({k: e[k] for k in ("done", "total") if e.get(k) is not None}
                               for e in reversed(activity) if e.get("run_id") == current["id"]
                               and e.get("event") == "progress"), {}))
        item_timings = timings_by_item.get(item, [])
        round_number = (worker.get("round") if worker and worker.get("round") is not None else
                        state.get("round", (activity or item_timings or [{}])[-1].get("round")))
        stages = []
        for name, step, kinds in (("Build", "worker round", ("work", "worker")),
                                  ("Tests", "test run", ("test",)), ("Review", "review", ("review",)),
                                  ("CI", "CI wait", ("ci",)), ("Merge", "merge", ())):
            records = [r for r in item_timings if round_number is not None
                       and r.get("round") == round_number and r.get("step") == step]
            live = [e for e in active if e.get("round") == round_number and e.get("kind") in kinds]
            outcome = records[-1].get("outcome") if records else None
            status = {"completed": "pass", "clean": "pass", "passed": "pass",
                      "failed": "fail", "blocked": "fail"}.get(outcome, outcome)
            end = (_when(records[-1].get("start")) if records else None)
            if end is not None and records[-1].get("seconds") is not None:
                end += timedelta(seconds=records[-1]["seconds"])
            else:
                end = None
            stages.append({"name": name, "status": status,
                           "started_at": records[0].get("start") if records else None,
                           "ended_at": end.isoformat() if end else None,
                           "seconds": sum(r.get("seconds") or 0 for r in records)
                           if any(r.get("seconds") is not None for r in records) else None})
            if live:
                stages[-1].update(status="running", started_at=live[0].get("at"), ended_at=None)
                stages[-1]["elapsed"] = elapsed(live[0].get("at"))
        # The initial close has no worker turn yet (stored as zero); people count from one.
        if round_number is not None:
            round_number = max(1, round_number)
        if worker and worker.get("round") is not None:
            worker["round"] = max(1, worker["round"])
        stage, receipt = (nextstep._item_readiness(item, state, top, checks, runs=active, pr=pr)
                          if kind != "story" and not finished else (state.get("status"), {}))
        if kind == "story" and not finished:
            stage = readiness.get(item, {}).get("stage", "planning")
        if worker and not finished:
            stage = ("planning" if kind == "story" else
                     "reviewing" if worker["kind"] == "review" else "working")
            if kind != "story":
                lines = nextstep._item(item, title, {**state, "status": stage}, top, tree, by_branch, {})
            else:
                lines = [f"A reader is reading {title}.", "Next: wait for the reader to finish"]
        stage = stage or "unknown"
        pending = (codex.record(top, item).get("question_id")
                   if any(e.get("event") == "worker question" for e in activity) else None)
        latest_review = next((e for e in reversed(activity) if e.get("event") == "review result"), {})
        for event in activity:
            event_kind = event.get("event")
            if event_kind == "run end":
                if event.get("kind") in ("ci", "forge"):
                    continue
                occurrence_kind, message = "run_finished", f"{event.get('kind', 'Run').capitalize()} finished"
            elif event_kind == "worker question" and event.get("id") == pending:
                occurrence_kind, message = "worker_question", event.get("question")
            elif (event_kind == "review result" and event == latest_review
                  and (event.get("outcome") == "failed" or findings)):
                occurrence_kind, message = "review_findings", "Review found problems" if findings else "Review failed"
            else:
                continue
            events.append({"id": event["id"], "kind": occurrence_kind, "title": message})
        if kind != "story" and stage == "ready" and (identity := review.get("id")):
            events.append({"id": identity + ":" + receipt["commit"], "kind": "ready_to_merge",
                           "title": "Ready to merge"})
        doc = (tree / "plans" / f"{item}.md" if kind == "story" and stage != "done" and tree
               and approval.waiting_digest(item, tree) else None)
        ci = {"status": {"pass": "green", "fail": "red", "running": "running"}.get(checks, "none")}
        if checks == "running":
            starts = [c.get("startedAt") for c in _rollup(pr or {}) if _when(c.get("startedAt")) and board_facts.busy(c)]
            ci["elapsed"] = elapsed(min(starts, key=_when)) if starts else None
        if checks == "fail" and any(board_facts.busy(c) for c in _rollup(pr or {})):
            ci["running"] = True  # a failed job beside a running one: the checks are not settled
        elif checks == "unknown" and any(e.get("kind") == "ci" for e in active):
            ci = {"status": "running", "elapsed": elapsed(next(e["at"] for e in active if e.get("kind") == "ci"))}
        status = ({"done": "Finished", "merged": "Finished", "planning": "Planning",
                   "waiting for approval": "Waiting for approval", "approved": "Approved",
                   "checks failed": "Checks failed"}.get(stage) or STATUS.get(stage, "Not started yet"))
        if finished and _when(finished_at):
            status += " on " + _day(_when(finished_at))
        if worker:
            status = {"build": "Worker", "read": "Plan read", "review": "Review"}.get(worker["kind"], "Worker") + " running"
            if worker.get("elapsed") is not None:
                status += " for " + time_records.plain(worker["elapsed"])
        elif tests:
            status = "Tests running"
            if tests.get("elapsed") is not None:
                status += " for " + time_records.plain(tests["elapsed"])
        idle_seconds = elapsed(idle_since)
        developer = board_facts.person(owner, names=names)
        people_pr = people_branches.get(branch) or pr or {}
        recorded_people = time_records.view_body(people_pr.get("body") or "")
        author = people_pr.get("author") or {}
        starter_name = None
        if author.get("login") and not author.get("name"):
            starter_name = (board_facts.person(recorded_people, field="started_by")["name"]
                            or _starters(top).get(repo.state_path(item)))
        starter = board_facts.person(author, starter_name, names=names)
        if not starter["name"]:
            starter = board_facts.person(recorded_people, field="started_by", names=names)
            if not starter["name"]:
                starter = board_facts.person(name=_starters(top).get(repo.state_path(item)))
        approver = board_facts.person(recorded_people, field="approved_by", names=names)
        if not approver["name"] and read_key:
            approver = board_facts.person(approval.author(top, read_key), names=names)
        data = time_records.combined(top, item, state, (pr or {}).get("body") or "",
            events=activity, timings=item_timings, ended_at=finished_at if finished else None, snapshot=snapshot,
            dependency_phase=item_time.dependency_phase(item, readiness))
        return {"id": item, "kind": kind, "title": title, "stage": stage, "status": status,
                "started_by": starter["name"], "started_by_login": starter["login"],
                "approved_by": approver["name"], "approved_by_login": approver["login"],
                "developer": developer["name"], "developer_login": developer["login"],
                "owner": owner,
                "outcome": " ".join(str(state.get("outcome") or "").split()) or None if kind == "story" else None,
                "took": [("Checks" if s["name"] == "CI" else s["name"]) + ": "
                         + time_records.plain(_stage_seconds(s)) for s in stages
                         if _stage_seconds(s) is not None],
                "activity": {"status": "running", "action": active[-1].get("kind")} if active else
                            {"status": "running", "action": worker["kind"]} if worker else {"status": "idle"},
                "idle_since": idle_since, "idle_seconds": idle_seconds,
                "waits_on": lines[0] if not finished and not active and not worker and lines else None,
                "needs_person": not finished and bool(person_waits.setdefault(item, nextstep.person_waits(
                    top, item, state, stage, pr, readiness.get(item, {}).get("blocker")))),
                "stalled": bool(idle_seconds is not None and idle_seconds > 86400),
                "gates": {"plan_read": {"status": plan_read},
                          "review": {"status": "running"} if any(e.get("kind") == "review" for e in active) else
                              {"status": "blocked", "count": len(findings)} if nextstep.review.blocking(review) else
                              {"status": "clean" if review else "none"}, "ci": ci},
                "tests": tests,
                "approval": {"doc": doc.resolve().as_posix()} if doc else None,
                "worker": worker, "pr": {"number": (pr or {}).get("number"), "url": (pr or {}).get("url"),
                       "checks": checks, "failures": failures, "checked_at": (pr or {}).get("checks_fetched_at")},
                "findings": {"count": len(findings), "titles": [f["title"] for f in findings], "items": findings,
                             "dismissed": len(dismissed & set(range(1, len(review.get("findings", [])) + 1)))}, "round": round_number,
                "merged_by": board_facts.person(people_pr["mergedBy"], names=names) if people_pr.get("mergedBy") else None,
                "merged_at": finished_at if finished else None,
                "accounting_facts": [data[k] for k in ("state", "events", "timings")] + [data.get("summary")]
                                    if cache is not None and not finished else None,
                **{k: v for k, v in data.items() if k in ("item_time", "accounted", "accounting_start") or
                   ((kind != "story" or data["source"] != "local")
                    and k not in ("events", "timings", "state", "ended_at", "seen", "known", "summary"))},
                "stages": stages, "occurrences": events, "next": board_facts.machine_next(lines),
                "children": []}

    items, children = {}, {}
    for rel, (state, where) in sorted(best.items(), key=lambda pair: bool(STATE.fullmatch(pair[0])["task"])):
        if rel in history["expired"]:
            continue
        match = STATE.fullmatch(rel)
        if match["fix"]:
            if state.get("kind") != "story-done":
                name = match["fix"]
                items[name] = row(name, "fix", state.get("why") or "A small fix", state, where)
        elif match["task"]:
            key, tid = match["key"], match["task"]
            plan_where = trees.get(f"story/{key}") or best.get(repo.state_path(key), ({}, where))[1]
            text = (_read(top, plan_where, f"plans/{key}.md", history)
                    if key in completed or story.plan_ref(top, key, history) == landed
                    else story._plan(top, key, history=history))
            title, position = board_facts.part_identity(top, key, tid, text, where, history)
            part = row(f"{key}/{tid}", "task", title, state, where)
            if part["stage"] == "merged" and position:
                part["part_position"] = position
            children.setdefault(key, []).append(part)
        else:
            key = match["key"]
            completion = history["stories"].get(key, {})
            if state.get("status") != "done" and completion.get("status") == "done":
                state = completion
            text = _read(top, trees.get(f"story/{key}", where), f"plans/{key}.md", history)
            title = state.get("title") or next((s.removeprefix("# ") for s in text.splitlines()
                                                if s.startswith("# ")), "A story with no title yet")
            items[key] = row(key, "story", title, state, where)
    for key, parts in children.items():
        if key not in items:
            items[key] = row(key, "story", next((s[2:] for s in _read(top, trees.get(f"story/{key}", landed), f"plans/{key}.md", history).splitlines() if s.startswith("# ")), "A story with missing state"), {}, landed)
        items[key]["children"] = parts
        running = next((part for part in parts if part["activity"]["status"] == "running"
                        or part["gates"]["ci"]["status"] == "running"), None)
        if running and items[key]["stage"] != "done":
            items[key].update(activity={"status": "running", "action": running["activity"].get("action", "ci")},
                              idle_since=None, idle_seconds=None, waits_on=None, stalled=False)
    for key, state in roadmap.items():
        if key not in items and repo.state_path(key) not in history["expired"]:
            items[key] = row(key, "story", state.get("title") or "A story with no title yet",
                             completed.get(key, {}), landed)
    for key, item in items.items():
        if item["kind"] != "story" or item["stage"] == "done":
            continue
        for tid, spec in task.rows(task.sections(story._plan(top, key, history=history))).items():
            timed = f"{key}/{tid}" in readiness.get(key, {}).get("dependency_events", {})
            if ((task.developer(spec) or owners.get(key) or timed) and repo.state_path(f"{key}/{tid}") not in history["expired"]
                    and not any(child["id"] == f"{key}/{tid}" for child in item["children"])):
                child = row(f"{key}/{tid}", "task", spec.get("Name") or tid, {}, landed)
                child.update(stage="unstarted", next=board_facts.machine_next(["Next: forge next"]))
                item["children"].append(child)
    older_parts: dict[str, list[Item]] = {}
    older = [(rel, state, match["key"], match["task"], state.get("branch") or f"task/{match['key']}-{match['task']}")
             for rel, (state, _) in best.items() if rel in history["expired"]
             and (match := STATE.fullmatch(rel))["task"] and match["key"] in items]
    # An unfinished story's parts merged before the weekly searches still bring their records.
    if needed := {branch for _, _, key, _, branch in older if branch not in by_branch and key not in completed}:
        by_branch.update({branch: pr for branch, pr in board_facts.merged_before_weeks(top, needed).items()
                          if branch not in by_branch})
    for rel, state, key, tid, branch in older:
        if rel in merged or branch in merged_prs or key in completed:
            state = {**state, "status": "merged"}
        older_parts.setdefault(key, []).append(time_records.combined(
            top, f"{key}/{tid}", state, by_branch.get(branch, {}).get("body") or "",
            events=by_item.get(f"{key}/{tid}", []), timings=timings_by_item.get(f"{key}/{tid}", []),
            ended_at=by_branch.get(branch, {}).get("mergedAt") or state.get("finished") or history["dates"].get(rel), snapshot=snapshot))
    notes_by_story = {key: _read(top, landed if key in completed else story.plan_ref(top, key, history),
                                 f"plans/{key}.read.md", history)
                      for key, current in items.items() if not summary and current["kind"] == "story"}
    past_notes = history["past notes"]  # read with every plan read, in the same one git process
    for key, notes in notes_by_story.items():
        current = items[key]
        current["read_rounds"] = _read_rounds(notes)
        read_rounds = board_facts.read_history(notes, past_notes)
        started = _step(best.get(repo.state_path(key), ({}, landed))[0], "start")
        # Union the story's own history with its parts so overlapping time is counted once.
        own = [current] if current.get("intervals") else []
        current.update(time_records.story([*own, *current["children"], *older_parts.get(key, [])], read_rounds,
                                          unfinished=current["stage"] != "done",
                                          started_at=started.isoformat() if started else None,
                                          finished_at=completed.get(key, {}).get("finished")))
        current["item_time"] = item_time.story_account(
            [current, *current["children"], *older_parts.get(key, [])], read_rounds,
            end=_when(current["merged_at"]) if current["stage"] == "done" else snapshot,
            approval_pending=readiness.get(key, {}).get("stage") == "waiting for approval")
    maps = []
    active_parts = {p["id"]: p for parts in children.values() for p in parts if p["stage"] != "unstarted"}
    for rel, (state, where) in best.items():
        match = STATE.fullmatch(rel)
        if not match["key"] or match["task"]:
            continue
        key = match["key"]
        text = (_read(top, trees.get(f"story/{key}", where), f"plans/{key}.md", history)
                if key in completed or story.plan_ref(top, key, history) == landed
                else story._plan(top, key, history=history))
        specs = task.rows(task.sections(text))
        parts = []
        for tid, spec in specs.items():
            tid = tid.strip("` ")
            item = f"{key}/{tid}"
            waits = task.waits_for(item, plan_scope.after_parts(top, key, spec, specs, history))
            current = active_parts.get(item, {})
            task_state = {} if key in completed else nextstep._task(top, key, tid, trees, merged_prs, history)
            waits = list(dict.fromkeys(waits + readiness.get(key, {}).get("waits", {}).get(tid, [])))
            status = ("Merged" if key in completed or task_state.get("status") == "merged" else
                      "Running" if current.get("activity", {}).get("status") == "running"
                      or current.get("worker") or current.get("tests")
                      or current.get("gates", {}).get("ci", {}).get("status") == "running" else
                      "Waiting" if current else readiness.get(key, {}).get("parts", {}).get(tid, "Not started"))
            parts.append({"id": item, "title": spec.get("Name") or "A part with no name yet",
                          "owner": task.developer(spec) or task.owner(text),
                          "status": readiness.get(key, {}).get("stacked", {}).get(tid, status), "waits_for": waits})
        phase = ("done" if key in completed else
                 readiness.get(key, {}).get("stage", "planning"))
        if items.get(key, {}).get("worker"):
            phase = "planning"
        if key in items and not items[key].get("worker") and phase in ("building", "ready to merge"):
            finished_parts = sum(p["status"] == "Merged" for p in parts)
            ready_parts = sum(active_parts.get(p["id"], {}).get("stage") == "ready" for p in parts)
            items[key]["status"] = ("Ready to merge" if phase == "ready to merge" else
                "Approved; no part has started yet" if not children.get(key) and not finished_parts else
                f"In progress: {finished_parts} of {len(parts)} parts finished"
                + (f", {ready_parts} ready to merge" if ready_parts else ""))
            items[key]["stage"] = phase
        maps.append({"id": key, "title": items.get(key, {}).get("title") or state.get("title")
                     or "A story with no title yet", "owner": task.owner(text),
                     "parts": parts, "stage": phase, "planned": bool(parts)})
    mapped = {m["id"] for m in maps}
    maps.extend({"id": s["key"], "title": s.get("title") or "A story with no title yet",
                 "owner": None,
                 "parts": [], "stage": "done" if s["key"] in completed else "needs a spec", "planned": False}
                for s in roadmap.values() if s["key"] not in mapped)
    order = list(roadmap)  # roadmap order; stories off the roadmap keep theirs, after it
    maps.sort(key=lambda entry: order.index(entry["id"]) if entry["id"] in roadmap else len(order))
    part_titles = {part["id"]: part["title"] for entry in maps for part in entry["parts"]}
    for parent in items.values():
        for item in [parent, *parent["children"]]:
            item.pop("accounted", None)
            item.pop("accounting_start", None)
            item.pop("accounting_facts", None)
            if item["waits_on"]:
                item["waits_on"] = re.sub(r"(?<![\w/-])[A-Z][A-Z0-9-]*/[A-Z0-9][A-Z0-9-]*(?![\w/-])",
                    lambda match: part_titles.get(match[0], "A part with no name yet"), item["waits_on"])
    for entry in maps:
        if entry["stage"] == "needs a spec" and not items[entry["id"]].get("worker"):
            items[entry["id"]].update(stage="needs a spec", status="Not started yet")
    team = board_facts.team(top, history, items, maps, best, completed, github, readiness, person_waits, names)
    fixes = [{"id": row["id"], "title": row["title"], "waits_for": [], "running": row["activity"]["status"] == "running"
              or bool(row.get("worker")) or row["gates"]["ci"]["status"] == "running",
              "started_on": next((on for on in [best.get(repo.state_path(row["id"]), ({}, None))[0].get("stacked_on")]
                                  if "/" in str(on)), None)}  # stacked on a story part, not on a fix
             for row in items.values() if row["kind"] == "fix" and row["stage"] not in ("merged", "done")]
    if fixes:
        maps.insert(0, {"id": "fixes", "kind": "fixes", "title": "Fixes", "parts": fixes, "planned": True})
    board_graph.place(maps)
    recent = [{"time": e.get("at"), "item": e.get("item"), "line": review_cause.event_line(e)}
              for e in recorded if e.get("kind") != "forge"
              and e.get("event") in ("run start", "run end", "review result", "worker question")][-20:]
    time_records.save_body_validation(top)
    return {"version": __version__, "repo_root": repo_root(top),
            **({} if summary else {"daily_start_to_merge": time_records.daily_median(list(items.values()), viewer=viewer)}),
            **releases.collect(top, history, maps, items, tag_refs),
            "known_issues": known_issues.collect(top, {
                "/".join(filter(None, (match["key"] or match["fix"], match["task"]))): (state, where)
                for rel, state, where in (
                    [(rel, state, where) for rel, (state, where) in best.items() if rel not in merged]
                    + [(rel, state, where) for rel, state, where in history["copies"] if where == landed])
                if (match := STATE.fullmatch(rel))}, landed),
            "viewer": viewer, "signoff": nextstep.signoff(top, configuration(top)),
            "items": list(items.values()),
            "queue": workqueue.rows(top, history, github, prs,
                                    any(entry["reason"] == "failed run" for entry in team["needs_you"])),
            "dependency_maps": maps, "team": team, "events": recent,
            "review_repeats": review_cause.summary(recorded, timings),
            "escapes": escapes.collect(top, history),
            "lanes": machine.view(read_only=True), "machine": machine.load()}
