"""Connect event storage to repository paths, process identity and machine lanes."""

import functools
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import uuid
from collections.abc import Callable
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from forge.adapters import process_control
from forge.git.item_records import merged as item_merged, read_state
from forge.git.transport import _common_path, command_fact, forge_dir, git, landed_ref, run
from forge.state import Refused, event_log
from forge.state.event_log import _append as _append, _end as _end, _live as _live, _read as _read
from forge.state.item_records import ITEM, now, state_path
from forge.state.locks import _one_at_a_time
from forge.state.run_files import read_record

STATE = re.compile(r"\.factory/(?:stories/(?P<key>[A-Z][A-Z0-9-]*)/(?:story|tasks/(?P<task>[A-Z0-9][A-Z0-9-]*))"
                   r"|fixes/(?P<fix>[a-z0-9][a-z0-9-]*))\.json")
BOOKKEEPING = (".factory/", "plans/")
DOC_EXCLUDES = [f":(exclude,glob){path}**" for path in (*BOOKKEEPING, ".forge/", "docs/")]
DOC_EXCLUDES += [":(exclude,glob,icase)**/*.md"]
DOC_EXCLUDES += [f":(exclude,glob,icase)**/*.{suffix}" for suffix in
                 ("png", "jpg", "jpeg", "gif", "svg", "webp", "avif", "ico", "bmp",
                  "tif", "tiff", "icns", "woff", "woff2", "ttf", "otf", "eot")]
BEGIN, END = "<!-- forge:begin -->", "<!-- forge:end -->"
SUMMARY = "<summary>Forge run details</summary>"
QUOTED_END = "&lt;!-- forge:end --&gt;"
MANAGED_BLOCK = re.compile(r"<!-- forge:begin -->.*?\n<!-- forge:end -->", re.S)
HISTORY_SECTION = re.compile(
    r"## How it went\r?\n(?P<content>.*?)(?=\r?\n(?:## |Proof list:|Before coding:|Functional check:|</details>|"
    r"<!-- forge:(?:runner-stop |end -->))|\Z)", re.S)


def replace_history(body: str, history: str) -> str:
    history = history.replace(END, QUOTED_END)

    def update(block: re.Match[str]) -> str:
        text = block[0].removesuffix(END).replace("\r\n", "\n").replace(END, QUOTED_END) + END
        section = HISTORY_SECTION.search(text)
        if section and SUMMARY in text:
            return text[:section.start()] + history + text[section.start() + len(section[0].rstrip("\n")):]
        if SUMMARY in text:
            return text.replace(SUMMARY, SUMMARY + "\n\n" + history, 1)
        if section:
            text = text[:section.start()] + text[section.end():]
        # Older bodies folded only findings, then printed history and proof below them.
        old = "<details>\n<summary>Dismissed and advisory findings</summary>"
        if old in text:
            text = text.replace(old, "## Dismissed and advisory findings", 1).replace("</details>", "", 1)
        start = re.search(r"(?m)^(?:## Dismissed and advisory findings|Proof list:|Before coding:|Functional check:)", text)
        index = start.start() if start else text.index(END)
        evidence = re.sub(r"\n{3,}", "\n\n", text[index:text.index(END)].strip())
        contents = history + ("\n\n" + evidence if evidence else "")
        return text[:index].rstrip() + f"\n\n<details>\n{SUMMARY}\n\n{contents}\n\n</details>\n" + END

    return MANAGED_BLOCK.sub(update, body, count=1)


def _repos_file() -> Path:
    config = os.environ.get("APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME")
    return Path(config or Path.home() / ("AppData/Roaming" if os.name == "nt" else ".config")) / "forge" / "repos"


