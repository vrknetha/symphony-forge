"""The repos this machine has used with Forge, and its line of Forge agent runs."""
import argparse
import contextlib
import json
import os
import re
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from forge import __version__
from forge.workflows import repo_runtime as repo
from forge.adapters.process_control import _alive as _alive
from forge.adapters.process_control import _stop as _stop
from forge.adapters.process_control import identity as identity
from forge.git.item_records import _item_file
from forge.state.locks import _one_at_a_time
from forge.state.run_files import read_record
from forge.workflows import lane_state, stop_records
from forge.workflows.lane_state import (
    LOAD_LIMIT as LOAD_LIMIT,
    MEMORY_FLOOR as MEMORY_FLOOR,
    _WAIT_REASONS as _WAIT_REASONS,
    _admitted as _admitted,
    _cgroup_budgets as _cgroup_budgets,
    _holder as _holder,
    _identities as _identities,
    _item_of as _item_of,
    _lane_event as _lane_event,
    _linux_memory as _linux_memory,
    _live_steps as _live_steps,
    _load_per_core as _load_per_core,
    _normalize_runs as _normalize_runs,
    _order_work_waiters as _order_work_waiters,
    _place as _place,
    _pressure as _pressure,
    _queue as _queue,
    _repos_file as _repos_file,
    _retain_runs as _retain_runs,
    _running as _running,
    _step as _step,
    _wait as _wait,
    _worktrees as _worktrees,
    adopt_native as adopt_native,
    agent_process as agent_process,
    agent_started as agent_started,
    busy_runners as busy_runners,
    capacity_lines as capacity_lines,
    entries as entries,
    finish_remote as finish_remote,
    half_cores as half_cores,
    lane_snapshot as lane_snapshot,
    leave as leave,
    load as load,
    main_checkout as main_checkout,
    memory as memory,
    memory_floor as memory_floor,
    remember as remember,
    remembered as remembered,
    started as started,
    test_allocation as test_allocation,
    test_cpus as test_cpus,
    test_slots as test_slots,
    view as view,
    worker_env as worker_env,
)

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


def _unblocks(top: Path, item: str) -> bool:
    """Read current plans and merge state locally; admission needs no board or GitHub history."""
    from forge.workflows import plan_scope, task, work_queue
    from forge.workflows import plan_records, read_notes
    from forge.workflows import board_reads as board

    landed = plan_records.landed_ref(top)
    paths = set(repo.git("ls-tree", "-r", "--name-only", landed, "--", ".factory/stories", cwd=top).splitlines())
    keys = {path.split("/")[2] for path in paths if path.endswith("/story.json")}
    keys.update(plan_records.stories_here(top))
    keys.update(ref.split("/story/", 1)[1] for ref in repo.git(
        "for-each-ref", "--format=%(refname)", "refs/heads/story/",
        "refs/remotes/origin/story/", cwd=top).splitlines())
    states = board._blob_texts(top, [f"{landed}:{path}" for path in paths if path.endswith("/story.json")])
    finished = {spec.split(":", 1)[1].split("/")[2] for spec, text in states.items()
                if plan_records.json_of(text).get("status") == "done"}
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


def _title(path: Path, item: str | None, state: dict[str, Any], read: bool = False, target: bool = False) -> str | None:
    """An item's plain name: a fix's why, a story's title, a part's name from its plan.
    A read's `target` that is a decision or spec read by name takes the document's heading, even
    when a fix has the same short name."""
    match = repo.ITEM.fullmatch(item) if item else None
    if not match:
        return None
    title = state.get("why") if match["fix"] else state.get("title")
    named = target and not match["key"]
    if named or match["task"] or (not title and read):
        from forge import task

        doc = path / "plans" / f"{match['key']}.md" if match["key"] else path / "docs" / "specs" / f"{item}.md"
        if not match["key"]:
            from forge import records

            with contextlib.suppress(repo.Refused):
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
    return lane_state.join(kind, repo, item, model, effort, read_round,
                           remote=remote, remote_wait=remote_wait,
                           unblocks_fn=_unblocks, title_fn=_title)


@contextlib.contextmanager
def agent_slot(top: Path, kind: str, item: str | None = None, model: str | None = None,
               effort: str | None = None, read_round: int | None = None, *,
               remote: dict[str, Any] | None = None, remote_wait: Any = None) -> Iterator[dict[str, Any]]:
    with lane_state.agent_slot(top, kind, item, model, effort, read_round,
                               remote=remote, remote_wait=remote_wait,
                               unblocks_fn=_unblocks, title_fn=_title) as entry:
        yield entry


