"""The repos this machine has used with Forge, and its line of Forge agent runs."""
import argparse
import contextlib
import csv
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from subprocess import CalledProcessError, Popen
from typing import Any

from forge import __version__, repo
from forge.state.locks import _one_at_a_time

# The Forge work rounds one machine runs at once, whatever
# the repo, so several repos' agents can't run it out of memory.
_agent_entry: dict[str, Any] | None = None
_WAIT_REASONS = {
    True: "Other planned work waits on this item, so it goes before runs nothing waits on.",
    False: "Nothing waits on this item; runs other planned work waits on go first.",
}

COMMANDS = [{"words": "lanes", "run": "lanes", "changes_state": False,
    "help": "Show this release's machine-wide runs", "position": 60,
    "args": [(("--json",), {"action": "store_true"}),
             (("--box",), {"choices": ["setup", "off"], "help": "Set up or turn off your own Linux machine"}),
             (("--host",), {"metavar": "NAME"}), (("--yes",), {"action": "store_true"}),
             (("--runners",), {"choices": ["setup", "status", "off"],
                               "help": "Set up, check or turn off CI runners from the provider forge.toml's runners names"}),
             (("--aws",), {"nargs": "?", "const": "", "help": argparse.SUPPRESS}),  # retired: refused with its replacement
             (("--max-machines",), {"type": int, "metavar": "N"}),
             (("--budget",), {"type": int, "metavar": "USD"}),
             (("--email",), {"metavar": "ADDRESS"}),
             (("--region",), {"metavar": "NAME"})],
    "listing": "| `forge lanes --json` | Runs from every repo, with the host name for SSH runs, and items that wait for the person; `--box setup --host <name>` sets up your own Linux machine for supported rounds (see SSH setup), `--box off` turns it off; `--runners setup`, `--runners status` or `--runners off` manages the CI runners of the provider that forge.toml's `runners` names |"},
    {"words": "stop", "run": "stop", "changes_state": False,
    "help": "Stop a running or waiting run (only a person)", "position": 61,
    "args": [(("item",), {"nargs": "?"}), (("--repo",), {"metavar": "ROOT"}),
             (("--id",), {"dest": "entry_id", "metavar": "ID"})],
    "listing": "| `forge stop <item>` | Person only: stops the item's runs in this repo (`--repo <root>` or `--id <id>`) |"}]


def half_cores(runners: int | None = None) -> int:
    """The shared budget for agents and tests, including Python 3.11 and unknown counts."""
    cores = (getattr(os, "process_cpu_count", os.cpu_count)() or 2) // 2
    return max(1, cores - (busy_runners() if runners is None else runners))


def test_cpus(entry: dict[str, Any] | None = None) -> str:
    """Use the admitted allocation, or the worker's cap before admission."""
    if entry is not None:
        return str(entry.get("processes", half_cores(0)))
    budget = test_slots()
    return str(min(int(os.environ.get("FORGE_TEST_CPUS") or budget), budget))


def worker_env() -> dict[str, str]:
    """Workers keep the laptop cap; GitHub tests can use the whole runner."""
    cpus = str(test_slots() if os.environ.get("GITHUB_ACTIONS") == "true" else min(2, half_cores()))
    return {**os.environ, "FORGE_WORKER": "1", "FORGE_TEST_CPUS": cpus, "PYTEST_XDIST_AUTO_NUM_WORKERS": cpus}


LOAD_LIMIT = 1.5
MEMORY_FLOOR = 1_500_000_000


def memory_floor(reading: dict[str, int | None]) -> int:
    return max(MEMORY_FLOOR, (reading["total_bytes"] or 0) // 10)


def busy_runners() -> int:
    """Each local Actions job leaves one core out of Forge's half-core budget."""
    with contextlib.suppress(OSError, repo.Refused, csv.Error):
        if os.name == "nt":
            listed = repo.run("tasklist", "/FO", "CSV", "/NH")
            if listed.returncode == 0:
                return sum(bool(row) and row[0].casefold() == "runner.worker.exe"
                           for row in csv.reader(listed.stdout.splitlines()))
        else:
            listed = repo.run("ps", "-axo", "comm=")
            if listed.returncode == 0:
                commands = (line.strip() for line in listed.stdout.splitlines())
                return sum(command == "Runner.Worker" or
                           (command.startswith("/") and Path(command).name == "Runner.Worker")
                           for command in commands)
    return 0


def _load_per_core() -> float | None:
    """The one-minute load per core Forge may use; None where the OS has none (Windows keeps the half-cores rule)."""
    with contextlib.suppress(OSError, AttributeError):
        return os.getloadavg()[0] / (getattr(os, "process_cpu_count", os.cpu_count)() or 2)
    return None


def test_slots(runners: int | None = None) -> int:
    """GitHub tests use the runner; laptop tests leave cores for agents and local CI."""
    cores = getattr(os, "process_cpu_count", os.cpu_count)() or 2
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return cores
    return max(1, cores - half_cores(0) - (busy_runners() if runners is None else runners))


def test_allocation(runs: list[dict[str, Any]]) -> int:
    """Running tests reserve their allocation; older entries reserve the old default share."""
    return sum(run.get("processes", half_cores(0)) for run in runs
               if run["kind"] == "test" and _admitted(run))


def _repos_file() -> Path:
    config = os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME")
    return Path(config or Path.home() / ("AppData/Roaming" if os.name == "nt" else ".config")) / "forge" / "repos"


def main_checkout(path: Path) -> Path:
    """Resolve the main checkout from Git's folder shared by all worktrees."""
    return Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir",
                         cwd=path)).resolve().parent


def remembered(*, add: Path | None = None) -> list[Path]:
    """Prune and register under the same lock so a cleanup cannot lose a new repo."""
    registry = _repos_file()
    paths: dict[Path, str] = {}
    with contextlib.suppress(OSError):
        with _one_at_a_time(registry):
            try:
                lines = registry.read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                lines = []
            for line in lines:
                if line and ((path := Path(line).resolve()) / "forge.toml").is_file():
                    paths.setdefault(path, line)
            if add is not None:
                paths.setdefault(add, str(add))
            if list(paths.values()) != lines:
                temp = registry.with_suffix(".new")
                temp.write_text("".join(f"{line}\n" for line in paths.values()), encoding="utf-8")
                temp.replace(registry)
    return list(paths)


def remember(top: Path) -> None:
    """Best-effort registration after a successful Forge command."""
    try:
        path = main_checkout(top)
        if not (path / "forge.toml").is_file():
            return
        _repos_file().parent.mkdir(parents=True, exist_ok=True)
        remembered(add=path)
    except Exception:
        pass