def _retain_runs(runs: list[dict[str, Any]], identities: dict[int, dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Keep only runs whose owning process is still live."""
    retained = []
    for run in runs:
        recorded = run["process"]
        current = identities.get(recorded["pid"])
        if current is not None and ("started" not in recorded or "command" not in current
                                    or process_control._legacy_identity(recorded)
                                    or current["started"] == recorded["started"]):
            retained.append(run)
        elif run["kind"] != "test" and _running(run.get("forge"), identities):
            run["process"] = run["forge"]
            retained.append(run)
    return retained


def _normalize_runs(runs: list[dict[str, Any]]) -> None:
    for run in runs:
        if "id" not in run:
            root = Path(run["repo"]).resolve()
            run.update(id=str(uuid.uuid4()), legacy=True, repo_root=root.as_posix(), repo_name=root.name,
                       item=None, model=None, effort=None, joined_at=None,
                       started_at=run["agent"].get("started") if run["agent"] else None,
                       process=run["agent"] or run["forge"], output_path=None, progress=None)
        if run.get("legacy"):
            run["process"] = run["agent"] or run["forge"]


def live_lanes(top: Path) -> dict[str, dict[str, Any]]:
    """Read this repo's live machine-lane entries without relying on machine.py being imported."""
    path = _repos_file().parent / "agent-runs.json"
    try:
        runs = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(runs, list):
        return {}
    _normalize_runs(runs)
    pids = {process["pid"] for run in runs
            for process in (run.get("process"), run.get("forge"))
            if process and isinstance(process.get("pid"), int)}
    retained = _retain_runs(runs, _identities(pids))
    root = main_checkout(top).as_posix()
    return {entry["id"]: entry for entry in retained if entry.get("repo_root") == root}


def _release_native_work(top: Path, event: dict[str, Any]) -> None:
    path = _repos_file().parent / "agent-runs.json"
    if not path.is_file():
        return
    root = main_checkout(top).as_posix()
    with _one_at_a_time(path):
        try:
            runs = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError):
            return
        if not isinstance(runs, list):
            return
        released = [entry for entry in runs
                    if entry.get("native") and entry.get("kind") == "work"
                    and entry.get("repo_root") == root and entry.get("item") == event.get("item")
                    and (event["event"] == "item finished" or entry.get("round") == event.get("round"))]
        if not released:
            return
        released_ids = {id(entry) for entry in released}
        remaining = [entry for entry in runs if id(entry) not in released_ids]
        temp = path.with_suffix(".new")
        temp.write_text(json.dumps(remaining), encoding="utf-8")
        os.replace(temp, path)
    for entry in released:
        if entry.get("item") and entry.get("checkout_root"):
            with suppress(OSError, subprocess.SubprocessError):
                record_event(Path(entry["checkout_root"]), entry["item"], "lane left",
                             lane_id=entry["id"], kind=entry["kind"], lane="agents",
                             round=entry.get("round"), end_known=True)


def _agy_key(path: Path) -> str:
    return hashlib.sha256(os.fsencode(path.resolve())).hexdigest()[:12]


def _agy_data_folder(top: Path) -> Path:
    common = forge_dir(top).parent
    main = common.parent if common.name == ".git" else top
    default = Path.home() / ".local/share"
    for data in (Path(os.environ.get("XDG_DATA_HOME") or default), default):
        folder = (data / "forge" / "antigravity" / _agy_key(main)).resolve()
        if not any((parent / ".git").exists() for parent in (folder, *folder.parents)):
            return folder
    raise ValueError("Forge needs an Antigravity data folder outside Git checkouts")


def _remove_readonly(remove, path, error):
    if os.name != "nt" or not isinstance(error[1], PermissionError):
        raise error[1]
    os.chmod(path, stat.S_IWRITE)
    remove(path)


def _remove_agy_data(root: Path, paths) -> None:
    shared = os.environ.get("FORGE_BOX_AGY_PROFILE")
    shared = Path(shared).resolve() if shared else None
    for path in paths:
        with suppress(OSError):
            # Stay in this repo's data, even if a folder was replaced with a link.
            if path.resolve() == path and path.is_relative_to(root) and (
                    shared is None or not shared.is_relative_to(path) and not path.is_relative_to(shared)):
                shutil.rmtree(path, onerror=_remove_readonly)


def _item_branches(item: str) -> tuple[str, ...]:
    if "/" in item:
        return (f"task/{item.replace('/', '-')}",)
    if item[0].isupper():
        return (f"story/{item}",)
    return f"fix/{item}", f"forge/{item}"


def _branch_folder(main: Path, branch: str) -> Path:
    name = branch.removeprefix("task/").replace("/", "-")
    return main.parent / f"{main.name}-{name}"


def _clean_agy_item(top: Path, item: str, checkout: Path | None = None,
                    *, trees: dict[str, Path] | None = None) -> None:
    """Remove a finished item's Antigravity copies, private worker profile and work log."""
    from forge.workflows import plan_records

    if not ITEM.fullmatch(item):
        return
    with suppress(OSError, ValueError, subprocess.SubprocessError, Refused):
        root = _agy_data_folder(top)
        branches = _item_branches(item)
        if checkout is not None:
            folders = [checkout]
        else:
            current = trees if trees is not None else plan_records.worktrees(top)
            folders = [current[b] for b in branches if b in current]
        main = forge_dir(top).parent.parent
        folders.extend(_branch_folder(main, branch) for branch in branches)
        paths = [root / "review" / item, root / "read" / item,
                 *(root / "full" / _agy_key(folder) for folder in folders if folder != main)]
        if any(path.is_dir() for path in paths):
            _remove_agy_data(root, paths)
            work_log(top, item).unlink(missing_ok=True)


def _clean_agy_finished(top: Path, item: str, *, merged: bool,
                        trees_fn: Callable[[Path], dict[str, Path]] | None = None) -> None:
    """Clear Antigravity item data at the same finish points as its test output."""
    from forge.workflows import plan_records

    if not ITEM.fullmatch(item):
        return
    with suppress(OSError, ValueError, subprocess.SubprocessError, Refused):
        if not _agy_data_folder(top).is_dir():
            return
        landed = landed_ref(top)
        if plan_records.KEY.fullmatch(item):
            if plan_records.completed(top, item, landed).get("status") == "done":
                _clean_agy_item(top, item, trees=trees_fn(top) if trees_fn else None)
            return
        trees = (trees_fn or plan_records.worktrees)(top) if not merged else None
        if not (merged or item_merged(landed, item, top)
                or (trees or {}).keys() & _item_branches(item)):
            return
        _clean_agy_item(top, item, trees=trees_fn(top) if trees_fn else trees)
        if "/" in item:
            key, part = item.split("/")
            plan = plan_records.show(top, plan_records.plan_ref(top, key), f"plans/{key}.md") or ""
            parts = {row["id"] for row in plan_records.parse(plan)["tasks"]}
            if (part in parts and all(item_merged(landed, f"{key}/{other}", top)
                                      for other in parts - {part})):
                _clean_agy_item(top, key, trees=trees_fn(top) if trees_fn else trees)


def _clean_finished_test_output(top: Path, item: str) -> None:
    """Remove finished work's test output and Antigravity data independently of import order."""
    with suppress(OSError, ValueError, subprocess.SubprocessError, Refused):
        _clean_agy_finished(top, item, merged=True)
        folder = forge_dir(top)
        logs = {path.name for path in folder.glob("test-*.log")}
        results = {path.name: path.stem.removeprefix(prefix)
                   for prefix in ("test-results-", "replay-results-")
                   for path in folder.glob(f"{prefix}*.txt")}
        if not logs and not results:
            return
        active = {entry["item"] for entry in live_lanes(top).values()
                  if entry.get("kind") == "test" and entry.get("item")}
        if item in active:
            return
        event_log.clean_test_output(folder, item, active, set(), logs, results)


def when(value: Any) -> datetime | None:
    return _timestamp(value) if isinstance(value, str) else None


@functools.lru_cache(maxsize=8192)
def _timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except (AttributeError, TypeError, ValueError):
        return None


def _history(top: Path, item: str, base: str, previous: dict[str, Any],
             ref: str = "HEAD", *, state: dict[str, Any] | None = None,
             path: str = "", section: str = "", include_merged: bool = False,
             bind: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """Git owns earlier reviews; later dismissals replace that round's original result."""
    path = path or state_path(item)
    rounds = {}
    traversal = "--full-history" if include_merged else "--first-parent"
    for sha in git("rev-list", "--reverse", traversal, f"{base}..{ref}" if base else ref, "--", path,
                   cwd=top).split():
        saved = json.loads(git("show", f"{sha}:{path}", cwd=top))
        result = (saved.get(section, {}) if section else saved).get("review") or {}
        if result.get("commit"):  # one per round: two rounds at one commit differ in their findings
            if state is not None and bind is not None:
                bind(top, item, state, result)
            rounds[result["commit"], str(result.get("findings"))] = result
    if previous.get("commit"):
        if state is not None and bind is not None:
            bind(top, item, state, previous)
        rounds[previous["commit"], str(previous.get("findings"))] = previous
    return list(rounds.values())


def main_checkout(path: Path) -> Path:
    """Resolve the main checkout from Git's folder shared by all worktrees."""
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir",
                    cwd=path)).resolve().parent