from forge.workflows import task_records

started_parts = task_records.started_parts


def removed_part_lines(top: Path, history: dict[str, Any]) -> list[str]:
    from forge.workflows import plan_records, read_notes

    branches = {f"task/{item.replace('/', '-')}" for item, scope in
                started_parts(top, plan_records.landed_ref(top), history).items() if scope is None}
    return [f"Delete the retained branch {branch}. The current story plan does not list its part."
            for branch in sorted(branches)]


def needs_you(building: set[tuple[str, str]]) -> list[dict[str, str]]:
    """Items on this laptop that wait for a person: a worker's open question, a stop that waits
    for the owner's choice, or a cold read stopped at its round limit. An item with a build round
    that runs or waits is left out. Only files on this laptop are read."""
    from forge import task
    from forge.workflows import plan_records, read_notes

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
                    record, findings = read_notes._record(notes.read_text(encoding="utf-8") if notes.is_file() else "")
                    waits = read_notes.stopped(record, findings, repo.config(path)["cold_read_rounds"])
                else:
                    waits = bool(read_record(root / ".git" / "forge" / "threads" / ("task" if "/" in item else "fix") / f"{item}.json").get("question")
                                 or stop and not stop.get("choice"))
                if waits and ("/" not in item or not (task._dropped(item.split("/", 1)[0], root, None)
                                                      or task.part_removed(root, item))):
                    found[(root.as_posix(), item)] = {"title": _title(path, item, state, True) or item,
                                                      "repo_name": root.name, "repo_root": root.as_posix()}
        except (OSError, repo.Refused):
            continue
    return list(found.values())


_RUNNERS_OFF = ('This repo\'s forge.toml has runners = "off", so Forge manages no CI runners.',
                'ask the owner, then choose a provider in a settings fix: runners = "aws" and '
                'aws_account = "<12-digit account>/<region>"')


def _box_provider(name: str) -> Any:
    import importlib
    from forge.adapters import box as box_adapter
    from forge.workflows import companion

    return box_adapter.provider(name, companion.load, lambda module: importlib.import_module(f"forge.workflows.{module}"))


def _runners_command(top: Path, args: Any) -> int:
    from forge.workflows import upgrade

    upgrade.check_pin(top, words="lanes")
    cfg = repo.config(top)
    if cfg["runners"] == "off":
        repo.refuse(_RUNNERS_OFF)
    return _box_provider(cfg["runners"]).runners(top, args, cfg)


def _box_command(top: Path, args: Any) -> int:
    from forge.adapters import box as box_adapter
    from forge.workflows import upgrade

    if args.box == "setup":
        upgrade.check_pin(top, words="lanes")
        cfg = repo.config(top)
        if cfg["boxes"] == "off":
            if "boxes" in cfg.get("local", {}):
                raise repo.Refused("This clone's forge.local.toml has boxes = \"off\", so Forge runs no work on another machine.",
                                   "set boxes = \"ssh\" in forge.local.toml, or remove boxes there to use forge.toml")
            raise repo.Refused("This repo's forge.toml has boxes = \"off\", so Forge runs no work on another machine.",
                               "set boxes = \"ssh\" in forge.local.toml for this clone, or ask the owner to turn it on "
                               "in a settings fix: boxes = \"ssh\" for a machine you own")
        return _box_provider(cfg["boxes"]).setup(top, args)
    saved = box_adapter.record(top)
    if saved is None:
        print("This clone has nothing set up on another machine, so there is nothing to delete.")
        return 0
    return _box_provider(saved["provider"]).off(top, saved, args.yes)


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
        return _box_command(repo.root(), args) if args.box else _runners_command(repo.root(), args)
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