def _unblocks(top: Path, item: str) -> bool:
    """Read current plans and merge state locally; admission needs no board or GitHub history."""
    from forge import board, plan_scope, story, task, work_queue

    landed = story.landed_ref(top)
    paths = set(repo.git("ls-tree", "-r", "--name-only", landed, "--", ".factory/stories", cwd=top).splitlines())
    keys = {path.split("/")[2] for path in paths if path.endswith("/story.json")}
    keys.update(story.stories_here(top))
    keys.update(ref.split("/story/", 1)[1] for ref in repo.git(
        "for-each-ref", "--format=%(refname)", "refs/heads/story/",
        "refs/remotes/origin/story/", cwd=top).splitlines())
    states = board._blob_texts(top, [f"{landed}:{path}" for path in paths if path.endswith("/story.json")])
    finished = {spec.split(":", 1)[1].split("/")[2] for spec, text in states.items()
                if story.json_of(text).get("status") == "done"}
    busy = task._started(landed, top)
    for key in keys - finished:
        parts = task.rows(task.sections(work_queue.read_plan(top, key)[0]))
        for tid, part in parts.items():
            dependent = f"{key}/{tid.strip('` ')}"
            if repo.state_path(dependent) in paths:
                continue
            waits = task.waits_for(dependent, plan_scope.after_parts(top, key, part, parts),
                                   task.cell_list(part.get("Scope", "")) if dependent not in busy else [], busy)
            if item in waits:
                return True
    return False


def _admitted(run: dict[str, Any]) -> bool:
    return not run.get("suspended_by") and bool(
        run.get("admitted") or run.get("started_at") or run.get("legacy"))


def _holder(run: dict[str, Any]) -> str:
    name = run.get("title") or run.get("item") or run["kind"]
    if run.get("native"):
        action = (f"In its session at {run['checkout_root']}, use forge handback {run['item']} "
                  f"--round {run['round']} --subagent <id> with its result on stdin.")
    else:
        command = (f"--repo {repo.quote(run['repo_root'])} {run['item']}" if run.get("item")
                   else f"--id {run['id']}")
        action = f"To free this place, ask the operator to run forge stop {command}."
    return f"Held by {name} ({run['repo_name']}, {run['kind']}). {action}"


def _place(run: dict[str, Any], lane: list[dict[str, Any]], size: int) -> int:
    """Running rounds retain capacity, but do not become waiters when the budget shrinks."""
    if run.get("suspended_by"):
        return 1
    lane = [row for row in lane if not row.get("suspended_by")]
    if _admitted(run):
        return 0
    if run["kind"] == "test":
        waiting = [row for row in lane if not _admitted(row)]
        if waiting[0] == run and test_allocation(lane) < size:
            return 0
        return 1 + waiting.index(run)
    if run.get("test_backlog") and run["kind"] == "work" and not run.get("near_end"):
        return 1 + sum(not _admitted(row) for row in lane[:lane.index(run)])
    if run.get("free") or lane.index(run) < size:
        return 0
    return 1 + sum(not _admitted(row) for row in lane[:lane.index(run)])


def _order_work_waiters(top: Path, lane: list[dict[str, Any]]) -> None:
    """Apply this clone's saved queue order within its existing work-wait positions."""
    from forge import workqueue

    positions = [i for i, run in enumerate(lane)
                 if run.get("kind") == "work" and run.get("repo_root") == top.as_posix()
                 and not _admitted(run) and not run.get("suspended_by")
                 and (not run.get("test_backlog") or run.get("near_end"))
                 and (key := repo.ITEM.fullmatch(run.get("item") or "")) and (key["task"] or key["fix"])]
    if len(positions) < 2:
        return
    # Until the owner moves an item, keep lane priorities and arrival order.
    saved = workqueue._saved(top)
    if not saved:
        return
    waiting = [lane[i] for i in positions]
    order = workqueue._ordered(saved, (run["item"] for run in waiting))
    rank = {item: index for index, item in enumerate(order)}
    for index, run in zip(positions, sorted(waiting, key=lambda run: rank[run["item"]])):
        lane[index] = run


def _title(path: Path, item: str | None, state: dict[str, Any], read: bool = False, target: bool = False) -> str | None:
    """An item's plain name: a fix's why, a story's title, a part's name from its plan.
    A read's `target` that is a decision or spec read by name takes the document's heading, even
    when a fix has the same short name."""
    from forge import repo as repository

    match = repository.ITEM.fullmatch(item) if item else None
    if not match:
        return None
    title = state.get("why") if match["fix"] else state.get("title")
    named = target and not match["key"]
    if named or match["task"] or (not title and read):
        from forge import task

        # A read can also be of a decision: its heading is its name.
        doc = path / "plans" / f"{match['key']}.md" if match["key"] else path / "docs" / "specs" / f"{item}.md"
        if not match["key"]:
            from forge import records

            # A short decision name reads its numbered file, so the title looks there too.
            with contextlib.suppress(repository.Refused):
                doc = records.read_path(path, item)
        if doc.is_file():
            sections = task.sections(doc.read_text(encoding="utf-8"))
            heading = (task.rows(sections).get(match["task"], {}).get("Name")
                       if match["task"] else sections.get("#"))
            title = heading or title if named else heading
    return title


def join(kind: str, repo: Path, item: str | None, model: str | None, effort: str | None,
         read_round: int | None = None, *, remote: dict[str, Any] | None = None,
         remote_wait: Any = None) -> dict[str, Any]:
    """Join a lane; finishing rounds and prerequisites go first, FIFO within each group.

    Reviews and plan reads take no place from anyone else, but every run
    waits for the machine's load and memory to allow a start."""
    from forge import codex, repo as repository  # codex imports machine

    me = codex.identity(os.getpid()) or {"pid": os.getpid()}
    root = main_checkout(repo)
    # Reviews bypass the agent queue and may run from an isolated snapshot.
    unblocks = bool(kind not in ("test", "review") and item and "/" in item and _unblocks(repo, item))
    round_number = None
    near_end = False
    state: dict[str, Any] = {}
    if item and (match := repository.ITEM.fullmatch(item)):
        state = repository.read_state(item, repo) or {}
        round_number = state.get("round", 0 if kind in ("test", "review") else None)
        if kind == "work":
            round_number = (round_number + 1 if isinstance(round_number, int)
                            else 1 if state.get("status") == "started" else None)
            near_end = bool(state.get("tests") or (round_number and round_number > 1))
    title = _title(repo, item, state, kind == "read", kind == "read") or ("A question" if kind == "ask" else None)
    entry = {"id": str(uuid.uuid4()), "version": __version__, "kind": kind, "repo_root": root.as_posix(),
             "checkout_root": repo.resolve().as_posix(),
             "repo_name": root.name, "item": item, "title": title, "model": model, "effort": effort,
             "joined_at": repository.now(), "started_at": None, "process": me, "forge": me,
             "agent": None, "round": read_round or round_number, "unblocks": unblocks, "near_end": near_end,
             "output_path": None, "progress": None, "free": kind in ("read", "review")}
    if kind == "test":
        entry["processes"] = 0
        # A test run's output goes here once it starts; the pane's Open output reads it.
        entry["output_path"] = (repository.forge_dir(repo) / f"test-{entry['id']}.log").as_posix()
    from forge.workflows import box_rounds

    with _queue() as runs:
        admitted_remote = bool(remote and box_rounds.admit_remote(runs, entry, remote, _admitted))
        runs.append(entry)
        if kind == "test":
            for run in runs:
                if (run["kind"] == "work" and _admitted(run)
                        and run.get("checkout_root") == entry["checkout_root"]):
                    run["suspended_by"] = entry["id"]
    _lane_event(entry, "lane joined", at=entry["joined_at"],
                process={key: me[key] for key in ("pid", "started") if key in me})
    if admitted_remote:
        _lane_event(entry, "lane admitted", at=entry["joined_at"])
        return entry
    return _wait(entry, remote_wait=remote_wait)