def _identities(pids: set[int]) -> dict[int, dict[str, Any] | None]:
    """Observe each process once; POSIX can list the whole set with one ps call."""
    if os.name == "nt":
        return {pid: process_control.identity(pid) for pid in pids}
    if not pids:
        return {}
    done = run("env", "TZ=UTC", "LC_ALL=C", "LANG=C", "ps", "-ww", "-o",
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
    if not process:
        return False
    if identities is not None:
        current = identities.get(process["pid"])
        if "started" not in process:
            return current is not None
        if current is not None and ("command" not in current or process_control._legacy_identity(process)):
            return True
        return current is not None and current["started"] == process["started"]
    if "started" not in process:
        return process_control.identity(process["pid"]) is not None
    return process_control._alive(process) is not False


def lock_alive(lock: Path) -> bool | None:
    """A completed native round frees its lock even while its host session survives."""
    owner, saved = read_record(lock), read_record(lock.with_suffix(".json"))
    native = saved.get("native") or {}
    completed = not saved.get("pending") and (
            owner.get("native_run") and owner["native_run"] == native.get("native_run")
            or not owner.get("native_run") and not owner.get("saves_chat")
            and native.get("rounds") is not None and not saved.get("native_round")
            and native.get("session", "").endswith(f":{owner.get('pid')}:{owner.get('started')}"))
    return False if completed or not lock.is_file() else process_control._alive(owner)


def work_log(top: Path, item: str) -> Path:
    """The item's work log in `.git/forge/`, where its worker's progress goes."""
    return forge_dir(top) / f"work-{item.replace('/', '-')}.log"


def record_timing(top: Path, item: str, step: str, start: str, clock: float,
                  outcome: str, model: dict[str, str] | None = None, *,
                  worker_round: int | None = None, cause: str | None = None,
                  after_clean: bool | None = None, mechanical: bool | None = None) -> None:
    """Append a best-effort timing in the shared, uncommitted Git directory."""
    if worker_round is None:
        worker_round = (read_state(item, top) or {}).get("round", 0)
    # Timing is diagnostic. An unwritable Git directory must not fail the command.
    with suppress(OSError):
        event_log.record_timing(forge_dir(top), item, step, start, clock, outcome, model,
                                worker_round=worker_round, cause=cause,
                                after_clean=after_clean, mechanical=mechanical)


def record_event(top: Path, item: str, event: str, **fields: Any) -> str:
    """Write an occurrence once; consumers use its random id, never its text or timestamp."""
    identity = str(uuid.uuid4())
    if "round" not in fields:
        fields["round"] = (read_state(item, top) or {}).get("round", 0)
    line = {"id": identity, "item": item, "event": event, "at": now(), **fields}
    append(top, line)
    return identity


@contextmanager
def record_run(top: Path, item: str, kind: str, **fields: Any):
    """Keep starts and ends even for a run entirely between two board refreshes."""
    if kind == "ask":
        fields["checkout"] = top.resolve().as_posix()
    identity = record_event(top, item, "run start", kind=kind, **fields)
    result = {"outcome": "failed", "run_id": identity,
              **{key: fields[key] for key in ("family", "model", "effort") if fields.get(key)}}
    if "round" in fields:
        result["round"] = fields["round"]
    try:
        yield result
    finally:
        record_event(top, item, "run end", kind=kind, **result)


def append(top: Path, event: dict[str, Any]) -> None:
    folder = forge_dir(top)
    if event["event"] == "run start" and "process" not in event:
        process = process_control.identity(os.getpid()) or {"pid": os.getpid()}
        event["process"] = {key: process[key] for key in ("pid", "started") if key in process}
    if not event_log.append(folder, event):
        return
    if event["event"] == "item finished" or event["event"] == "run end" and event.get("kind") == "work":
        _release_native_work(top, event)
    if event["event"] == "item finished":
        _clean_finished_test_output(top, event["item"])


def record_progress(top: Path, item: str, run_id: str, **fields: Any) -> None:
    event_log.record_progress(forge_dir(top), item, run_id, **fields)


def attempt_ended(top: Path, lane_id: str) -> bool:
    """Keep the stop command's confirmed end when the test parent returns later."""
    return any(row.get("lane_id") == lane_id and row.get("event") == "test attempt end"
               for row in event_log.history_rows(forge_dir(top)))


def read(top: Path) -> list[dict[str, Any]]:
    folder = _common_path(top) / "forge"
    if not folder.is_dir():
        return []

    def interrupted(open_runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        identities = _identities({row["process"]["pid"] for row in open_runs})
        return [start for start in open_runs if not _running(start["process"], identities)]

    rows = event_log.read(folder, interrupted, command_fact("retained history", top, dict))
    # Keep the parent's interruption in history, but its child can still own a live test lane.
    interrupted_tests = {row.get("run_id") for row in rows if row.get("event") == "run end"
                         and row.get("kind") == "test" and row.get("end_known") is False}
    if interrupted_tests:
        live = {lane["run_id"] for lane in live_lanes(top).values()
                if lane.get("kind") == "test" and lane.get("run_id")}
        if running := interrupted_tests & live:
            return [row for row in rows if not (row.get("event") == "run end"
                    and row.get("end_known") is False and row.get("run_id") in running)]
    return rows


def _notify(title: str, body: str) -> bool | None:
    if os.name == "nt":
        return None
    if sys.platform == "darwin":
        cmd = [
            "osascript",
            "-e", "on run argv",
            "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
            "-e", "end run",
            title,
            body,
        ]
    else:
        cmd = ["notify-send", title, body]
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=15).returncode == 0
    except FileNotFoundError:
        return None
    except (OSError, subprocess.TimeoutExpired):
        return False
