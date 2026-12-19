"""Background runner: moves approved stories and started fixes to merge without an open chat."""
from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from forge import __version__, repo
from forge.workflows import close, codex, doctor, event_log, ideas, land, land_outcome, lane_state as machine, merge, native, nextstep, runner_batch, runner_claim, runner_log, runner_recovery, status_facts, stops, story, task, work_queue, workqueue

_SKIP_ENV = ("FORGE_NO_RUNNER", "FORGE_WORKER", "FORGE_RUNNER", "FORGE_BOX_GUEST", "CI")
_RESTART = 75
_PREVIOUS_PIN = "FORGE_RUNNER_PREVIOUS_PIN"
_POLL_INITIAL = 60.0
_POLL_CAP = 1800.0
_POLL_MAX_AGE = 86400.0
_DISK_RETRY = 300.0
_DISK_FULL = "No space left on device"
_UNPUBLISHED_PIN = re.compile(r"no version of symphony-forge==([\w.!+_-]+\b)")
_TRANSIENT_HTTP = re.compile(
    r"The requested URL returned error: 5\d\d|\bHTTP 50[234]\b|"
    r"\b502 Bad Gateway\b|\b503 Service Unavailable\b|\b504 Gateway Timeout\b",
    re.I,
)


def _state_dir() -> Path:
    return machine._repos_file().parent


def install_lock() -> Path:
    folder = _state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "install.lock"


def active() -> dict[str, Any]:
    """The live runner's identity, pause status and active polls."""
    info = _read_json(_state_dir() / "runner.json")
    return info if info.get("pid") and codex._alive(info) is not False else {}


def _allowed_repo(top: Path) -> bool:
    """Under pytest, refuse any repo outside the test's temp folder."""
    test_root = os.environ.get("FORGE_TEST_ROOT")
    if os.environ.get("PYTEST_CURRENT_TEST") and not test_root:
        return False
    if not test_root:
        return True
    try:
        return top.resolve().is_relative_to(Path(test_root).resolve())
    except (OSError, ValueError):
        return False


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _child_cmd(args: list[str], module: str = "cli", *, tree: Path | None = None) -> list[str]:
    python = [sys.executable]
    source = Path(__file__).resolve().parents[2]
    if tree is not None:
        if command := land.checkout_command(tree):
            python = [*command[:-1], "python"]
            source = tree / "src"
        elif (tree / "forge.toml").is_file():
            pin = repo._pin((tree / "forge.toml").read_text(encoding="utf-8"))
            default_pin = repo._pin(story.show(tree, story.landed_ref(tree), "forge.toml") or "")
            if repo.VERSION.fullmatch(pin) and pin != __version__ and not repo._older(pin, default_pin):
                python = ["uv", "run", "--no-project", "--with", f"symphony-forge=={pin}", "python", "-E"]
                source = None
    # Keep uv out of the worktree so it can be removed after a merge on Windows.
    setup = f"import os; os.chdir({str(tree)!r}); " if tree is not None else ""
    if source is not None:
        setup += f"import sys; sys.path.insert(0, {str(source)!r}); "
    code = f"{setup}from forge.{module} import main; raise SystemExit(main())"
    return [*python, "-c", code, *args]


def _runner_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CODEX_THREAD_ID")}
    if extra:
        env.update(extra)
    return env


def signal_wake() -> None:
    """Touch the runner's wake file so a sleeping runner runs a pass."""
    state_dir = _state_dir()
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "runner.wake").touch()
    except OSError:
        pass


def wake(cwd: Path) -> None:
    """Start the background runner, or nudge it if one is already alive."""
    if any(os.environ.get(name) for name in _SKIP_ENV):
        return
    try:
        top = machine.main_checkout(cwd)
    except Exception:
        return
    if not (top / "forge.toml").is_file() or not _allowed_repo(top):
        return
    machine.remember(top)
    if active():
        signal_wake()
        return
    _start_runner(top)