def _wait(entry: dict[str, Any], *, remote_wait: Any = None) -> dict[str, Any]:
    """Admit a new run or a builder returning from its test command."""
    kind = entry["kind"]
    unblocks = bool(entry.get("unblocks"))
    waiting_since = time.monotonic()
    pressure_since: float | None = None
    notified = False
    queue_path = _repos_file().parent / "agent-runs.json"
    waiter: Any = None
    try:
        said: int | str | tuple = 0
        while True:
            if waiter is not None:
                waiter.begin_pass()
            runners = busy_runners()
            size = test_slots(runners) if kind == "test" else half_cores(runners)
            reading = memory()
            floor = memory_floor(reading)
            available = reading["available_bytes"]
            low_memory = available is not None and available < floor
            with _queue() as runs:
                mine = next((run for run in runs if run["id"] == entry["id"]), None)
                if mine is None:
                    raise repo.Refused("This run was stopped while waiting; it will not start.", "")
                lane = [run for run in runs if (run["kind"] == "test") == (kind == "test")
                        and (kind == "test" or not run.get("free"))]
                if kind == "work":
                    _order_work_waiters(Path(entry["repo_root"]), lane)
                place = _place(mine, lane, size)
                unconstrained = test_slots(0) if kind == "test" else half_cores(0)
                runner_blocked = runners > 0 and place > 0 and _place(mine, lane, unconstrained) <= 0
                holders = [run for run in lane if _admitted(run)]
                occupied = test_allocation(holders) if kind == "test" else len(holders)
                backlog = bool(mine.get("test_backlog") and kind == "work" and not mine.get("near_end"))
                waiting = (place, tuple(run["id"] for run in holders), backlog)
                watched = [
                    proc for run in runs if run["id"] != entry["id"]
                    and ((run["kind"] == "test") == (kind == "test") or backlog)
                    and (run["kind"] == "test" or not run.get("free"))
                    if (proc := run.get("process")) and isinstance(proc.get("pid"), int)
                ]
                # External jobs also drive load, even when no Forge run has started.
                # ponytail: the one-minute average lags, so a dip can admit up to half the cores at
                # once; space admissions by a minute if that burst shows up in queue waits.
                busy = _load_per_core()
                busy = busy if busy is not None and busy >= LOAD_LIMIT else None
                local_ready = place <= 0 and busy is None and not low_memory
                remote_admit = (None if local_ready or remote_wait is None
                                else remote_wait.try_admit(runs, lane, mine, _admitted))
                if local_ready:
                    # Admission holds the place before the model process is launched.
                    if kind == "test":
                        mine["processes"] = entry["processes"] = min(
                            int(os.environ.get("FORGE_TEST_CPUS") or size), size - occupied)
                    mine["admitted"] = entry["admitted"] = True
                elif remote_admit is not None:
                    mine.update(remote_admit)
                    entry.update(mine)
                from forge.workflows import box_rounds
                box_rounds.update_wait_state(mine, entry, kind=kind, admitted=local_ready or remote_admit is not None,
                                             low_memory=low_memory, high_load=busy is not None, backlog=backlog,
                                             remote_wait=remote_wait)
            if local_ready or remote_admit is not None:
                _lane_event(entry, "lane admitted")
                if notified:
                    from forge import stops

                    stops._notify("Forge", f"{entry.get('item') or 'This run'} starts.")
                return entry
            if not low_memory and busy is None:
                pressure_since = None
            if low_memory or busy is not None:
                now = time.monotonic()
                if pressure_since is None:
                    pressure_since = now
                if kind != "test" and not notified and now - pressure_since >= 300:
                    from forge import stops

                    stops._notify("Forge", f"{entry.get('item') or 'This run'} waits for the machine load to fall.")
                    notified = True
                full_holders = holders if occupied >= size else []
                pressure = ("memory" if low_memory else "busy",
                            tuple(run["id"] for run in full_holders), False)
                if said != pressure:
                    message = (f"This run is waiting for memory: {available / 1e9:.1f} GB free, "
                               f"starts above {floor / 1e9:.1f} GB." if low_memory else
                               f"This machine is busy (load {busy:.1f} per core), so this work round waits "
                               f"until it is under {LOAD_LIMIT}.")
                    print("\n".join([message, *(_holder(run) for run in full_holders)]), flush=True)
                    said = pressure
            elif waiting != said:
                lines = []
                if backlog and (not isinstance(said, tuple) or not said[2]):
                    lines.append("New builds wait for the test line to clear.")
                # A holder handover can change the reason without moving us in line.
                if not isinstance(said, tuple) or said[:2] != waiting[:2]:
                    reason = ("This round is near the end, so it goes before new builds."
                              if mine.get("near_end") else _WAIT_REASONS[unblocks])
                    lines.append(("This one waits " if backlog or not holders else
                                 f"{occupied} Forge {'test processes' if kind == 'test' else 'agents'} already run on this machine, so this one waits ")
                                 + f"its turn: it is number {place} in line."
                                 + (f" {reason}" if kind != "test" else ""))
                lines.extend(_holder(run) for run in holders)
                if lines:
                    print("\n".join(lines), flush=True)
                said = waiting
            if waiter is None:
                from forge.runner_events import EventWaiter

                waiter = EventWaiter(prefer_kqueue=True)
                waiter._ensure_watch(("queue",), queue_path, tag="queue")
                waiter.note_self_write(queue_path)
                for proc in watched:
                    waiter.watch_process(proc["pid"], identity=proc, tag=("pid", proc["pid"]))
                if remote_wait is not None:
                    remote_wait.start(lambda: waiter.signal("remote"))
                continue
            registered = False
            for proc in watched:
                if waiter.watch_process(proc["pid"], identity=proc, tag=("pid", proc["pid"])):
                    registered = True
            if registered:
                continue
            pressure_blocked = low_memory or busy is not None or runner_blocked or waiter.degraded
            deadline = (time.monotonic() + (1.0 if time.monotonic() - waiting_since < 60 else 2.0)
                        if pressure_blocked else None)
            waiter.wait(deadline=deadline)
    except BaseException:
        leave(entry)
        raise
    finally:
        if remote_wait is not None:
            remote_wait.close()
        if waiter is not None:
            waiter.close()


