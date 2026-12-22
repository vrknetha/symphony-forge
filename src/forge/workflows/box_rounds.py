"""Coordinate remote rounds and dispatch requests in an installed Forge guest."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from forge import codex
from forge.workflows import repo_runtime as repo
from forge.adapters import box
from forge.adapters.box import TURN_NAMES as TURN_NAMES, Request as Request, Result as Result
from forge.workflows import lane_state as machine


def record(top: Path, item: str, **fields: Any) -> None:
    codex._record(codex._item_file(top, item, ".json", "Build"), **fields)


def pending(top: Path, item: str) -> dict[str, Any] | None:
    if plan := pending_plan(top, item):
        return plan[1]
    return codex._json(codex._item_file(top, item, ".json", "Build")).get("box_round")


def pending_plan(top: Path, item: str) -> tuple[Path, dict[str, Any]] | None:
    for kind in ("Plan", "Build"):  # v1.2.58 saved planner rounds in threads/fix.
        path = codex._item_file(top, item, ".json", kind, create=False)
        saved = codex._json(path).get("box_round") or {}
        if saved.get("operation") == "plan":
            return path, saved
    return None


def require_recovered(top: Path, item: str) -> None:
    if found := pending(top, item):
        if found.get("operation") == "plan":
            raise repo.Refused(f"A plan turn on {found['host']} still needs to be collected.",
                               f"forge read {item}")
        raise repo.Refused(f"A build on {found['host']} still needs to be checked before using this branch.",
                           f"forge work {item}")


def candidate(top: Path, config: dict[str, Any], family: str, merge_first: str, *,
              operation: str = "work", paths: tuple[str, ...] = (),
              problems: list[str] | None = None, allow_busy: bool = False) -> dict[str, Any] | None:
    if config["boxes"] != "ssh":
        return None
    from forge.workflows import box_ssh_rounds

    saved = box.record(top)
    try:
        if not saved:
            raise box.ProviderError("setup", "this clone has no Linux machine set up")
        if merge_first or repo.git("status", "--porcelain", "-uall", "--no-renames", "--",
                                   *(f":(exclude,literal){path}" for path in paths), cwd=top):
            raise box.ProviderError("checkout", "this checkout has local changes or needs a merge")
        if any(line.startswith("160000 ") for line in repo.git("ls-files", "--stage", cwd=top).splitlines()):
            raise box.ProviderError("checkout", "this repo has submodules")
        capacity = box_ssh_rounds.ready(saved, config["version"], family, operation)
    except (box.ProviderError, OSError, repo.Refused) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        if allow_busy and isinstance(error, box.ProviderError) and error.code == "busy":
            return {**saved, "round_id": uuid.uuid4().hex, "tool": family, "operation": operation,
                    "busy": True, "busy_reason": reason,
                    "wait_reason": getattr(error, "wait_reason", "all worker places are in use")}
        action = "build" if operation == "work" else f"run this {TURN_NAMES[operation]}"
        if problems is None:
            print(f"Forge will {action} on this laptop because {reason}.", flush=True)
        else:
            problems.append(reason)
        return None
    return {**saved, **capacity, "round_id": uuid.uuid4().hex, "tool": family, "operation": operation}


def admit_remote(runs: list[dict[str, Any]], entry: dict[str, Any], remote: dict[str, Any],
                 admitted: Any) -> bool:
    """Atomically reserve an SSH host slot under the machine queue lock, preventing over-admission."""
    if entry["kind"] == "work" and "remote_size" in remote:
        active = set(remote.get("remote_active") or ())
        outstanding = sum(
            1 for run in runs
            if admitted(run) and run.get("provider") == "ssh"
            and run.get("host") == remote["host"] and run.get("remote_reserved")
            and run.get("round_id") not in active
        )
        if int(remote.get("remote_occupied") or 0) + outstanding >= int(remote["remote_size"]):
            return False
    entry.update({key: remote[key] for key in ("provider", "host", "round_id")})
    entry.update(free=True, admitted=True, remote_reserved=entry["kind"] == "work")
    return True


def update_wait_state(mine: dict[str, Any], entry: dict[str, Any], *, kind: str, admitted: bool,
                      low_memory: bool, high_load: bool, backlog: bool, remote_wait: Any) -> None:
    """Record or clear the shared destination and reason on a waiting lane entry."""
    if admitted:
        for key in ("remote_host", "wait_destination", "wait_reason"):
            mine.pop(key, None)
            entry.pop(key, None)
        return
    from forge.workflows import lane_state as workqueue

    remote_host = mine.get("remote_host")
    remote_reason = getattr(remote_wait, "wait_reason", None) if remote_host and remote_wait is not None else None
    mine["wait_destination"], mine["wait_reason"] = workqueue.wait_details(
        kind, low_memory=low_memory, high_load=high_load, backlog=backlog,
        remote_host=remote_host, remote_reason=remote_reason)


def enter_work_slot(holding: contextlib.ExitStack, top: Path, item: str, chosen: dict[str, str],
                    remote: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Wait for local or remote capacity when the SSH host is busy, deciding once under lock."""
    if not remote:
        admission = holding.enter_context(machine.agent_slot(
            top, "work", item, chosen.get("model"), chosen.get("effort")))
        return admission, None
    from forge.workflows import box_ssh_rounds

    watcher = box_ssh_rounds.capacity_watcher(remote)
    immediate = None if remote.get("busy") else remote
    admission = holding.enter_context(machine.agent_slot(
        top, "work", item, chosen.get("model"), chosen.get("effort"),
        remote=immediate, remote_wait=watcher))
    if admission.get("provider") == "ssh":
        return admission, {key: value for key, value in remote.items()
                           if key not in ("busy", "busy_reason", "wait_reason",
                                          "remote_size", "remote_occupied", "remote_active")}
    reason = remote.get("busy_reason") or f"{remote['host']} is busy"
    print(f"Forge will build on this laptop because {reason}.", flush=True)
    return admission, None