def stop(args: Any) -> int:
    """A person cancels waiting entries or ends verified process trees before freeing places."""
    from forge import owner_touches
    from forge.workflows import native_offer as native
    from forge.workflows import runner_env as runner
    from forge.workflows import board_reads as board
    from forge.workflows import box_ssh_rounds, task
    if os.environ.get("FORGE_WORKER"):
        raise repo.Refused("Only a person can run forge stop; ask the person to stop the run.", "")
    if bool(args.entry_id) == bool(args.item) or (args.entry_id and args.repo):
        raise repo.Refused("Name an item with optional --repo, or use --id alone.", "")
    root = main_checkout(Path(args.repo).resolve() if args.repo else repo.root()) if args.item else None
    targets: list[tuple[Path, str]] = []
    actions: dict[tuple[Path, str], set[str]] = {}
    lock_ids: dict[str, str] = {}
    if root and args.item and repo.ITEM.fullmatch(args.item):
        for entry in board.active_runs(root, args.item):
            if entry.get("kind") != "ci":
                continue
            process = entry.get("process")
            if process and _alive(process) is not False and ("started" not in process or _alive(process) is None):
                raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
    with _queue() as runs:
        selected = [run for run in runs if run["id"] == args.entry_id or
                    (root and run["repo_root"] == root.as_posix() and run["item"] == args.item)]
        for run in selected:
            if run.get("native") or run.get("provider") == "ssh":
                continue
            process = run["process"]
            if (run.get("agent") or run["started_at"]) and ("started" not in process or _alive(process) is None):
                raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
        if not selected and root and repo.ITEM.fullmatch(args.item):
            for kind in ("Build", "Grill"):
                lock = _item_file(root, args.item, ".lock", kind)
                if lock.exists():
                    owner = read_record(lock)
                    if "started" not in owner or _alive(owner) is None:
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
            saved = lane_state.pending(Path(run["repo_root"]), run["item"])
            if not saved or any(saved.get(key) != run[key] for key in ("host", "round_id")):
                raise repo.Refused(f"Forge cannot verify this run on {run['host']}; nothing was stopped.",
                                   f"forge work {run['item']} to check the round")
            box_ssh_rounds.stop(saved, run["item"])
            remote_stopped = True
        if not selected and root and args.item and repo.ITEM.fullmatch(args.item):
            if saved := lane_state.pending(root, args.item):
                box_ssh_rounds.stop(saved, args.item)
                remote_stopped = True
                actions.setdefault((root, args.item), set()).add(f"remote:{saved['round_id']}")
        for target_root, target_item in actions:
            stop_records.add(target_root, target_item)
        for run in selected:
            if run.get("native"):
                continue
            if (run.get("provider") != "ssh" and (run.get("agent") or run["started_at"])
                    and _alive(run["process"]) is True):
                ended = _stop(run["process"], run["process"] != run.get("forge"))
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
            alive = _alive(process)
            if alive is False:
                continue
            if "started" not in process or alive is None:
                raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
            live_waits.append(process)
        if live_waits:
            stop_records.add(target_root, target_item)
        for process in live_waits:
            if not _stop(process, False):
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
        stop_records.add(root, args.item)
        stopped_poll = True
    for (target_root, target_item), identities in actions.items():
        tree = stop_records._worktree(target_root, target_item)
        if tree.resolve() == target_root.resolve():
            current = repo.current_branch(tree)
            found = task.branch_item(current, tree) if current else None
            if found is None or found[0] != target_item:
                continue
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
    lock = _item_file(root, item, ".lock", kind)
    with _one_at_a_time(lock), _queue() as runs:
        if not lock.exists() or any(run["repo_root"] == root.as_posix() and run["item"] == item
                                    for run in runs):
            return False
        owner = read_record(lock)
        alive = _alive(owner)
        if "started" not in owner or alive is None:
            raise repo.Refused("Forge cannot verify this run's process; nothing was stopped.", "")
        record = lock.with_suffix(".json")
        saved = read_record(record)
        entry = (saved.get("pending") or {}).get("entry") or {}
        if alive and (not entry.get("native") or any(
                owner.get(key) != entry.get("process", {}).get(key) for key in ("pid", "started"))):
            return False
        if any(_alive(saved[key]) is not False for key in ("driver", "app_server")
               if saved.get(key)):
            return False
        stop_records.add(root, item)
        if saved.get("pending"):
            from forge.state.run_files import write_record
            write_record(record, pending=None)
        lock.unlink()
        return True


_LANE_REEXPORTS = frozenset(
    name for name, value in vars(lane_state).items()
    if globals().get(name) is value
    and (name in {"LOAD_LIMIT", "MEMORY_FLOOR", "_WAIT_REASONS"}
         or getattr(value, "__module__", None) == lane_state.__name__)
)


class _MachineModule(types.ModuleType):
    def __setattr__(self, name: str, value: Any) -> None:
        if name in _LANE_REEXPORTS:
            setattr(lane_state, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _MachineModule