def started(entry: dict[str, Any] | int, pid: int | None = None) -> None:
    """The actual command holds the place even if its Forge parent is killed."""
    from forge import codex

    # The live default-branch PR checker still calls started(pid) and agent_slot(top, kind).
    if pid is None:
        assert isinstance(entry, int)
        agent_started(entry)
        return
    assert isinstance(entry, dict)
    process = entry["process"] if entry.get("native") else codex.identity(pid) or {"pid": pid}
    with _queue() as runs:
        for run in runs:
            if run["id"] == entry["id"]:
                at = repo.now()
                run.update(entry, process=process, agent=process, started_at=at,
                           first_started_at=run.get("first_started_at") or at)
                if run["kind"] == "test":
                    # Standalone commands have one attempt and no enclosing review run.
                    run.setdefault("run_id", run["id"])
                    _lane_event(run, "lane started", at=at, run_id=run["run_id"])
                entry.update(run)
                return
    # Stop may win between admission and spawning. Do not leave a cancelled child running.
    if not entry.get("native") and codex._alive(process) is True:
        codex._stop(process, True)
    raise repo.Refused("This run was stopped; it will not start another agent.", "")


def leave(entry: dict[str, Any]) -> None:
    """Release an entry once its command has ended."""
    finished = entry if entry["kind"] == "test" and entry.get("started_at") else None
    with _queue(finished=finished) as runs:
        runs[:] = [run for run in runs if run["id"] != entry["id"] or
                   (not run.get("native") and run["process"]["pid"] != os.getpid()
                    and _running(run["process"]))]
        returning = [run for run in runs if run.get("suspended_by") == entry["id"]]
        for run in returning:
            run.pop("suspended_by")
            run.update(admitted=False, started_at=None, near_end=True)
    # Release the test allocation before reclaiming agent capacity.
    for run in returning:
        _wait(run)


def _lane_event(entry: dict[str, Any], event: str, **fields: Any) -> None:
    """Lane history belongs in the item's existing log, not the machine queue."""
    if entry.get("item") and entry.get("checkout_root"):
        try:
            repo.record_event(Path(entry["checkout_root"]), entry["item"], event,
                              lane_id=entry["id"], kind=entry["kind"],
                              lane="tests" if entry["kind"] == "test" else "agents",
                              round=entry.get("round"), **fields)
        except (OSError, CalledProcessError):
            pass  # A removed checkout must not prevent release of its machine place.


def entries(*, read_only: bool = False) -> list[dict[str, Any]]:
    """Live running and waiting entries, in admission order, from both lanes."""
    with _queue(read_only=read_only) as runs:
        return list(runs)


@contextlib.contextmanager
def agent_slot(top: Path, kind: str, item: str | None = None, model: str | None = None,
               effort: str | None = None, read_round: int | None = None, *,
               remote: dict[str, Any] | None = None, remote_wait: Any = None) -> Iterator[dict[str, Any]]:
    """A single command has one active agent entry, shared by its model launches."""
    global _agent_entry
    entry = _agent_entry = join(kind, top, item, model, effort, read_round,
                                remote=remote, remote_wait=remote_wait)
    try:
        yield entry
    except BaseException:
        leave(entry)
        raise
    else:
        if not entry.get("native"):
            leave(entry)
    finally:
        _agent_entry = None


def finish_remote(entry: dict[str, Any]) -> None:
    with _queue() as runs:
        if run := next((r for r in runs if r["id"] == entry["id"]), None):
            run.pop("remote_reserved", None)
            entry.pop("remote_reserved", None)


def adopt_native(entry: dict[str, Any], owner: dict[str, Any], models: dict[str, str]) -> None:
    """Transfer an admitted local slot in place to a native session without releasing it."""
    with _queue() as runs:
        for run in runs:
            if run["id"] == entry["id"]:
                run.update(native=True, session=owner["id"], process=owner["process"],
                           forge=owner["process"], model=models.get("model"), effort=models.get("effort"))
                entry.update(run)
                return
    raise repo.Refused("This run was stopped while waiting; it will not start.", "")


def agent_started(pid: int, output_path: Path | None = None) -> None:
    """Register a model launch inside the current work/read/review admission."""
    if _agent_entry is not None:
        if output_path is not None:
            _agent_entry["output_path"] = output_path.as_posix()
        started(_agent_entry, pid)


@contextlib.contextmanager
def agent_process(process: Popen[Any], output_path: Path | None = None) -> Iterator[None]:
    """A model's separate process group must still end when its caller is interrupted."""
    from forge import codex
    try:
        agent_started(process.pid, output_path)
        yield
    except BaseException:
        if process.poll() is None:
            codex._stop(codex.identity(process.pid) or {"pid": process.pid}, True)
            process.wait()
        raise


def view(*, read_only: bool = False) -> dict[str, Any]:
    # The board needs identity, not command lines containing model prompts or host arguments.
    runs = [{key: value for key, value in run.items()
             if key not in ("forge", "agent", "repo", "legacy", "remote_reserved", "remote_host")}
            for run in entries(read_only=read_only)]
    for run in runs:
        run["process"] = {key: value for key, value in run["process"].items()
                          if key in ("pid", "started")}
    runners = busy_runners()
    return {name: {"size": size, **({"used": test_allocation(runs)} if name == "tests" else {}),
            "entries": [run for run in runs
            if (run["kind"] == "test") == (name == "tests")]}
            for name, size in (("agents", half_cores(runners)), ("tests", test_slots(runners)))}


def capacity_lines() -> list[str]:
    lanes = view()
    agents, tests = lanes["agents"], lanes["tests"]
    occupied = [run for run in agents["entries"] if not run.get("free") and _admitted(run)]
    running = sum(run.get("version") == __version__ and run["kind"] == "work" for run in occupied)
    return [f"Free places: {max(0, agents['size'] - len(occupied))} for builders, "
            f"{max(0, tests['size'] - tests['used'])} for tests.",
            f"Builds running: {running} of {agents['size']}"]