def adopt_native_hold(holding: contextlib.ExitStack, top: Path, item: str, kind: str,
                      chosen: dict[str, str], admission: dict[str, Any]) -> dict[str, Any]:
    """Hand an already-held work lock and admitted local slot to the native session in place."""
    from forge import round_notes
    from forge.workflows import native_offer as native

    owner = native.session()
    owner["process"]["native_run"] = str(uuid.uuid4())
    lock = codex._item_file(top, item, ".lock", kind)
    with codex._one_at_a_time(lock):
        current = codex._json(lock)
        process = {**owner["process"],
                   "note_round": current.get("note_round") or uuid.uuid4().hex,
                   "note_phase": current.get("note_phase") or "starting",
                   "notes": current.get("notes") if isinstance(current.get("notes"), list) else []}
        owner["process"] = process
        temp = lock.with_suffix(".new")
        temp.write_text(json.dumps(process), encoding="utf-8")
        temp.replace(lock)

    @contextlib.contextmanager
    def _release_on_error() -> Any:
        try:
            yield
        except BaseException:
            with codex._one_at_a_time(lock):
                if round_notes.owned(lock, owner["process"]):
                    lock.unlink(missing_ok=True)
            raise

    holding.enter_context(_release_on_error())
    machine.adopt_native(admission, owner, chosen)
    return owner