def _start_runner(top: Path) -> None:
    kwargs: dict[str, Any] = (
        {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt" else {"start_new_session": True})
    try:
        with install_lock().open("ab") as gate:
            if codex._try_lock(gate):
                try:
                    subprocess.Popen(_child_cmd([], "runner"), cwd=top, env=_runner_env(),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, **kwargs)
                finally:
                    codex._unlock(gate)
    except OSError:
        pass


def resume_after_install(top: Path) -> None:
    """Wake through the Forge on PATH, which may have replaced this process's release."""
    if any(os.environ.get(name) for name in _SKIP_ENV) or active() or not (forge := shutil.which("forge")):
        return
    try:
        # A read-only command wakes the runner even while the default branch still pins this release.
        subprocess.run([forge, "lanes"], cwd=top, env=_runner_env({_PREVIOUS_PIN: __version__}),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        wake(top)


def _local_started(top: Path) -> list[tuple[str, str, Path | None, dict[str, Any]]]:
    """Started, non-dropped local task/fix items (with or without a worktree)."""
    return work_queue.runner_local_started(top)


def _transient(text: str) -> bool:
    return (any(marker in text for marker in (*repo.NETWORK, repo.REFUSALS["no_github"][0], "cannot lock ref"))
            or bool(_TRANSIENT_HTTP.search(text)))


def _retry_wait(count: int) -> float:
    return float(os.environ.get("FORGE_NETWORK_RETRY_WAIT", "10")) * (3 ** count)


def _lock_free(top: Path, item: str, kind: str = "land") -> bool:
    lock_path = repo.forge_dir(top) / f"{kind}-{item.replace('/', '-')}.lock"
    try:
        with lock_path.open("ab") as handle:
            if not codex._try_lock(handle):
                return False
            codex._unlock(handle)
            return True
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise
        return False


def _log_append(top: Path, text: str) -> None:
    try:
        folder = repo.forge_dir(top)
        runner_log.append(folder, text)
        runner_log.retain(folder)
    except OSError:
        pass


def _spawn(top: Path, item: str, *, mode: str = "land",
           tree: Path | None = None, build_only: bool = False, pin: str = "",
           extra_env: dict[str, str] | None = None) -> tuple[subprocess.Popen[bytes], Path]:
    """Redirect the child's output to a file so it survives the runner."""
    env = _runner_env({"FORGE_RUNNER": "1", **(extra_env or {})})
    out_path = repo.forge_dir(top) / f"{mode}-{item.replace('/', '-')}-{os.getpid()}-{time.monotonic_ns()}.log"
    if mode == "land":
        env[land_outcome.REQUEST] = json.dumps([str(out_path.with_suffix(".result")), item])
        if pin:
            env[runner_batch.PIN] = pin
            tree = None  # An older item checkout may not enforce the batch pin.
        if build_only:
            env[land.BUILD_ONLY] = item
    module = {"plan": "planrun", "answer": "stops", "batch": "runner_batch"}.get(mode)
    mod_args = [item, pin] if mode == "plan" and pin else [pin if mode == "batch" else item]
    command = _child_cmd(mod_args, module, tree=tree) if module else _child_cmd(["land", item], tree=tree)
    with out_path.open("wb") as out:
        proc = subprocess.Popen(
            command, cwd=top, env=env,
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    return proc, out_path


def _collect_output(top: Path, item: str, out_path: Path) -> list[str]:
    try:
        raw = out_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise
        raw = ""
    try:
        out_path.unlink(missing_ok=True)
    except OSError:
        pass
    lines = raw.splitlines()
    if raw:
        _log_append(top, "".join(f"[{item}] {line}\n" for line in lines))
    return lines


def _wake_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def main() -> int:
    if os.environ.get("FORGE_BOX_GUEST"):
        return 0
    state_dir = _state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "runner.lock"
    with lock_path.open("ab") as lock:
        if not codex._try_lock(lock):
            return 0
        os.environ["FORGE_RUNNER"] = "1"
        info_path = state_dir / "runner.json"
        wake_path = state_dir / "runner.wake"
        info = codex.identity(os.getpid()) or {"pid": os.getpid()}
        try:
            result = _loop(wake_path, info_path, info)
        finally:
            try:
                info_path.unlink(missing_ok=True)
            except OSError:
                pass
            codex._unlock(lock)
    if result == _RESTART:
        _start_runner(Path.cwd())
        return 0
    return result


def _source_mtime() -> float:
    return max((_wake_mtime(path) for path in Path(__file__).resolve().parents[1].rglob("*.py")), default=0.0)


def _still_red(top: Path, item: str) -> bool:
    try:
        return bool(merge.red(top, item=item))
    except repo.Refused as error:  # GitHub did not answer: keep waiting and ask on the next pass
        _log_append(top, f"[runner] full run check failed: {error}\n")
        return True


def _ready_for_human(top: Path, item: str, tree: Path | None, state: dict[str, Any]) -> bool:
    return nextstep._item_readiness(item, state, tree or top)[0] == "ready" and close.merger(top, state) != "agent"


def _dependency_dropped(top: Path, item: str) -> bool:
    if "/" in item:
        return task._dropped(item.split("/", 1)[0], top, None) or task.part_removed(top, item)
    return nextstep.remote_state(top, item, f"fix/{item}").get("status") == "dropped"


def _item_dropped(top: Path, item: str) -> bool:
    tree = stops._worktree(top, item)
    if tree != top and (repo.read_state(item, tree) or {}).get("status") == "dropped":
        return True
    return _dependency_dropped(top, item)


def _loop(wake_path: Path, info_path: Path, runner_info: dict[str, Any]) -> int:
    from forge import github_watch, recovery as _recovery, runner_events
    from forge.workflows import mainred

    running: dict[tuple[Path, str], tuple[subprocess.Popen[bytes], Path, str]] = {}
    running_ready: set[tuple[Path, str]] = set()
    claimed_recoveries: dict[tuple[Path, str], tuple[str | None, bool, bool]] = {}
    batches: dict[Path, runner_batch.Batch] = {}
    answering: dict[tuple[Path, str], str] = {}
    already_merged: set[tuple[Path, str]] = set()
    quiet: set[tuple[Path, str]] = set()
    retries: dict[tuple[Path, str], float] = {}
    attempts: dict[tuple[Path, str], int] = {}
    resource_waits: dict[tuple[Path, str], tuple[str, float, float]] = {}
    disk = workqueue.DiskWaits(_DISK_FULL, _DISK_RETRY, _POLL_MAX_AGE,
                               lambda top: doctor.tidy_finished(top, all_prs=False), stops._notify, stops.ended)
    repo_retries: dict[Path, float] = {}
    stop_retries: dict[Path, float] = {}
    repo_attempts: dict[Path, int] = {}
    polling: dict[tuple[Path, str], dict[str, Any]] = {}
    seen_repos: set[Path] = set()
    woken: set[Path] = set()
    pass_needed: set[Path] = set()
    worked_repos: set[Path] = set()
    merged_by_repo: dict[Path, list[str]] = {}
    tidy_needed: set[Path] = set()
    pending_repos: set[Path] = set()
    recovered_repos, remote_scan_repos = set(), set()
    remote_checks: dict[Path, float] = {}
    remote_interval_env = os.environ.get("FORGE_RUNNER_PASS")
    remote_interval = float(remote_interval_env or "30")
    poll_initial = min(_POLL_INITIAL, remote_interval) if remote_interval_env is not None else _POLL_INITIAL
    poll_cap = min(_POLL_CAP, max(poll_initial * 4, remote_interval)) if remote_interval_env is not None else _POLL_CAP
    epoch = time.time() - time.monotonic()
    source_mtime = _source_mtime()
    last_wake = _wake_mtime(wake_path)
    pause_path = install_lock()
    previous_pin = os.environ.pop(_PREVIOUS_PIN, None)
    info_written = False
    disk_top = Path.cwd()
    repos_file = machine._repos_file()
    events = runner_events.EventWaiter()
    events.arm_runner(wake_path, repos_file, Path(__file__).resolve().parents[1],
                      on_error=lambda msg: _log_append(disk_top, msg))
    watches = github_watch.RunnerWatch(events, poll=poll_initial, max_poll=poll_cap, on_error=_log_append)

    def start_child(key: tuple[Path, str], proc: subprocess.Popen[bytes], out_path: Path, branch: str) -> None:
        running[key] = (proc, out_path, branch)
        events.watch_child(proc, tag=("child", *key))

    def lock_free_or_watch(top: Path, item: str, kind: str = "land") -> bool:
        if not _lock_free(top, item, kind):
            events.watch_lock(repo.forge_dir(top) / f"{kind}-{item.replace('/', '-')}.lock", tag=("lock", top))
            return False
        if kind == "land" and item != "all":
            lock = codex._item_file(top, item, ".lock", "Fix", create=False)
            if native.lock_alive(lock) is True:
                events.watch_worker_lock(lock, codex._json(lock), tag=("lock", top))
                if native.lock_alive(lock) is True:
                    return False
            events.unwatch_path(lock)
        return True

    def update_poll(key: tuple[Path, str], wait: dict[str, Any] | None) -> None:
        if wait is not None:
            polling[key] = wait
            if watch_branch := wait.get("branch") or wait.get("watch_branch"):
                watches.sync(*key, watch_branch, number=wait.get("number"))
        else:
            watches.unwatch(*key)
            if polling.pop(key, None) is None:
                return
        runner_info["polling"] = [[top.as_posix(), item] for top, item in polling]
        _write_json(info_path, runner_info)

    def sync_disk_waits() -> None:
        disk.sync(runner_info, info_path, resource_waits, _write_json)

    def clear_item_retry(key: tuple[Path, str]) -> None:
        retries.pop(key, None)
        attempts.pop(key, None)
        if (prev := resource_waits.pop(key, None)) and prev[0] == _DISK_FULL:
            sync_disk_waits()

    def schedule_repo_disk_retry(top: Path, now: float) -> None:
        disk.schedule_repo(top, now, repo_retries)
        sync_disk_waits()

    def schedule_resource_retry(key: tuple[Path, str], code: int, lines: list[str], now: float) -> bool:
        was_disk = resource_waits.get(key, ("",))[0] == _DISK_FULL
        status = disk.schedule_item(key, lines, now, resource_waits, retries,
                                    pin_pattern=_UNPUBLISHED_PIN, poll_initial=_POLL_INITIAL, poll_cap=_POLL_CAP)
        if not status:
            return False
        if status.endswith("_expired"):
            disk.stop(key, code, lines) if status == "disk_expired" else stops.ended(*key, code, lines)
            clear_item_retry(key)
            quiet.add(key)
        elif status == "disk_retry" or was_disk:
            sync_disk_waits()
        return True

    @contextlib.contextmanager
    def isolate_item_disk(key: tuple[Path, str], now: float):
        try:
            yield
        except OSError as exc:
            if exc.errno != errno.ENOSPC:
                raise
            schedule_resource_retry(key, 1, [_DISK_FULL], now)

    def schedule_item_retry(key: tuple[Path, str], code: int, lines: list[str], now: float, *,
                            message: str = "", evidence: bool = False) -> None:
        top, item = key
        count = attempts.get(key, 0)
        if count < 2:
            if (prev := resource_waits.pop(key, None)) and prev[0] == _DISK_FULL:
                sync_disk_waits()
            attempts[key] = count + 1
            retries[key] = now + _retry_wait(count)
        else:
            clear_item_retry(key)
            if evidence:
                pending = message.splitlines()[0]
                stops.failure(top, f"{item}: {pending} Next: forge land {item}",
                              source="pending_evidence", identity=item)
            else:
                stops.ended(top, item, code, lines, message=message)
            quiet.add(key)

    def retry_network(key: tuple[Path, str], branch: str, code: int, now: float, message: str) -> None:
        top, item = key
        if resource_waits.get(key, ("",))[0] == _DISK_FULL:
            clear_item_retry(key)
        count = stops.recovery(top, item).get("retry_count", 0)
        if count < 2:
            stops.retry(top, item, branch, stops._worktree(top, item), now + _retry_wait(count), count + 1)
        else:
            stops.ended(top, item, code, [], exhausted=True, message=message)
            quiet.add(key)

    def schedule_repo_retry(top: Path, now: float, problem: str) -> None:
        count = repo_attempts.get(top, 0)
        if count < 2:
            repo_attempts[top] = count + 1
            repo_retries[top] = now + _retry_wait(count)
        else:
            repo_retries.pop(top, None)
            repo_attempts.pop(top, None)
            stops.failure(top, f"Forge stopped retrying. {problem} Next: forge next",
                          source="repo_retry", identity=problem)
            events.note_self_write(stops._path(top))

    def fail_startable(top: Path, now: float, exc: Exception) -> None:
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            raise exc
        _log_append(top, f"[runner] startable failed: {exc}\n")
        if not isinstance(exc, repo.Refused):
            schedule_repo_retry(top, now, "Forge could not check which parts can start.")

    def record_merge(top: Path, item: str) -> None:
        key = (top, item)
        stops.lift(top, item)
        clear_item_retry(key)
        update_poll(key, None)
        quiet.discard(key)
        worked_repos.add(top)
        merged = merged_by_repo.setdefault(top, [])
        if item not in merged:
            merged.append(item)
            tidy_needed.add(top)
            pass_needed.add(top)
            remote_scan_repos.add(top)

    def record_closed_pr(top: Path, item: str) -> None:
        key = (top, item)
        update_poll(key, None)
        clear_item_retry(key)
        default = repo.default_branch(top)
        if task._merged(f"origin/{default}", item, top):
            record_merge(top, item)
            return
        if _item_dropped(top, item):
            stops.lift(top, item)
            quiet.add(key)
            pass_needed.add(top)
            return
        reason = f"The pull request for {item} was closed without merging, and its branch is still open."
        step = f"Next: forge land {item} to reopen it, or drop the item if it is no longer needed"
        if stops.recovery(top, item).get("reason") != reason:
            stops.lift(top, item, keep_stop=True)
            stops.ended(top, item, 0, [], message=reason, next_step=step)
            events.note_self_write(stops._path(top))
        quiet.add(key)
        pass_needed.add(top)

    def run_pass(arrived: set[Any]) -> int | bool | None:
        nonlocal disk_top, info_written, last_wake
        now = time.monotonic()
        utc_now = epoch + now
        merge_happened = False
        if not info_written:
            _write_json(info_path, runner_info)
            info_written = True
        else:
            sync_disk_waits()

        repos_before = runner_events._stat_sig(repos_file)
        remembered = [top for top in machine.remembered() if _allowed_repo(top)]
        events.note_if_changed(repos_file, repos_before)
        remembered_set = events.sync_repos(
            seen_repos, remembered, remote_checks, woken, pass_needed, stops._path, on_error=_log_append,
        )
        pending_repos.intersection_update(remembered_set)
        pass_needed.intersection_update(remembered_set)
        if disk.prune(remembered_set):
            sync_disk_waits()
        open_polling = watches.sync_open_pulls(remembered, remembered_set, now)
        current_wake = _wake_mtime(wake_path)
        wake_changed = current_wake != last_wake
        last_wake = current_wake
        code_changed = runner_events.apply_arrived(
            arrived, remembered, remembered_set, pending_repos, quiet, woken, pass_needed,
            wake_changed=wake_changed,
        )

        # 1. Collect finished child runs.
        for key in list(running):
            proc, out_path, branch = running[key]
            if proc.poll() is None or (key in retries and now < retries[key]):
                continue
            top, item = key
            try:
                lines = _collect_output(top, item, out_path)
            except OSError as exc:
                if exc.errno != errno.ENOSPC:
                    raise
                schedule_resource_retry(key, 1, [_DISK_FULL], now)
                if key in quiet:
                    for store in (running, claimed_recoveries, answering):
                        store.pop(key, None)
                    running_ready.discard(key)
                continue
            pass_needed.add(top)
            running.pop(key)
            running_ready.discard(key)
            claimed = claimed_recoveries.pop(key, None)
            if branch == "batch":
                clear_item_retry(key)
                if problem := batches[top].finish(top, proc.returncode == 0):
                    _log_append(top, f"[runner] {problem}\n")
                    del batches[top]
                continue
            outcome = (land_outcome.consume(out_path, item)
                       if key not in answering and not branch.startswith("story/") else None)
            if (batch := batches.get(top)) and batch.landing == item:
                batch.advance(top, bool(outcome and (outcome.kind in ("merged", "cleanup")
                                                     or outcome.reason == "queue")))
                if not batch.members:
                    del batches[top]
            was_merged = key in already_merged
            already_merged.discard(key)
            resource_output = lines if outcome is None else [outcome.message]
            if proc.returncode and schedule_resource_retry(key, proc.returncode, resource_output, now):
                answering.pop(key, None)
                continue
            if previous_stop := answering.pop(key, None):
                clear_item_retry(key)
                if proc.returncode:
                    stops.ended(top, item, proc.returncode, [], message=previous_stop)
                    quiet.add(key)
                continue
            if branch.startswith("story/"):
                code = proc.returncode
                if code in (0, 3) or f"The plan for {item} needs you." in lines:
                    clear_item_retry(key)
                    if code == 0:
                        stops.lift(top, item, keep_stop=True)
                    else:
                        if code != 3:
                            stops.ended(top, item, code, lines)
                        quiet.add(key)
                else:
                    schedule_item_retry(key, code, lines, now)
                continue
            if outcome is None:
                if not was_merged and watches.check_once(top, branch) == "MERGED":
                    record_merge(top, item)
                    merge_happened = True
                else:
                    schedule_item_retry(key, proc.returncode, [], now, message=(
                        f"Forge could not read the result for {item}.\nNext: forge land {item}"))
                continue
            if outcome.kind == "merged":
                record_merge(top, item)
                merge_happened = True
                continue
            if outcome.kind == "cleanup":
                stops.lift(top, item)
                clear_item_retry(key)
                tidy_needed.add(top)
                quiet.add(key)
                continue
            reason = outcome.reason
            if outcome.kind == "owner":
                clear_item_retry(key)
                if claimed is not None:
                    recipient_login, originating, had_local_tree = claimed
                    if runner_claim.is_recipient(top, recipient_login, originating=originating):
                        if reason == "question" and (child := stops.try_answer(top, item, outcome.detail)):
                            start_child(key, *child, branch)
                            answering[key] = outcome.message
                        else:
                            msg = stops.stop_reason(top, item) or outcome.message
                            stops.ended(top, item, proc.returncode, [], message=msg,
                                        recipient_login=recipient_login)
                            if runner_recovery.classify(msg, stops._worktree(top, item)) != "routine":
                                quiet.add(key)
                    else:
                        try:
                            runner_recovery.publish_owner_stop(
                                top, item, branch,
                                stops.stop_reason(top, item) or outcome.message,
                                recipient_login, originating=originating,
                                remove_worktree=not had_local_tree,
                            )
                        except Exception as exc:
                            _log_append(top, f"[runner] Could not publish owner stop for {item}: {exc}\n")
                        quiet.add(key)
                elif reason == "question" and (child := stops.try_answer(top, item, outcome.detail)):
                    start_child(key, *child, branch)
                    answering[key] = outcome.message
                else:
                    msg = stops.stop_reason(top, item) or outcome.message
                    stops.ended(top, item, proc.returncode, [], message=msg)
                    if runner_recovery.classify(msg, stops._worktree(top, item)) != "routine":
                        quiet.add(key)
            elif reason in ("human", "queue"):
                clear_item_retry(key)
                if stops.recovery(top, item).get("kind") == "routine":
                    stops.lift(top, item, keep_stop=True)
                queued_url = next((line.removeprefix(f"{item} is queued on GitHub: ") for line in reversed(lines)
                                   if line.startswith(f"{item} is queued on GitHub: ")), "")
                update_poll(key, {"branch": branch, "number": github_watch.pr_number(outcome.detail or queued_url),
                                  "next": now + poll_initial, "deadline": float("inf")})
                if reason == "human" and (claimed is None or runner_claim.is_recipient(
                        top, claimed[0], originating=claimed[1])):
                    url = outcome.detail
                    stops.ended(top, item, 0, [],
                                message=f"{item} is ready; a human merges its pull request: {url}",
                                next_step=f"Next: merge {url}")
            elif reason in ("repair", "dependency", "full_run"):
                clear_item_retry(key)
                entry: dict[str, Any] = {reason: outcome.detail, "deadline": float("inf")}
                if reason in ("repair", "dependency") and outcome.detail:
                    entry.update(watch_branch=github_watch.item_branch(outcome.detail), next=now + poll_initial)
                update_poll(key, entry)
                if reason == "full_run":
                    problem = outcome.message.splitlines()[0]
                    stops.failure(top, f"{problem} Forge is waiting for a passing run.",
                                  source="full_run", identity=problem)
            elif reason == "lock" or (reason == "progress" and outcome.detail in ("built", "batch")):
                clear_item_retry(key)
                if reason == "lock":
                    lock_free_or_watch(top, item)
                pending_repos.add(top)
            elif reason == "network":
                retry_network(key, branch, proc.returncode, utc_now, outcome.message)
            elif reason in ("evidence", "checks"):
                schedule_item_retry(key, proc.returncode, [], now, message=outcome.message,
                                    evidence=reason == "evidence")
            else:
                stops.lift(top, item, keep_stop=True)
                clear_item_retry(key)
                quiet.add(key)

        with pause_path.open("ab") as gate:
            if not codex._try_lock(gate):
                events.watch_lock(pause_path, tag=("install",))
                active = [f"{top.name}: {item}" for top, item in running]
                if runner_info.get("paused") != active:
                    _write_json(info_path, {**runner_info, "paused": active})
                    runner_info["paused"] = active
            else:
                try:
                    if "paused" in runner_info:
                        # Clear the acknowledgement before another installer can claim the gate.
                        _write_json(info_path, {k: v for k, v in runner_info.items() if k != "paused"})
                        del runner_info["paused"]
                        pass_needed.update(remembered)
                finally:
                    codex._unlock(gate)
        if "paused" in runner_info:
            return None

        # 2. Poll pull requests waiting for a human merge.
        for key in list(polling):
            top, item = key
            info = polling[key]
            with isolate_item_disk(key, now):
                if stops.stopped(top, item) or _item_dropped(top, item) or now >= info["deadline"]:
                    update_poll(key, None)
                    clear_item_retry(key)
                    quiet.add(key)
                    pass_needed.add(top)
                    continue
                if info.get("branch") or info.get("watch_branch"):
                    pr_state, next_due = watches.poll(
                        top, item, now, due_at=info.get("next", 0.0), stop_on_closed="branch" in info)
                    if pr_state == "MERGED":
                        if "branch" in info:
                            record_merge(top, item)
                        else:
                            pass_needed.add(top)
                        merge_happened = True
                    elif pr_state == "CLOSED" and "branch" in info:
                        record_closed_pr(top, item)
                    else:
                        info["next"] = next_due

        # 3. Scan on a wake, event, merge, due retry or scheduled remote check.
        for key, due in list(retries.items()):
            if now >= due:
                retries.pop(key, None)
                pass_needed.add(key[0])
        for top, due in list(repo_retries.items()):
            if now >= due:
                repo_retries.pop(top, None)
                pass_needed.add(top)
                remote_scan_repos.add(top)
        for top, due in list(stop_retries.items()):
            if utc_now >= due:
                stop_retries.pop(top)
                pass_needed.add(top)
        for top, due in list(remote_checks.items()):
            if now >= due:
                remote_checks.pop(top, None)
                pass_needed.add(top)
                remote_scan_repos.add(top)

        if not running and (code_changed or pass_needed) and _source_mtime() != source_mtime:
            return _RESTART
        if pass_needed:
            live_entries = machine.entries()
            for top in remembered:
                if top not in pass_needed:
                    continue
                pass_needed.discard(top)
                if top in repo_retries:
                    continue
                pending_repos.discard(top)
                try:
                    repo_pin = repo._pin((top / "forge.toml").read_text(encoding="utf-8"))
                    if repo_pin not in (__version__, previous_pin):
                        continue
                except OSError as exc:
                    if exc.errno == errno.ENOSPC:
                        schedule_repo_disk_retry(top, now)
                    continue
                use_recovery = repo_pin == __version__
                elsewhere = remote_claim_wait = False
                try:
                    try:
                        stop_file = stops._path(top)
                        stop_before = runner_events._stat_sig(stop_file)
                        from forge.workflows import doctor; doctor.retain_local(top)
                        wake = top in woken
                        woken.discard(top)
                        due = stops.maintain(top, utc_now, wake=wake)
                        events.note_if_changed(stop_file, stop_before)
                    except (repo.Refused, subprocess.CalledProcessError):
                        schedule_repo_retry(top, now, "Forge could not share a saved stop.")
                        events.note_self_write(stops._path(top))
                        continue
                    if due is None:
                        stop_retries.pop(top, None)
                    else:
                        stop_retries[top] = due
                    try:
                        ideas.daily_notice(top)
                    except Exception as exc:
                        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                            raise
                        _log_append(top, f"[runner] idea notice failed: {exc}\n")
                    try:
                        current, unstarted = work_queue.runner_current_parts(top)
                    except Exception as exc:
                        fail_startable(top, now, exc)
                        continue
                    forge_dir = repo.forge_dir(top)
                    remote_scan = use_recovery and (wake or top not in recovered_repos or top in remote_scan_repos)
                    scan = runner_recovery.scan_repo(
                        top, use_recovery=use_recovery, remote_scan=remote_scan, quiet=quiet, forge_dir=forge_dir,
                        attempts=attempts, retries=retries, now=now, retry_wait=_retry_wait, log=_log_append,
                        current=current, unstarted=unstarted)
                    if remote_scan:
                        recovered_repos.add(top)
                        remote_scan_repos.discard(top)
                    local_items, plans, pending_active, recovered_approved, recovered_keys, scan_tidy, scan_done = scan
                    local_items, incomplete_starts = workqueue.split_incomplete_starts(top, local_items)
                    recovered_keys.difference_update(incomplete_starts)
                    for item in incomplete_starts:
                        unstarted.setdefault(item, {})
                    if scan_done:
                        worked_repos.add(top)
                    if scan_tidy:
                        tidy_needed.add(top)
                    held_batches = stops.held_batches(top)
                    reserved = {item for row in held_batches for item in row["members"]}
                    local_names = {item for item, *_ in local_items}
                    waiting_merge = [key for key in polling if key[0] == top]
                    unavailable = {item for root, item in quiet if root == top}
                    unavailable.update(item for item, _, tree, state in local_items
                                       if stops.stopped(top, item) or (
                                           stops.parked(top, item, tree)
                                           and (top, item) not in polling
                                           and not _ready_for_human(top, item, tree, state)))
                    in_flight = {item for root, item in running if root == top}
                    try:
                        eligibility = workqueue.start_eligibility(
                            top, local=local_names, unavailable=unavailable, exclude=recovered_keys,
                            in_flight=in_flight, candidates=unstarted, record_waits=True)
                    except Exception as exc:
                        fail_startable(top, now, exc)
                        continue
                    to_start = [entry.item for entry in eligibility.parts if entry.can_start_automatically]
                    elsewhere = eligibility.waiting_elsewhere
                    has_unblocked = any(
                        not entry.blockers and entry.hold is None and entry.item not in unavailable
                        for entry in eligibility.parts
                    )
                    resumed: set[tuple[Path, str]] = set()  # full-run waits that ended this pass
                    default = repo.default_branch(top)
                    published_routine, active_claims = runner_recovery.routine_claims(
                        top, running=running, quiet=quiet, polling=polling,
                        merged_items=merged_by_repo.get(top, []), retries=retries, now=now)
                    needs_fetch = bool(to_start) or has_unblocked or elsewhere or waiting_merge or top in tidy_needed or reserved or bool(published_routine)
                    if needs_fetch:
                        check_dependencies = any("dependency" in polling[key] for key in waiting_merge)
                        refs = [] if to_start or has_unblocked or top in tidy_needed or check_dependencies else [default]
                        fetched = repo.run("git", "fetch", "-q", "origin", *refs, cwd=top)
                        if fetched.returncode != 0:
                            if _DISK_FULL in f"{fetched.stderr}{fetched.stdout}":
                                raise OSError(errno.ENOSPC, _DISK_FULL)
                            _log_append(top, f"[runner] git fetch failed: {fetched.stderr}{fetched.stdout}\n")
                            schedule_repo_retry(top, now, "Forge could not fetch changes from the remote repository.")
                            continue
                        held = []
                        for key in waiting_merge:
                            if task._merged(f"origin/{default}", key[1], top):
                                record_merge(top, key[1])
                            elif (repair := polling[key].get("repair")) and mainred.ended(
                                    top, f"origin/{default}", repair):
                                update_poll(key, None)
                            elif dependency := polling[key].get("dependency"):
                                if task._merged(f"origin/{default}", dependency, top):
                                    update_poll(key, None)
                                elif (dependency in unavailable or stops.stopped(top, dependency)
                                      or (dependency not in local_names and stops.parked(top, dependency))
                                      or _dependency_dropped(top, dependency)):
                                    update_poll(key, None)
                                    quiet.add(key)
                                    unavailable.add(key[1])
                            elif "full_run" in polling[key]:
                                held.append(key)
                        # One check per repo; a pass sends held parts back to their normal land run.
                        if held and not _still_red(top, held[0][1]):
                            for key in held:
                                update_poll(key, None)
                                resumed.add(key)
                        try:
                            current, unstarted = work_queue.runner_current_parts(top)
                            current |= recovered_approved
                            for item in incomplete_starts:
                                unstarted.setdefault(item, {})
                            unstarted = {k: v for k, v in unstarted.items() if k not in recovered_keys}
                            eligibility = workqueue.start_eligibility(
                                top, local=local_names, unavailable=unavailable, exclude=recovered_keys,
                                in_flight=in_flight, candidates=unstarted, record_waits=True)
                        except Exception as exc:
                            fail_startable(top, now, exc)
                            continue
                        to_start = [entry.item for entry in eligibility.parts if entry.can_start_automatically]
                        elsewhere = eligibility.waiting_elsewhere
                    if top in tidy_needed:
                        try:
                            runner_events.tidy_finished(doctor.tidy_finished, top, pending_fn=_recovery.pending_cleanups)
                        except Exception as exc:
                            if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
                                raise
                            _log_append(top, f"[runner] tidy_finished failed: {exc}\n")
                        tidy_needed.discard(top)
                        local_items, refreshed_plans, pending_after = runner_recovery.refresh_after_tidy(
                            top, use_recovery=use_recovery, quiet=quiet, forge_dir=forge_dir,
                            attempts=attempts, retries=retries, now=now, retry_wait=_retry_wait, log=_log_append)
                        local_items, incomplete_starts = workqueue.split_incomplete_starts(top, local_items)
                        local_names = {item for item, *_ in local_items}
                        pending_active = pending_after
                        if refreshed_plans is not None:
                            plans = refreshed_plans
                    start_retry = False
                    claim_failed = ""
                    if elsewhere:
                        pending_repos.add(top)
                    live = {run.get("item") for run in live_entries if run.get("repo_root") == top.as_posix()}
                    # Take eligible local fixes and parts of approved stories at any age.
                    current_items = [(item, branch, tree, state) for item, branch, tree, state in local_items
                                     if item not in merged_by_repo.get(top, [])
                                     if item in reserved or (top, item) in resumed or "full_run" in polling.get((top, item), {})
                                     or stops.recovery(top, item).get("kind") == "routine"
                                     or "/" not in item or item.split("/", 1)[0] in current]
                    active_keys = {(top, item) for item, *_ in current_items} | {(top, key) for key in plans}
                    active_keys.update((top, item) for item in (*to_start, *pending_active))
                    active_keys.update(running)
                    for key in [k for k in set(retries) | set(attempts) | set(resource_waits)
                                if k[0] == top and k not in active_keys]:
                        clear_item_retry(key)
                    for key in [k for k in polling if k[0] == top and k not in active_keys]:
                        update_poll(key, None)
                    try:
                        merge_ready = land.ready_items(top, "") if reserved or len(local_items) + len(to_start) > 1 else set()
                    except subprocess.CalledProcessError as exc:
                        if exc.cmd[:2] != ["git", "fetch"]:
                            raise
                        detail = f"{exc.stderr or ''}{exc.stdout or ''}"
                        if _DISK_FULL in detail:
                            raise OSError(errno.ENOSPC, _DISK_FULL) from exc
                        _log_append(top, f"[runner] git fetch failed: {detail}\n")
                        schedule_repo_retry(top, now, "Forge could not fetch changes from the remote repository.")
                        continue
                    local = {item: (branch, tree, state) for item, branch, tree, state in current_items}
                    # The land queue owns close work while it holds the repo lock.
                    merge_ready = {item for item, _, tree, _ in current_items
                                   if item in merge_ready and (top, item) not in quiet
                                   and (top, item) not in polling and (top, item) not in retries
                                   and not stops.stopped(top, item) and not stops.parked(top, item, tree)
                                   and ((top, item) in running or lock_free_or_watch(top, "all"))}
                    # A catch-up merge can advance the branch before it updates the ready receipt.
                    merge_ready.update(item for root, item in running_ready if root == top)
                    ci_ctx = land.ci_pools.RunnerCI(top, default, local, running, merge_ready, events=events, forge_dir=forge_dir)
                    ordered = runner_batch.order_ready(top, [*local, *to_start], local, eligibility)
                    candidates = [item for item in ordered if item in merge_ready and item in local
                                  and local[item][1] is not None and (top, item) not in running and item not in live
                                  and not land._pending(top, item) and lock_free_or_watch(top, item)
                                  and (stops.recovery(top, item).get("retry_at") or 0) <= utc_now
                                  and not any(run.get("process") and codex._alive(run["process"]) is not False
                                              for run in status_facts.active_runs(local[item][1], item))
                                  and (item in published_routine or local[item][0] not in active_claims)
                                  and not land.ci_pools.runner_conflicts_with_waiting(top, default, item, local[item][1], local[item][2], ci_ctx.waiting_trees, ci_ctx.files_cache)]
                    try:
                        batch, waiting = runner_batch.select(top, default, local, candidates, batches.get(top), held_batches, eligibility=eligibility, merge_ready=merge_ready, running_ready={item for root, item in running_ready if root == top})
                    except (repo.Refused, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
                        # Keep any passing result and retry the entire selection before individual land.
                        _log_append(top, f"[runner] Could not check pull requests: {exc}\n")
                        schedule_repo_retry(top, now, "Forge could not check pull requests on GitHub.")
                        continue
                    approved = ""
                    if batch is None:
                        batches.pop(top, None)
                    elif batch is not batches.get(top):
                        stops.save_batch(top, batch.members, "")
                        events.note_self_write(stops._path(top))
                        batches[top] = batch
                        first = next(iter(batch.members))
                        payload = json.dumps([batch.target, list(batch.members.values())])
                        start_child((top, first), *_spawn(top, first, mode="batch", pin=payload), "batch")
                    elif not batch.checking and not batch.landing:
                        approved = next(iter(batch.members))
                    merge_ready.difference_update(waiting)
                    if batch:
                        merge_ready = set(batch.members)
                    for item in sorted(ordered, key=lambda name: name not in merge_ready):
                        if item in waiting and item != approved:
                            continue
                        key = (top, item)
                        if key in running or key in quiet or key in polling or (key in retries and now < retries[key]):
                            continue
                        with isolate_item_disk(key, now):
                            if item in local:
                                branch, tree, state = local[item]
                            else:
                                done = subprocess.run(
                                    _child_cmd(["task", "start", item]), cwd=top,
                                    env=_runner_env({"FORGE_RUNNER": "1"}),
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace")
                                combined = f"{done.stdout}{done.stderr}"
                                if combined:
                                    _log_append(top, f"[task start {item}] {combined}")
                                if done.returncode == 0:
                                    clear_item_retry(key)
                                    worked_repos.add(top)
                                elif _DISK_FULL in combined:
                                    schedule_resource_retry(key, done.returncode, combined.splitlines(), time.monotonic())
                                    continue
                                elif _transient(combined):
                                    if resource_waits.get(key, ("",))[0] == _DISK_FULL:
                                        clear_item_retry(key)
                                    start_retry = True
                                    continue
                                else:
                                    was_disk = resource_waits.get(key, ("",))[0] == _DISK_FULL
                                    clear_item_retry(key)
                                    recheck = workqueue.start_eligibility(
                                        top, local=local_names, unavailable=unavailable, exclude=recovered_keys,
                                        in_flight=in_flight, candidates=(item,) if item in unstarted else ())
                                    if any(entry.item == item and entry.can_start_automatically for entry in recheck.parts):
                                        if was_disk:
                                            stops.ended(top, item, done.returncode, combined.splitlines())
                                            events.note_self_write(stops._path(top))
                                        quiet.add(key)
                                    continue
                                branch = "task/" + item.replace("/", "-")
                                tree = story.worktrees(top).get(branch)
                                if not tree or not (state := repo.read_state(item, tree)):
                                    continue
                            was_merged = task._merged(f"origin/{default}", item, top)
                            recovery = stops.recovery(top, item)
                            if recovery.get("kind") == "routine" and (recovery.get("retry_at") or 0) > utc_now:
                                continue
                            if stops.stopped(top, item):
                                continue
                            if not was_merged and stops.parked(top, item, tree):
                                if _ready_for_human(top, item, tree, state):
                                    pr_state = watches.check_once(top, branch)
                                    if pr_state == "MERGED":
                                        record_merge(top, item)
                                        merge_happened = True
                                    elif pr_state == "CLOSED":
                                        record_closed_pr(top, item)
                                    elif pr_state is None:
                                        schedule_item_retry(key, 0, [], now)
                                    else:
                                        update_poll(key, {"branch": branch, "next": now + poll_initial,
                                                          "deadline": float("inf")})
                                continue
                            # ponytail: a running land --all owns every part in close, named or not;
                            # record the names it took if that wait ever hurts.
                            # The queue reads the pushed state, which a teammate's close can move ahead of this checkout.
                            if not lock_free_or_watch(top, item) or (not lock_free_or_watch(top, "all") and nextstep.at_ref(
                                    top, item, state).get("status") in land.IN_CLOSE):
                                pending_repos.add(top)
                                continue
                            if land._pending(top, item):
                                pending_repos.add(top)
                                continue
                            if item in live or any(run.get("process") and codex._alive(run["process"]) is not False
                                                   for run in status_facts.active_runs(tree or top, item)):
                                pending_repos.add(top)
                                continue
                            skip, build_only = ci_ctx.gate(item, tree, state, in_local=item in local,
                                                           was_merged=was_merged, merge_ready=merge_ready, needs_build=land.needs_build)
                            if skip:
                                pending_repos.add(top)
                                continue
                            retries.pop(key, None)
                            pin = ""
                            claim = None
                            claim_recipient: str | None = None
                            claim_originating = False
                            if item in published_routine:
                                status, claim, claim_recipient, claim_originating, err = runner_recovery.claim_routine(
                                    top, item, branch, has_tree=tree is not None, active_claims=active_claims,
                                    log=_log_append)
                                if status == "wait":
                                    remote_claim_wait = True
                                    pending_repos.add(top)
                                    continue
                                if status == "error":
                                    claim_failed = err
                                    continue
                                if status == "skip":
                                    continue
                            elif branch in active_claims:
                                remote_claim_wait = True
                                pending_repos.add(top)
                                continue
                            if batch and item == approved:
                                batch.landing = item
                                pin = json.dumps([batch.target, {name: [local[name][0], head]
                                                                for name, head in batch.members.items()}])
                            extra_env = {runner_claim.ENV: claim.to_json()} if claim else None
                            try:
                                proc, out_path = _spawn(top, item, tree=None if item in reserved else tree,
                                                        build_only=build_only, pin=pin, extra_env=extra_env)
                            except Exception:
                                if claim:
                                    runner_claim.release(top, claim)
                                raise
                            start_child(key, proc, out_path, branch)
                            if claim:
                                claimed_recoveries[key] = (claim_recipient, claim_originating, tree is not None)
                            if was_merged:
                                already_merged.add(key)
                            if item in merge_ready:
                                running_ready.add(key)
                            worked_repos.add(top)
                    for item, branch in published_routine.items():
                        if item in local:
                            continue
                        key = (top, item)
                        if (key in running or key in quiet or key in polling
                                or (key in retries and now < retries[key])
                                or item in merged_by_repo.get(top, []) or stops.stopped(top, item)
                                or item in live):
                            continue
                        with isolate_item_disk(key, now):
                            if not lock_free_or_watch(top, item):
                                pending_repos.add(top)
                                continue
                            try:
                                candidate = runner_claim.inspect_candidate(top, item, branch)
                                claim = runner_claim.acquire(top, branch, candidate.head) if candidate else None
                            except (repo.Refused, subprocess.CalledProcessError, ValueError) as exc:
                                _log_append(top, f"[runner] Teammate recovery claim failed for {item}: {exc}\n")
                                claim_failed = f"Forge could not claim {item} for recovery."
                                continue
                            if not candidate or not claim:
                                continue
                            try:
                                proc, out_path = _spawn(top, item, extra_env={runner_claim.ENV: claim.to_json()})
                            except Exception:
                                runner_claim.release(top, claim)
                                raise
                            start_child(key, proc, out_path, branch)
                            claimed_recoveries[key] = (candidate.shared.get("recipient_login"), False, False)
                            worked_repos.add(top)
                    for item, (tree, source) in plans.items():
                        key = (top, item)
                        if key in running or key in retries:
                            continue
                        with isolate_item_disk(key, now):
                            if not lock_free_or_watch(top, item, "plan"):
                                pending_repos.add(top)
                                continue
                            proc, out_path = _spawn(top, item, mode="plan", tree=tree, pin=source)
                            start_child(key, proc, out_path, f"story/{item}")
                    if disk.repo_waits.pop(top, None) is not None:
                        sync_disk_waits()
                    if start_retry:
                        schedule_repo_retry(top, now, "Forge could not start a waiting part.")
                    elif claim_failed:
                        schedule_repo_retry(top, now, claim_failed)
                    else:
                        repo_retries.pop(top, None)
                        repo_attempts.pop(top, None)
                        # A pass that skipped the fetch tells us nothing about recovery.
                        if needs_fetch or len(local_items) + len(to_start) > 1:
                            stops.clear_failure(top, "repo_retry")
                            events.note_self_write(stops._path(top))
                except OSError as exc:
                    if exc.errno != errno.ENOSPC:
                        raise
                    schedule_repo_disk_retry(top, now)
                finally:
                    runner_events.schedule_remote_check(
                        remote_checks, top, now, remote_interval, polling, elsewhere=elsewhere,
                        remote_claim_wait=remote_claim_wait, explicit_interval=remote_interval_env is not None,
                        in_retry=top in repo_retries)

        if merge_happened or (pass_needed & remembered_set):
            return True
        if not (running or polling or retries or repo_retries or stop_retries or pass_needed
                or pending_repos or remote_checks or open_polling):
            if _wake_mtime(wake_path) != last_wake or events.has_pending():
                return True
            for top in sorted(worked_repos):
                stops.summary(top, merged_by_repo.get(top, []))
            return 0
        return None

    try:
        while True:
            arrived = events.begin_pass()
            try:
                result = run_pass(arrived)
            except OSError as exc:
                if exc.errno != errno.ENOSPC:
                    raise
                next_due = disk.runner_wait(disk_top, time.monotonic())
                if next_due is None:
                    disk.stop(None, 1, [_DISK_FULL])
                    return 1
                pass_needed.update(seen_repos)
                events.wait(next_due)
                continue
            if disk.runner_since is not None:
                disk.runner_since = None
                sync_disk_waits()
            if result is True:
                continue
            if result is not None:
                return result
            events.wait(None if "paused" in runner_info else watches.merge_deadline(
                runner_events.next_deadline(retries, repo_retries, stop_retries, remote_checks, polling, epoch)))
    finally:
        watches.close()
        events.close()