def _step(run: dict[str, Any], live: dict[tuple[str, str], str]) -> str | None:
    """What the run's builder does now, as `editing <file name>`; Forge shows no other step."""
    step = live.get((run["repo_root"], str(run["item"])))
    return step if run["kind"] == "work" and not run["waiting"] and step else None


def _live_steps(runs: list[dict[str, Any]]) -> dict[tuple[str, str], str]:
    """The newest recorded file step of each item's live run, read from the live progress files."""
    found: dict[tuple[str, str], tuple[str, str]] = {}
    for root in {run["repo_root"] for run in runs if run["kind"] == "work" and run.get("item")}:
        try:
            files = (Path(root) / ".git" / "forge" / "progress").glob("*.json")
            for file in files:
                event = json.loads(file.read_text(encoding="utf-8")).get("progress") or {}
                step = event.get("step")
                if isinstance(step, str) and (match := re.fullmatch(r"editing (.+)", step)):
                    key, at = (root, str(event.get("item"))), str(event.get("at"))
                    if key not in found or at > found[key][0]:
                        name = re.split(r"[\\/]", match[1])[-1]
                        found[key] = (at, f"editing {name}")
        except (OSError, ValueError, AttributeError, CalledProcessError):
            continue
    return {key: step for key, (_, step) in found.items()}


def _item_of(branch: str, path: Path) -> str | None:
    """The item a checked-out branch carries, from its name."""
    if branch.startswith(("fix/", "story/")):
        return branch.split("/", 1)[1]
    if branch == "forge/migrate-v1":
        return "migrate-v1"
    name = branch.removeprefix("task/")
    for at in ((n for n, char in enumerate(name) if char == "-") if name != branch else ()):
        if (path / ".factory/stories" / name[:at] / "tasks" / f"{name[at + 1:]}.json").is_file():
            return f"{name[:at]}/{name[at + 1:]}"
    return None


def _worktrees(root: Path) -> dict[str, Path]:
    """Each checked-out branch and its folder, read from the repo's .git files: no process starts."""
    found: dict[str, Path] = {}
    heads = [(root / ".git" / "HEAD", root)]
    for folder in (root / ".git" / "worktrees").glob("*"):
        with contextlib.suppress(OSError):
            heads.append((folder / "HEAD", Path((folder / "gitdir").read_text(encoding="utf-8").strip()).parent))
    for head, path in heads:
        with contextlib.suppress(OSError):
            ref = head.read_text(encoding="utf-8").strip()
            if ref.startswith("ref: refs/heads/") and path.is_dir():
                found[ref.removeprefix("ref: refs/heads/")] = path
    return found


def started_parts(top: Path, main: str, history: dict[str, Any] | None) -> dict[str, list[str] | None]:
    """Started, unmerged parts and their branch scopes. Removed parts have no scope."""
    from forge import task

    if history is not None and "started parts" in history:
        return history["started parts"]
    found: dict[str, list[str] | None] = {}
    refs = ([ref for ref in history["ref_states"] if ref.startswith(("refs/heads/task/", "refs/remotes/origin/task/"))]
            if history is not None else repo.git("for-each-ref", "--format=%(refname)", "refs/heads/task/",
                                                 "refs/remotes/origin/task/", cwd=top).splitlines())
    for ref in refs:
        branch = "task/" + ref.split("/task/", 1)[1]
        paths = (history["ref_states"][ref] if history is not None else
                 repo.git("ls-tree", "-r", "--name-only", ref, "--", ".factory/stories", cwd=top).splitlines())
        for rel in paths:
            match = re.fullmatch(r"\.factory/stories/([^/]+)/tasks/([^/]+)\.json", rel)
            if not match or f"task/{match[1]}-{match[2]}" != branch:
                continue
            key, part = match.groups()
            item = f"{key}/{part}"
            if (rel in history["states"] if history is not None else task._merged(main, item, top)):
                continue
            if task._dropped(key, top, history):
                continue
            if task.part_removed(top, item, history):
                found[item] = None
                continue
            text = (history["docs"].get(f"{ref}:plans/{key}.md", "") if history is not None else
                    task.show(ref, f"plans/{key}.md", top) or "")
            found[item] = task.cell_list(task.rows(task.sections(text)).get(part, {}).get("Scope", ""))
    if history is not None:
        history["started parts"] = found
    return found


def removed_part_lines(top: Path, history: dict[str, Any]) -> list[str]:
    from forge import story

    branches = {f"task/{item.replace('/', '-')}" for item, scope in
                started_parts(top, story.landed_ref(top), history).items() if scope is None}
    return [f"Delete the retained branch {branch}. The current story plan does not list its part."
            for branch in sorted(branches)]


def needs_you(building: set[tuple[str, str]]) -> list[dict[str, str]]:
    """Items on this laptop that wait for a person: a worker's open question, a stop that waits
    for the owner's choice, or a cold read stopped at its round limit. An item with a build round
    that runs or waits is left out. Only files on this laptop are read."""
    from forge import codex, story, task

    found: dict[tuple[str, str], dict[str, str]] = {}
    for root in remembered():
        try:
            for branch, path in _worktrees(root).items():
                item = _item_of(branch, path)
                state = repo.read_state(item, path) if item else None
                if not item or not state or state.get("status") == "dropped" or (root.as_posix(), item) in building:
                    continue
                stop = state.get("stop") or {}
                if branch.startswith("story/"):
                    notes = path / "plans" / f"{item}.read.md"
                    record, findings = story._record(notes.read_text(encoding="utf-8") if notes.is_file() else "")
                    waits = story.stopped(record, findings, repo.config(path)["cold_read_rounds"])
                else:
                    waits = bool(codex._json(root / ".git" / "forge" / "threads" / ("task" if "/" in item else "fix") / f"{item}.json").get("question")
                                 or stop and not stop.get("choice"))
                if waits and ("/" not in item or not (task._dropped(item.split("/", 1)[0], root, None)
                                                      or task.part_removed(root, item))):
                    found[(root.as_posix(), item)] = {"title": _title(path, item, state, True) or item,
                                                      "repo_name": root.name, "repo_root": root.as_posix()}
        except (OSError, CalledProcessError, repo.Refused):
            continue
    return list(found.values())


def _pressure(info: dict[str, Any]) -> str | None:
    """The host limit holding new runs, if any: low memory first, then high machine load."""
    reading = info["memory"]
    if (free := reading["available_bytes"]) is not None and free < memory_floor(reading):
        return "memory"
    if info["load"] is not None and info["load"][0] / (info["cores"] or 2) >= LOAD_LIMIT:
        return "machine load"
    return None