def fallback_work_slot(holding: contextlib.ExitStack, top: Path, item: str, kind: str,
                       chosen: dict[str, str], admission: dict[str, Any], *, is_native: bool,
                       on_codex: bool, building: str, reacquire: bool) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Preserve an admitted local slot across native handoff, or reacquire one after prepare failure."""
    from forge.workflows import native_offer as native

    if reacquire:
        holding.close()
    if is_native:
        print(building, flush=True)
        if reacquire:
            return holding.enter_context(native.hold(top, item, kind, chosen))
        return adopt_native_hold(holding, top, item, kind, chosen, admission), admission
    if reacquire:
        holding.enter_context(codex.hold(top, item, kind, notes=True))
        admission = holding.enter_context(machine.agent_slot(
            top, "work", item, chosen["model"], chosen["effort"]))
        codex.recover(top, item) if on_codex else print(building, flush=True)
    elif not on_codex:
        print(building, flush=True)
    return None, admission


def prepare(top: Path, remote: dict[str, Any]) -> dict[str, Any] | None:
    from forge.workflows import box_ssh_rounds

    saved = {**remote, "source": repo.git("rev-parse", "HEAD", cwd=top),
             "branch": repo.current_branch(top)}
    try:
        saved["base"] = box_ssh_rounds.prepare(top, saved)
    except (box.ProviderError, OSError, subprocess.CalledProcessError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        operation = saved["operation"]
        label = "build" if operation == "work" else TURN_NAMES[operation]
        action = "build" if operation == "work" else f"run this {label}"
        print(f"Forge will {action} on this laptop because it could not send the {label} to {saved['host']}: {reason}.",
              flush=True)
        return None
    return saved


def run(top: Path, request: Request, saved: dict[str, Any], admission: dict[str, Any]) -> Result:
    launch(top, request, saved, admission, f"forge work {request.item} to check the round and bring back its commits")
    result = recover(top, request.item)
    assert result is not None
    return result


def launch(top: Path, request: Request, saved: dict[str, Any], admission: dict[str, Any], retry: str,
           *, log_path: Path | None = None) -> None:
    from forge.workflows import box_ssh_rounds

    kind = "Plan" if request.operation == "plan" else "Build"
    codex._record(codex._item_file(top, request.item, ".json", kind),
                  box_round=saved, round_location=saved["host"])
    path = log_path or repo.work_log(top, request.item)
    admission["output_path"] = path.as_posix()
    try:
        with path.open("w" if log_path else "a", encoding="utf-8", buffering=1) as log:
            def emit(line: str) -> None:
                log.write(line)
                print(line, end="", flush=True, file=sys.stderr if log_path else sys.stdout)
                if log_path and line.strip():
                    repo.record_progress(top, request.item, request.inputs["run_id"], step=" ".join(line.split()))

            box_ssh_rounds.launch(request, saved, lambda pid: machine.started(admission, pid), emit)
    except (box.ProviderError, OSError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        label = "build" if request.operation == "work" else TURN_NAMES[request.operation]
        raise repo.Refused(f"Forge lost contact with the {label} on {saved['host']}: {reason}.", retry) from error
    machine.finish_remote(admission)


def _file_bytes(top: Path, name: str) -> str | None:
    path = top / name
    if path.parent.resolve() != top.resolve() / Path(name).parent:
        raise ValueError(f"Forge expected a regular directory at {path.parent}.")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError(f"Forge expected a regular file at {path}.")
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _replace(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        staged.write_bytes(data)
        staged.chmod(stat.S_IMODE(path.lstat().st_mode) if path.exists() else 0o644)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def _receipt(request: Request) -> str:
    return hashlib.sha256(json.dumps(asdict(request), sort_keys=True).encode("utf-8")).hexdigest()


def _guest_event_ids(top: Path) -> set[str]:
    from forge.state import event_log as state_event_log

    return {
        row["id"]
        for row in state_event_log.history_rows(repo.forge_dir(top))
        if isinstance(row.get("id"), str)
    }


def _collect_usage(top: Path, item: str, activity: str, before_ids: set[str]) -> list[dict[str, Any]]:
    from forge import run_usage
    from forge.state import event_log as state_event_log

    new_rows = [
        row for row in state_event_log.history_rows(repo.forge_dir(top))
        if row.get("id") not in before_ids
        and row.get("event") == run_usage.EVENT
        and row.get("item") == item
        and row.get("activity") == activity
    ]
    receipts = run_usage.attempts(new_rows, item=item)
    for receipt in receipts:
        receipt.pop("starter", None)
    return receipts


def _sanitize_receipt(raw: Any, item: str, activity: str, starter_name: str | None) -> dict[str, Any] | None:
    from forge import run_usage

    if not isinstance(raw, dict):
        return None
    attempt_id = raw.get("attempt_id")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        return None
    if raw.get("activity") != activity or raw.get("item") not in (None, item):
        return None
    return run_usage.build_receipt(
        item,
        activity,
        attempt_id=attempt_id,
        run_id=raw.get("run_id"),
        family=raw.get("family"),
        model=raw.get("model"),
        starter_name=starter_name,
        billing=raw.get("billing") or "unknown",
        started_at=raw.get("started_at"),
        ended_at=raw.get("ended_at"),
        duration_seconds=raw.get("duration_seconds"),
        status=raw.get("status") or "unknown",
        role=raw.get("role"),
        thread_id=raw.get("thread_id"),
        parent_attempt_id=raw.get("parent_attempt_id"),
        tokens=raw,
    )


def _import_usage(top: Path, item: str, saved: dict[str, Any], result: Result | None, *,
                  round_number: int | None = None) -> None:
    from forge import run_usage
    from forge.state import event_log as state_event_log

    activity = {"work": "build", "read": "read"}.get(saved.get("operation") or "")
    if activity is None:
        return
    laptop_starter = run_usage.starter(top)
    incoming = result.usage if result is not None and isinstance(result.usage, list) else []
    sanitized = [
        receipt for raw in incoming
        if (receipt := _sanitize_receipt(raw, item, activity, laptop_starter)) is not None
    ]
    if not sanitized:
        round_id = saved.get("round_id")
        if not isinstance(round_id, str) or not round_id:
            return
        outcome = result.outcome if result is not None and result.outcome in run_usage.TERMINAL_STATUSES else "failed"
        sanitized = [run_usage.build_receipt(
            item,
            activity,
            attempt_id=f"remote:{round_id}",
            family=saved.get("tool"),
            starter_name=laptop_starter,
            billing="unknown",
            status=outcome,
            role="primary",
        )]
    existing = {
        row["attempt_id"]: row
        for row in run_usage.attempts(state_event_log.history_rows(repo.forge_dir(top)), item=item)
    }
    for receipt in sanitized:
        attempt_id = receipt["attempt_id"]
        previous = existing.get(attempt_id)
        if previous is not None and run_usage._merge_receipt(previous, receipt) == previous:
            continue
        run_usage.record_attempt(top, receipt, round_number=round_number)
        existing[attempt_id] = receipt if previous is None else run_usage._merge_receipt(previous, receipt)


def plan_turn(top: Path, item: str, config: dict[str, Any], family: str, chosen: dict[str, str],
              prompt: str, paths: tuple[str, ...]) -> str | None:
    require_recovered(top, item)
    remote = candidate(top, config, family, "", operation="plan", paths=paths)
    if remote is None or (saved := prepare(top, remote)) is None:
        return None
    return prepared_round(top, item, saved, chosen, prompt, paths, f"forge read {item}")


def recover_plan(top: Path, item: str, path: Path, saved: dict[str, Any]) -> str:
    from forge.workflows import box_ssh_rounds

    retry = f"forge read {item}"
    result = box_ssh_rounds.prepared_result(saved, retry)
    request = box_ssh_rounds.plan_request(saved, retry)
    if (request.operation != "plan" or request.item != item or request.source != saved["source"]
            or request.base != saved["base"] or request.tool != saved["tool"]
            or request.inputs.get("round_id") != saved["round_id"]
            or not isinstance(request.inputs.get("files"), dict)
            or request.inputs["files"].keys() != {f"plans/{item}.md", f"plans/{item}.read.md"}):
        raise repo.Refused("Forge received an unexpected request for this plan turn.", retry)
    return _finish_prepared(top, path, saved, request, result, retry)


def clear_prepared(top: Path, item: str, operation: str, retry: str) -> None:
    from forge.workflows import box_ssh_rounds

    if previous := pending(top, item):
        if previous.get("operation") != operation:
            require_recovered(top, item)
        # An interrupted caller no longer owns the result. Start with the current draft.
        box_ssh_rounds.prepared_result(previous, retry, discard=True)
        record(top, item, box_round=None)
        box_ssh_rounds.cleanup(previous)


def prepared_round(top: Path, item: str, saved: dict[str, Any], chosen: dict[str, str], prompt: str,
                   paths: tuple[str, ...], retry: str, *,
                   read_inputs: tuple[int, bytes, str] | None = None) -> str:
    from forge.workflows import box_ssh_rounds

    operation, family = saved["operation"], saved["tool"]
    files = {name: _file_bytes(top, name) for name in paths}
    changed = "The plan, notes or story branch changed during the Linux turn. Forge kept the local version."
    read_round = None
    if read_inputs is not None:
        read_round, plan, notes = read_inputs
        saved_notes = base64.b64decode(files[paths[1]] or "").decode("utf-8")
        if (files[paths[0]] != base64.b64encode(plan).decode("ascii")
                or saved_notes.replace("\r\n", "\n").replace("\r", "\n") != notes):
            raise repo.Refused(changed, retry)
    request = Request(operation, item, family, chosen.get("model", ""), chosen.get("effort", ""),
                      saved["source"], saved["base"],
                      {"round_id": saved["round_id"], "prompt": prompt, "files": files,
                       **({"read_round": read_round} if read_round is not None else {})})
    with machine.agent_slot(top, "read" if read_round is not None else "work", item, **chosen,
                            read_round=read_round, remote=saved) as admission:
        launch(top, request, saved, admission, retry)
        result = box_ssh_rounds.prepared_result(saved, retry)
    path = codex._item_file(top, item, ".json", "Plan" if operation == "plan" else "Build")
    return _finish_prepared(top, path, saved, request, result, retry)


def _finish_prepared(top: Path, path: Path, saved: dict[str, Any], request: Request,
                     result: Result | None, retry: str) -> str:
    from forge.workflows import box_ssh_rounds

    operation, files = request.operation, request.inputs["files"]
    label = TURN_NAMES[operation]
    expected_receipt = _receipt(request)
    associated = (
        result is not None
        and result.receipt == expected_receipt
        and result.head == request.source
    )
    missing_result = (
        result is not None
        and not result.receipt
        and not result.head
        and result.usage is None
    )
    if operation == "read" and result is not None:
        if associated and result.outcome != "not_started":
            _import_usage(top, request.item, saved, result, round_number=request.inputs.get("read_round"))
        elif missing_result:
            _import_usage(top, request.item, saved, None, round_number=request.inputs.get("read_round"))
    if (result is None or result.outcome != "completed" or result.receipt != expected_receipt
            or result.head != request.source or not isinstance(result.output, str)
            or not isinstance(result.files, dict) or not result.files.keys() <= files.keys()
            or (operation == "read" and (result.files or result.uncommitted))):
        raise repo.Refused(f"Forge received an unexpected result for this {label}.", retry)
    try:
        edits = {name: base64.b64decode(content, validate=True) for name, content in result.files.items()}
        for data in edits.values():
            data.decode("utf-8")
    except (TypeError, ValueError) as error:
        raise repo.Refused(f"Forge received an invalid file for this {label}.", retry) from error
    if (repo.git("rev-parse", "HEAD", cwd=top) != request.source
            or repo.current_branch(top) != saved["branch"]
            or any(_file_bytes(top, name) != content for name, content in files.items())):
        codex._record(path, box_round=None)
        box_ssh_rounds.cleanup(saved)
        raise repo.Refused(
            "The plan, notes or story branch changed during the Linux turn. Forge kept the local version.", retry)
    for name, data in edits.items():
        _replace(top / name, data)
    codex._record(path, box_round=None)
    box_ssh_rounds.cleanup(saved)
    return result.output


def read_candidate(top: Path, item: str, config: dict[str, Any], here: str, recorded: str,
                   paths: tuple[str, ...], retry: str) -> dict[str, Any] | None:

    if pending(top, item):
        with codex.hold(top, item, "Grill"):
            clear_prepared(top, item, "read", retry)
    if config["boxes"] != "ssh":
        return None
    problems: list[str] = []
    remote = None

    def available(family: str) -> bool:
        nonlocal remote
        remote = candidate(top, config, family, "", operation="read", paths=paths, problems=problems)
        return remote is not None

    from forge.workflows import agent_tools

    agent_tools.read_family(config, here, recorded, available)
    if remote is not None:
        return prepare(top, remote)
    if problems:
        print("Forge will run this cold read on this laptop because "
              + "; ".join(dict.fromkeys(problems)) + ".", flush=True)
    return None


def review_attempt(top: Path, tree: Path, item: str, remote: dict[str, Any],
                   source: str, base: str, diff_base: str, model: dict[str, str],
                   paths: tuple[str, ...], log: Path, run_id: str) -> dict[str, Any] | None:
    from forge.workflows import box_ssh_rounds

    saved = {**remote, "round_id": uuid.uuid4().hex}
    retry = f"run forge close {item} to check the review and try again"
    clear_prepared(top, item, "review", retry)
    branch = repo.current_branch(top)
    try:
        start = repo.git("merge-base", diff_base, "HEAD", cwd=tree)
        snapshot_base, snapshot = box_ssh_rounds.prepare_review(tree, saved, start)
    except (box.ProviderError, OSError, subprocess.CalledProcessError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        print(f"Forge will run this review on this laptop because it could not send the review "
              f"to {saved['host']}: {reason}.", flush=True)
        return None
    request = Request("review", item, saved["tool"], model.get("model", ""), model.get("effort", ""),
                      source, base, {"snapshot": snapshot, "snapshot_base": snapshot_base,
                                     "run_id": run_id, "files": {name: _file_bytes(tree, name) for name in paths}})
    with machine.agent_slot(top, "review", item, request.model, request.effort, remote=saved) as admission:
        launch(top, request, saved, admission, retry, log_path=log)
        result = box_ssh_rounds.prepared_result(saved, retry)
    if (result is None or result.outcome != "completed" or result.receipt != _receipt(request)
            or result.head != snapshot or result.files or result.uncommitted
            or not isinstance(result.review, dict)
            or repo.current_branch(top) != branch
            or repo.git("rev-parse", "HEAD", cwd=top) != source):
        raise repo.Refused("Forge received a review for an unexpected snapshot or branch.", retry)
    record(top, item, box_round=None)
    box_ssh_rounds.cleanup(saved)
    return result.review


def recover(top: Path, item: str) -> Result | None:
    """Check and collect under the item lock, before merging the default branch."""
    saved = pending(top, item)
    if not saved:
        return None
    if saved.get("operation") == "plan":
        require_recovered(top, item)
    if saved.get("operation") == "review":
        clear_prepared(top, item, "review", f"forge close {item}")
        return None
    from forge.workflows import box_ssh_rounds

    host = saved["host"]
    retry = f"forge work {item}"
    try:
        result, ref = box_ssh_rounds.collect(top, saved)
    except (box.ProviderError, OSError) as error:
        reason = error.message if isinstance(error, box.ProviderError) else str(error)
        raise repo.Refused(f"Forge cannot collect the build on {host}: {reason}.", retry) from error
    git = repo.git
    head = git("rev-parse", "HEAD", cwd=top)
    if (git("rev-parse", ref, cwd=top) != result.head
            or repo.run("git", "merge-base", "--is-ancestor", saved["source"], ref, cwd=top).returncode):
        raise repo.Refused(f"The build on {host} returned an unexpected commit. Forge kept it in {ref}.",
                           f"check {top} before running {retry}")
    _import_usage(top, item, saved, result)
    if (repo.current_branch(top) != saved["branch"]
            or repo.run("git", "merge-base", "--is-ancestor", ref, head, cwd=top).returncode
            and (git("status", "--porcelain", "-uall", cwd=top)
                 or repo.run("git", "merge", "--ff-only", "--no-overwrite-ignore", ref, cwd=top).returncode)):
        raise repo.Refused(f"Forge kept the build from {host} in {ref} because it could not update {top} safely.",
                           f"resolve the changes there, then run {retry}")
    if result.uncommitted:
        print(f"The build left uncommitted changes on {host} in {box_ssh_rounds.folder(saved)}/worktree:\n"
              f"{result.uncommitted}", flush=True)
    record(top, item, box_round=None)
    if not result.uncommitted:
        box_ssh_rounds.cleanup(saved)
    return result


NUDGING = "The worker left changes uncommitted, so Forge asks it once to follow its test instructions and commit."


def _dirty_after_restore(top: Path, item: str, state: dict[str, Any]) -> bool:
    from forge.workflows import run_records, task_records as task

    task._restore_settings(item, top, state)
    return repo.merge_open(top) or bool(run_records._git_status(top, "-uall"))


def execute(request: Request, top: Path) -> Result:
    """Run the requested operation with the existing tool driver."""
    from forge.workflows import agent_tools, antigravity, run_records, task_records as task

    if request.operation not in ("work", *TURN_NAMES) or request.tool not in repo.FAMILIES:
        raise ValueError("This Forge installation cannot run the requested operation and tool.")
    if request.operation == "review":
        return _review(request, top)
    git = repo.git
    if (git("rev-parse", "HEAD", cwd=top) != request.source
            or git("rev-parse", f"origin/{repo.default_branch(top)}", cwd=top) != request.base):
        raise ValueError("The checkout does not match its requested commits.")
    if request.operation == "plan":
        return _plan(request, top)
    if request.operation == "read":
        return _read(request, top)
    item, inputs = request.item, request.inputs
    brief = inputs["brief"].replace("{forge-checkout}", top.as_posix()).replace(
        "{forge-install}", Path(__file__).resolve().parents[1].as_posix())
    if "{forge-related-tests}" in brief:
        path = codex._item_file(top, item, ".related-tests.txt", "Build")
        path.write_text(inputs["related_tests"], encoding="utf-8")
        brief = brief.replace("{forge-related-tests}", path.as_posix())
    state = repo.read_state(item, top) or {}
    options = {"design": inputs["design"], "model": request.model, "effort": request.effort}
    final = ""
    before_ids = _guest_event_ids(top)
    with machine.agent_slot(top, "work", item, request.model, request.effort):
        try:
            if request.tool == "codex":
                first = codex.run(top, item, inputs["kind"], inputs["name"], brief, "full-access",
                                  approval=inputs["approval"], note=inputs["note"],
                                  usage_activity="build", **options)
                outcome = "completed" if first["status"] == "completed" else "failed"
                output = (first.get("text") or "") if outcome == "completed" else ""
            else:
                kind = inputs["kind"]
                budget = repo.subagent_budget(repo.config(top), "build" if inputs["design"] else kind.lower())
                models = ["--model", request.model, "--effort", request.effort]
                chosen = {"model": request.model, "effort": request.effort}
                output = agent_tools._session_round(item, top, brief, None, models, None, None, None,
                                                    budget, None, family=request.tool, chosen=chosen, kind=kind)
                outcome = "completed"
            if outcome == "completed" and _dirty_after_restore(top, item, state):
                print(NUDGING, flush=True)
                nudge = run_records.commit_nudge(top, request.source)
                if request.tool == "codex":
                    again = codex.run(top, item, inputs["kind"], inputs["name"], nudge,
                                      "full-access", first["conversation"], "", inputs["approval"],
                                      usage_activity="build", usage_role="nudge", **options)
                    if again["status"] == "completed":
                        final = (again.get("text") or "").strip()
                    else:
                        outcome = "failed"
                else:
                    session = codex.record(top, item)[request.tool]["id"]
                    final = (antigravity._agy_turn(item, top, nudge, chosen, kind, session, usage_role="nudge")
                             if request.tool == "antigravity"
                             else agent_tools._run(item, top, nudge, models, budget, resume=session, usage_role="nudge"))
            repo.require_finished_merge(top, item)
        except (repo.Refused, OSError) as error:
            print(str(error), flush=True)
            outcome, output = "failed", ""
        finally:
            if not repo.merge_open(top):
                task._restore_settings(item, top, state)
    usage = _collect_usage(top, item, "build", before_ids)
    return Result(outcome, output,
                  git("rev-parse", "HEAD", cwd=top),
                  git("status", "--porcelain", "-uall", cwd=top), final, usage=usage)


def _planner(key: str, folder: Path, family: str, cfg: dict, chosen: dict, prompt: str) -> str:
    from forge.workflows import agent_tools, roles

    kind = roles.ROLES["planner"][0]
    driver = agent_tools.tool(family)
    if family == "claude":
        models = ["--model", chosen["model"], "--effort", chosen["effort"]]
        return driver.start(folder, key, prompt, models=models, budget=repo.subagent_budget(cfg, kind))
    if family == "antigravity":
        return driver.start(folder, key, prompt, chosen=chosen, kind=kind)
    result = driver.start(folder, key, prompt, kind="Build", name=f"Plan · {key}",
                          usage_activity=None, **chosen)
    if result["status"] != "completed":
        raise ValueError(f"The planner's turn ended with status {result['status']}.")
    return result["text"] or ""


def _plan(request: Request, top: Path) -> Result:
    from forge.workflows import plan_records as story

    item = request.item
    paths = (f"plans/{item}.md", f"plans/{item}.read.md")
    files = request.inputs["files"]
    if not story.KEY.fullmatch(item) or files.keys() != set(paths) or files[paths[0]] is None:
        raise ValueError("Forge received unexpected plan paths.")
    _overlay(top, files)
    with machine.agent_slot(top, "work", item, request.model, request.effort):
        output = _planner(item, top, request.tool, repo.config(top),
                          {"model": request.model, "effort": request.effort}, request.inputs["prompt"])
    edits = {}
    for name, content in files.items():
        current = _file_bytes(top, name)
        if current is None and content is not None:
            raise ValueError(f"The planner removed {name}.")
        if current != content:
            edits[name] = current
    return Result("completed", output, repo.git("rev-parse", "HEAD", cwd=top), "",
                  receipt=_receipt(request), files=edits)


def _review(request: Request, top: Path) -> Result:
    from forge import antigravity
    from forge.adapters import autoreview
    from forge.workflows import autoreview as autoreview_usage, review_records as review

    item, inputs = request.item, request.inputs
    base, head, files = inputs["snapshot_base"], inputs["snapshot"], inputs["files"]
    if (not repo.ITEM.fullmatch(item) or autoreview.STANDARDS not in files
            or any(name != autoreview.STANDARDS and not (
                Path(name).parent.as_posix() == "forge-screens" and Path(name).suffix == ".png"
            ) for name in files)):
        raise ValueError("Forge received unexpected review paths.")
    git = repo.git
    with tempfile.TemporaryDirectory(prefix="forge-review-") as folder:
        tmp = Path(folder)
        with antigravity.clean_git(tmp):
            if (git("rev-parse", "--verify", f"{head}^", cwd=top) != base
                    or git("rev-list", "--count", head, cwd=top) != "2"):
                raise ValueError("The review snapshot does not match its requested commits.")
            git("checkout", "-q", "--detach", head, cwd=top)
            git("rm", "-r", "-f", "-q", "--ignore-unmatch", "--", autoreview.STANDARDS, cwd=top)
            _overlay(top, files)
        out = tmp / "review.json"
        argv, env = autoreview.command(review.helper(), tmp, top, out, base, top, item,
                                       request.tool, {"model": request.model, "effort": request.effort}, False,
                                       antigravity_script=Path(__file__).resolve().parents[1] / "review_process.py")
        selected: dict[str, str] = {}
        with machine.agent_slot(top, "review", item, request.model, request.effort):
            try:
                code, last, raw = autoreview_usage.capture(argv, top, out, selected, top, item,
                                                           env={**os.environ, **env} if env else None)
            except repo.Refused as error:
                result = {"refused": str(error)}
            else:
                result = {"code": code, "last": last, "raw": raw, "selected": selected,
                          "spent": autoreview_usage.spent(tmp / autoreview.SPENT)}
    return Result("completed", "", git("rev-parse", "HEAD", cwd=top), "", receipt=_receipt(request), review=result)


def _overlay(top: Path, files: dict[str, str | None]) -> None:
    for name, content in files.items():
        if _file_bytes(top, name) != content:
            if content is None:
                (top / name).unlink()
            else:
                (top / name).parent.mkdir(parents=True, exist_ok=True)
                _replace(top / name, base64.b64decode(content, validate=True))


def _read(request: Request, top: Path) -> Result:
    from forge import antigravity
    from forge.adapters import review_process
    from forge.workflows import codex_records as records, plan_records as story

    item, files = request.item, request.inputs["files"]
    doc = next((Path(name) for name in files if not name.endswith(".read.md")), Path())
    decision = doc.name.split("-", 1)
    allowed = (doc.as_posix() == f"plans/{item}.md" if story.KEY.fullmatch(item) else
               records.SLUG.fullmatch(item) and (
                   doc.as_posix() == f"docs/specs/{item}.md" or
                   (doc.parent.as_posix() == "docs/decisions" and len(decision) == 2
                    and len(decision[0]) == 4 and decision[0].isascii() and decision[0].isdigit()
                    and doc.name in (f"{item}.md", f"{decision[0]}-{item}.md"))))
    if not allowed or files.keys() != {doc.as_posix(), doc.with_suffix(".read.md").as_posix()} or (
            files[doc.as_posix()] is None):
        raise ValueError("Forge received unexpected cold-read paths.")
    agy = request.tool == "antigravity"
    outcome, output = "completed", ""
    started = False
    before_ids: set[str] = set()
    usage: list[dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory() as tmp, (
                antigravity.clean_git(Path(tmp), checkout=top) if agy else contextlib.nullcontext()):
            if agy:
                antigravity.require_unfiltered(top, list(files))
            _overlay(top, files)
            before = review_process.snapshot(top, isolated=True)
            before_ids = _guest_event_ids(top)
            with machine.agent_slot(top, "read", item, request.model, request.effort,
                                    read_round=request.inputs["read_round"]):
                started = True
                output = _reader_output(request, top)
            if (review_process.snapshot(top, isolated=True) != before
                    or repo.git("rev-parse", story.landed_ref(top), cwd=top) != request.base
                    or any(_file_bytes(top, name) != content for name, content in files.items())):
                raise ValueError("The Linux reader changed its input files.")
    except (repo.Refused, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(str(error), flush=True)
        outcome, output = ("failed" if started else "not_started"), ""
    if started:
        usage = _collect_usage(top, item, "read", before_ids)
    return Result(outcome, output, repo.git("rev-parse", "HEAD", cwd=top), "",
                  receipt=_receipt(request), files={}, usage=usage)


def _reader_output(request: Request, top: Path) -> str:
    from forge import antigravity
    from forge.workflows import sdk_read as story

    item, prompt = request.item, request.inputs["prompt"]
    chosen = {key: value for key, value in {"model": request.model, "effort": request.effort}.items() if value}
    if request.tool == "codex":
        ran = codex.run(top, item, "Grill", f"Read · {item}"[:60], prompt, "read-only",
                        round_number=request.inputs["read_round"], usage_activity="read", **chosen)
        if ran["status"] != "completed":
            raise ValueError("Codex did not complete the cold read.")
        said = ran["text"] or ""
    else:
        if request.tool == "antigravity":
            done = antigravity.read(top, item, {"model": request.model, "effort": request.effort}, prompt, prompt)
        else:
            models = [value for key, choice in chosen.items() for value in (f"--{key}", choice)]
            done = story._sdk_read(top, item, models, prompt, prompt, None, "",
                                   request.inputs["read_round"], lambda _: None)
        done.check_returncode()
        said = done.stdout
    return story._repo_root_paths(said, {str(top), str(top.resolve())})


def main() -> None:
    if sys.argv[1:] == ["--version"]:
        from forge import __version__

        print(__version__)
    else:
        os.environ["FORGE_BOX_GUEST"] = "1"
        request = Request(**json.load(sys.stdin))
        with contextlib.redirect_stdout(sys.stderr):
            result = execute(request, Path.cwd())
        print(json.dumps(asdict(result)))


if __name__ == "__main__":
    main()