def lanes(args: Any) -> int:
    """Show every release's runs, while all of them count towards queue admission."""
    if args.aws is not None:
        action = args.aws if args.aws in ("setup", "status", "off") else "setup|status|off"
        raise repo.Refused("forge lanes no longer has --aws; --runners replaces it and uses the provider "
                           "that forge.toml's runners names.", f"forge lanes --runners {action}")
    if args.box and args.runners:
        raise repo.Refused("Use --box or --runners, not both.", "forge lanes --runners setup")
    if (args.max_machines is not None or args.budget is not None or args.email or args.region) and args.runners != "setup":
        raise repo.Refused("Use --max-machines, --budget, --email and --region only with --runners setup.",
                           "forge lanes --runners setup")
    if args.host and args.box != "setup":
        raise repo.Refused("Use --host only with --box setup.", "forge lanes --box setup --host <name>")
    if args.yes and args.box != "off":
        raise repo.Refused("Use --yes only with --box off.", "forge lanes --box off")
    if args.box or args.runners:
        from forge import box
        return box.command(repo.root(), args) if args.box else box.runners(repo.root(), args)
    result = lane_snapshot()
    runs = [run for name in ("agents", "tests") for run in result[name]["entries"]]
    info = {**load(), "cores": getattr(os, "process_cpu_count", os.cpu_count)()}
    pressure = _pressure(info)
    waiting_agent = any(run["waiting"] and not run.get("suspended_by") for run in result["agents"]["entries"])
    result.update(needs_you=needs_you({(run["repo_root"], run["item"]) for run in runs if run["kind"] == "work"}),
                  busy=bool(pressure or waiting_agent), version=__version__, machine=info)
    if args.json:
        print(json.dumps(result))
    else:
        print(f"Test lane: {result['tests']['size']} places.")
        wait = f"waiting for {pressure}" if pressure else "waiting"
        for name in ("agents", "tests"):
            for run in result[name]["entries"]:
                state = f"waiting #{run['place']}" if run["place"] else wait if run["waiting"] else "running"
                reason = f" {_WAIT_REASONS[bool(run.get('unblocks'))]}" if run["place"] and name == "agents" else ""
                host = f" on {run['host']}" if run.get("host") else ""
                print(f"{run['repo_name']}: {run['item']} ({run['kind']}, {state}){host}{reason}")
        if not runs:
            print("Nothing running")
    return 0


def lane_snapshot(*, read_only: bool = False) -> dict[str, Any]:
    result = view(read_only=read_only)
    now = datetime.fromisoformat(repo.now())
    live = _live_steps([run for lane in result.values() for run in lane["entries"]])
    for name, lane in result.items():
        rows = []
        counted = [run for run in lane["entries"] if name == "tests" or not run.get("free")]
        for run in lane["entries"]:
            run["place"] = _place(run, counted, lane["size"])
            if not run.get("joined_at"):  # an earlier release's entry that has no start or item to show
                continue
            run["waiting"] = not _admitted(run)
            run["step"] = _step(run, live)
            run["first_started_at"] = run.get("first_started_at") or run["started_at"]
            at = run["first_started_at"] or run["joined_at"]
            run["elapsed"] = max(0, (now - datetime.fromisoformat(at)).total_seconds())
            rows.append(run)
        lane["entries"] = rows
    return result


def _cgroup_budgets() -> Iterator[tuple[int, int]]:
    """A parent can impose a tighter memory budget than the worker's own group."""
    try:
        groups = Path("/proc/self/cgroup").read_text().splitlines()
    except OSError:
        return
    for line in groups:
        _, controllers, group = line.split(":", 2)
        if not controllers:
            base = Path("/sys/fs/cgroup")
            limit, usage = "memory.max", "memory.current"
        elif "memory" in controllers.split(","):
            base = Path("/sys/fs/cgroup/memory")
            limit, usage = "memory.limit_in_bytes", "memory.usage_in_bytes"
        else:
            continue
        folder = base / os.path.normpath(group).lstrip("/")
        while folder.is_relative_to(base):
            with contextlib.suppress(OSError, ValueError):
                cap = int((folder / limit).read_text())
                used = int((folder / usage).read_text())
                reclaimable = 0
                with contextlib.suppress(OSError, ValueError):
                    stats = dict(row.split() for row in (folder / "memory.stat").read_text().splitlines())
                    reclaimable = int(stats.get("total_inactive_file", stats.get("inactive_file", "0")))
                yield cap, max(0, cap - max(0, used - reclaimable))
            folder = folder.parent


def _linux_memory() -> tuple[int, int]:
    values = {line.split()[0]: int(line.split()[1]) * 1024
              for line in Path("/proc/meminfo").read_text().splitlines()}
    total = values["MemTotal:"]
    available = values.get("MemAvailable:")
    if available is None:
        # Cached includes shared memory, which cannot simply be discarded.
        cache = max(0, values.get("Cached:", 0) - values.get("Shmem:", 0))
        available = values["MemFree:"] + cache + values.get("Buffers:", 0) + values.get("SReclaimable:", 0)
    for cap, remaining in _cgroup_budgets():
        total = min(total, cap)
        available = min(available, remaining)
    return total, available


def memory() -> dict[str, int | None]:
    """Available memory from the OS; an unreadable source never holds a run."""
    memory: dict[str, int | None] = {"total_bytes": None, "available_bytes": None}
    with contextlib.suppress(OSError, ValueError, AttributeError, KeyError, IndexError, repo.Refused):
        if sys.platform == "linux":
            memory["total_bytes"], memory["available_bytes"] = _linux_memory()
        elif sys.platform == "darwin":
            lines = repo.run("sysctl", "-i", "-n", "hw.memsize", "kern.memorystatus_level").stdout.split()
            total = int(lines[0])
            stats = repo.run("vm_stat").stdout.splitlines()
            page_size = int(stats[0].split("of ")[1].split()[0])
            pages = {key: int(value.strip().rstrip(".")) for line in stats[1:]
                     if ":" in line for key, value in [line.split(":", 1)]}
            available = page_size * (pages["Pages free"] + pages["Pages inactive"]
                                     + pages.get("Pages speculative", 0) + pages.get("Pages purgeable", 0))
            if len(lines) > 1 and lines[1].isdigit() and 0 <= (level := int(lines[1])) <= 100:
                available = max(available, total * level // 100)
            memory.update(total_bytes=total, available_bytes=available)
        elif os.name == "nt":
            import ctypes
            class Memory(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                            *[(name, ctypes.c_ulonglong) for name in
                              ("total", "available", "page_total", "page_available", "virtual_total",
                               "virtual_available", "extended")]]
            status = Memory(length=ctypes.sizeof(Memory))
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                memory.update(total_bytes=status.total, available_bytes=status.available)
    return memory


def load() -> dict[str, Any]:
    """OS measurements; unavailable values stay null, never invented."""
    average = None
    with contextlib.suppress(OSError):
        average = list(os.getloadavg()) if hasattr(os, "getloadavg") else None
    return {"load": average, "memory": memory()}


def stop(args: Any) -> int:
    """A person cancels waiting entries or ends verified process trees before freeing places."""
    from forge import board, codex, native, owner_touches, runner, stops
    from forge.workflows import box_rounds, box_ssh_rounds, task
    if os.environ.get("FORGE_WORKER"):
        raise repo.Refused("Only a person can run forge stop; ask the person to stop the run.", "")
    if bool(args.entry_id) == bool(args.item) or (args.entry_id and args.repo):
        raise repo.Refused("Name an item with optional --repo, or use --id alone.", "")
    root = main_checkout(Path(args.repo).resolve() if args.repo else repo.root()) if args.item else None
    targets: list[tuple[Path, str]] = []
    actions: dict[tuple[Path, str], set[str]] = {}
    lock_ids: dict[str, str] = {}
    # Pre-validate live check waits outside _queue() because board.active_runs may read _queue().
    if root and args.item and repo.ITEM.fullmatch(args.item):
        for entry in board.active_runs(root, args.item):
            if entry.get("kind") != "ci":
                continue
            process = entry.get("process")
            if process and codex._alive(process) is not False and ("started" not in process or codex._alive(process) is None):
                raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
    with _queue() as runs:
        selected = [run for run in runs if run["id"] == args.entry_id or
                    (root and run["repo_root"] == root.as_posix() and run["item"] == args.item)]
        # Validate every target before signalling any. Unknown identity never grants permission.
        for run in selected:
            if run.get("native") or run.get("provider") == "ssh":
                continue
            process = run["process"]
            if (run.get("agent") or run["started_at"]) and ("started" not in process or codex._alive(process) is None):
                raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
        if not selected and root and repo.ITEM.fullmatch(args.item):
            for kind in ("Build", "Grill"):
                lock = codex._item_file(root, args.item, ".lock", kind)
                if lock.exists():
                    owner = codex._json(lock)
                    if "started" not in owner or codex._alive(owner) is None:
                        raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
                    lock_ids[kind] = f"lock:{kind}:{owner.get('pid')}:{owner.get('started')}"
        for run in selected:
            if run.get("item"):
                pair = (Path(run["repo_root"]), run["item"])
                if pair not in targets:
                    targets.append(pair)
                actions.setdefault(pair, set()).add(f"run:{run['id']}")
        if root and args.item and repo.ITEM.fullmatch(args.item):
            pair = (root, args.item)
            if pair not in targets:
                targets.append(pair)
        remote_stopped = False
        for run in selected:
            if run.get("provider") != "ssh":
                continue
            saved = box_rounds.pending(Path(run["repo_root"]), run["item"])
            if not saved or any(saved.get(key) != run[key] for key in ("host", "round_id")):
                raise repo.Refused(f"Forge cannot verify this run on {run['host']}; nothing was stopped.",
                                   f"forge work {run['item']} to check the round")
            box_ssh_rounds.stop(saved, run["item"])
            remote_stopped = True
        if not selected and root and args.item and repo.ITEM.fullmatch(args.item):
            if saved := box_rounds.pending(root, args.item):
                box_ssh_rounds.stop(saved, args.item)
                remote_stopped = True
                actions.setdefault((root, args.item), set()).add(f"remote:{saved['round_id']}")
        for target_root, target_item in actions:
            stops.add(target_root, target_item)
        for run in selected:
            if run.get("native"):
                continue
            if (run.get("provider") != "ssh" and (run.get("agent") or run["started_at"])
                    and codex._alive(run["process"]) is True):
                ended = codex._stop(run["process"], run["process"] != run.get("forge"))
                # The tree is confirmed ended even if its leader still awaits reaping.
                if not ended:
                    raise repo.Refused("Forge could not confirm the run stopped; its place is still held.", "")
            runs.remove(run)
    held = [run for run in selected if run.get("native")]
    for run in held:
        native.cancel(run)
    stopped_wait = False
    for target_root, target_item in targets if root else ():
        live_waits = []
        for entry in board.active_runs(target_root, target_item):
            if entry.get("kind") != "ci":
                continue
            process = entry.get("process")
            if not process:
                continue
            alive = codex._alive(process)
            if alive is False:
                continue
            if "started" not in process or alive is None:
                raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
            live_waits.append(process)
        if live_waits:
            stops.add(target_root, target_item)
        for process in live_waits:
            if not codex._stop(process, False):
                raise repo.Refused("Forge could not confirm the run stopped; its place is still held.", "")
            stopped_wait = True
            actions.setdefault((target_root, target_item), set()).add(
                f"check:{process.get('pid')}:{process.get('started')}")
    cleared = False
    if not selected and root and repo.ITEM.fullmatch(args.item):
        for kind in ("Build", "Grill"):
            did_clear = _clear_item_lock(root, args.item, kind)
            cleared = did_clear or cleared
            if did_clear and kind in lock_ids:
                actions.setdefault((root, args.item), set()).add(lock_ids[kind])
    stopped_poll = False
    if root and [root.as_posix(), args.item] in runner.active().get("polling", ()):
        stops.add(root, args.item)
        stopped_poll = True
    for (target_root, target_item), identities in actions.items():
        tree = stops._worktree(target_root, target_item)
        if tree.resolve() == target_root.resolve():
            current = repo.current_branch(tree)
            found = task.branch_item(current, tree) if current else None
            if found is None or found[0] != target_item:
                continue  # A stale queue entry must never write a stop to the main checkout.
        state = repo.read_state(target_item, tree)
        if state is None:
            continue
        action = f"stop:{target_item}:{','.join(sorted(identities))}"
        if owner_touches.capture(tree, target_item, state, action):
            repo.commit_state(f"Record the owner's stop for {target_item}",
                              repo.write_state(target_item, state, tree), top=tree)
    print("Stopped Forge's hold; stop the subagent in your session too." if held else
          "Stopped the run." if selected or stopped_wait or cleared or remote_stopped or stopped_poll
          else "There is nothing to stop.")
    return 0


def _clear_item_lock(root: Path, item: str, kind: str) -> bool:
    """A surviving session alone does not keep an abandoned round busy."""
    from forge import codex, stops

    lock = codex._item_file(root, item, ".lock", kind)
    with codex._one_at_a_time(lock), _queue() as runs:
        if not lock.exists() or any(run["repo_root"] == root.as_posix() and run["item"] == item
                                    for run in runs):
            return False
        owner = codex._json(lock)
        alive = codex._alive(owner)
        if "started" not in owner or alive is None:
            raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
        record = lock.with_suffix(".json")
        saved = codex._json(record)
        entry = (saved.get("pending") or {}).get("entry") or {}
        # Only a matching native handout proves a live owner is the surviving session,
        # rather than a work command (including older releases without saves_chat).
        if alive and (not entry.get("native") or any(
                owner.get(key) != entry.get("process", {}).get(key) for key in ("pid", "started"))):
            return False
        if any(codex._alive(saved[key]) is not False for key in ("driver", "app_server")
               if saved.get(key)):
            return False
        stops.add(root, item)
        if saved.get("pending"):
            codex._record(record, pending=None)
        lock.unlink()
        return True


@contextlib.contextmanager
def _queue(*, read_only: bool = False, finished: dict[str, Any] | None = None) -> Iterator[list[dict[str, Any]]]:
    """The machine's line of agent runs, to read and change while holding its lock."""
    from forge import codex

    path = _repos_file().parent / "agent-runs.json"
    if not read_only:
        path.parent.mkdir(parents=True, exist_ok=True)
    # Writers replace the queue atomically, so watch can read it without making a lock file.
    with (contextlib.nullcontext() if read_only else codex._one_at_a_time(path)):
        try:
            runs = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            runs = []
        except (OSError, ValueError):
            if read_only:
                raise
            runs = []
        original = json.dumps(runs)
        # Runs launched by the previous release still hold their places during an upgrade.
        for run in runs:
            if "id" not in run:
                root = Path(run["repo"]).resolve()
                run.update(id=str(uuid.uuid4()), legacy=True, repo_root=root.as_posix(), repo_name=root.name,
                           item=None, model=None, effort=None, joined_at=None,
                           started_at=run["agent"].get("started") if run["agent"] else None,
                           process=run["agent"] or run["forge"], output_path=None, progress=None)
            if run.get("legacy"):
                run["process"] = run["agent"] or run["forge"]
        # A work round can launch a commit nudge, and a review can retry. Between those model
        # calls its live Forge process holds the admission. Tests hold only their command once
        # started. A reused child pid falls back to that Forge process, never to its new owner.
        before = list(runs)
        pids = {process["pid"] for run in runs
                for process in (run["process"], run.get("forge"))
                if process and isinstance(process.get("pid"), int)}
        identities = _identities(pids)
        retained = []
        for run in runs:
            recorded = run["process"]
            current = identities.get(recorded["pid"])
            # One OS observation decides both liveness and parent fallback. A second
            # lookup could see a reused pid after the first already reported it gone.
            if current is not None and ("started" not in recorded or "command" not in current
                                        or codex._legacy_identity(recorded)
                                        or current["started"] == recorded["started"]):
                retained.append(run)
            elif run["kind"] != "test" and _running(run.get("forge"), identities):
                run["process"] = run["forge"]
                retained.append(run)
        runs[:] = retained
        waiting_tests = sum(run["kind"] == "test" and not _admitted(run) for run in runs)
        places = test_slots()
        paused = waiting_tests > 2 * places or (waiting_tests > places and any(
            run.get("test_backlog") for run in runs))
        for run in runs:
            run["test_backlog"] = paused
        agents = iter(sorted((run for run in runs if run["kind"] != "test"), key=lambda run:
            0 if _admitted(run) else
            1 if run.get("near_end") else 2 if run.get("unblocks") else 3))
        runs[:] = [run if run["kind"] == "test" else next(agents) for run in runs]
        yield runs
        if read_only:
            return
        updated = json.dumps(runs)
        if updated != original:
            path.with_suffix(".new").write_text(updated, encoding="utf-8")
            os.replace(path.with_suffix(".new"), path)
        remaining = {run["id"] for run in runs}
        live = {run["id"] for run in retained}
        if finished and all(run["id"] != finished["id"] for run in before):
            # Another command may already have removed the exited child or stopped it.
            from forge import event_log

            if finished.get("item") and not event_log.attempt_ended(Path(finished["checkout_root"]), finished["id"]):
                _lane_event(finished, "test attempt end", run_id=finished["run_id"],
                            at=finished.get("ended_at") or repo.now())
        for run in before:
            if run["id"] not in remaining:
                ended = finished if finished and finished["id"] == run["id"] else None
                known = bool(ended) or run["id"] in live
                if known and run["kind"] == "test" and run.get("run_id"):
                    _lane_event(run, "test attempt end", run_id=run["run_id"],
                                at=(ended or {}).get("ended_at") or repo.now())
                _lane_event(run, "lane left", end_known=known)


def _identities(pids: set[int]) -> dict[int, dict[str, Any] | None]:
    """Observe each process once; POSIX can list the whole set with one ps call."""
    from forge import codex

    if os.name == "nt":
        return {pid: codex.identity(pid) for pid in pids}
    if not pids:
        return {}
    done = repo.run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-ww", "-o",
                    "pid=,stat=,lstart=,command=", "-p", ",".join(map(str, sorted(pids))))
    if done.returncode == 1 and not (done.stdout + done.stderr).strip():
        return {pid: None for pid in pids}
    if done.returncode:
        return {pid: {"pid": pid} for pid in pids}
    identities: dict[int, dict[str, Any] | None] = {}
    malformed = False
    for line in done.stdout.splitlines():
        fields = line.split(None, 7)
        try:
            pid = int(fields[0])
        except (IndexError, ValueError):
            malformed = True
            continue
        if pid not in pids:
            continue
        if len(fields) > 1 and fields[1].startswith("Z"):
            identities[pid] = None
        elif len(fields) < 8 or not fields[7].strip():
            identities[pid] = {"pid": pid}
        else:
            identities[pid] = {"pid": pid, "started": "UTC " + " ".join(fields[2:7]),
                               "command": fields[7].strip()}
    for pid in pids - identities.keys():
        identities[pid] = {"pid": pid} if malformed else None
    return identities


def _running(process: dict[str, Any] | None,
             identities: dict[int, dict[str, Any] | None] | None = None) -> bool:
    """Whether a recorded process still runs; one recorded by id alone runs while its id does."""
    from forge import codex

    if not process:
        return False
    if identities is not None:
        current = identities.get(process["pid"])
        if "started" not in process:
            return current is not None
        if current is not None and ("command" not in current or codex._legacy_identity(process)):
            return True
        return current is not None and current["started"] == process["started"]
    if "started" not in process:
        return codex.identity(process["pid"]) is not None
    return codex._alive(process) is not False  # pyright: ignore[reportPrivateUsage] -- reuses codex liveness check
