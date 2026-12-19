"""forge land: build a started task or fix, close it, run fix rounds, then merge or hand it off.

Each step is the existing command, run in-process, so a rerun continues from what the records show.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable
from contextlib import contextmanager, suppress
from graphlib import TopologicalSorter
from pathlib import Path

from forge import __version__, ask_tool, board, codex, machine, mainred, owner_choices, repo, review, round_notes, runner_events, score, spotted, stops, story, task, worker
from forge.workflows import checks, close, land_outcome, land_repair, merge, nextstep

NEEDS_CHOICE = 3
REFUSALS = {
    "rerun": ("GitHub has not started the re-run of {check}.", "forge land {item}"),
    "one_or_all": ("Give one change or --all, not both and not neither.",
                   "forge land <item>, or forge land --all"),
    "one_run": ("A land run already works in this repo.", "wait for it to end, then forge land --all"),
    "item_locked": ("Another land run is working on {item}.", "wait for it to end, then forge land {item}"),
    "note_all": ("Give one change with --note.", 'forge land <item> --note "<text>"'),
    "tool_all": ("Give one change with --tool.", "forge land <item> --tool <family>"),
}
# A child of forge land --all: lend its queue place while close waits for CI.
QUEUED = "FORGE_LAND_QUEUED"
BUILD_ONLY = "_FORGE_LAND_BUILD_ONLY"
SLOT_WAIT, SLOT_RESUME, SLOT_POOLS = "::forge-land-wait::", "::forge-land-resume::", "::forge-land-pools::"
IN_CLOSE = ("reviewing", "fixing", "waiting for checks", "ready")
_say_lock = threading.Lock()
def say(text: str = "") -> None:
    with _say_lock:
        print(f"{text}\n", end="", flush=True)
_active_lock = None
_worktree_releases: set[Callable[[], None]] = set()


@contextmanager
def using_worktree(top: Path, item: str):
    """Keep cleanup out from checkout lookup through the last use."""
    repo.state_path(item)  # Validate before using the name in a lock path.
    key = repo.forge_dir(top) / ("worktree-" + item.replace("/", "-").casefold())
    with codex._one_at_a_time(key):
        lease = tempfile.NamedTemporaryFile(mode="ab", dir=key.parent,
                                            prefix=f"{key.name}.{os.getpid()}.", suffix=".use", delete=False)
        if not codex._try_lock(lease):
            lease.close()
            Path(lease.name).unlink()
            raise OSError(f"Could not protect worktree for {item}")

    def release() -> None:
        if lease.closed:
            return
        with codex._one_at_a_time(key):
            codex._unlock(lease)
            lease.close()
            Path(lease.name).unlink()

    _worktree_releases.add(release)
    try:
        yield
    finally:
        _worktree_releases.remove(release)
        release()


def release_for_handoff() -> None:
    """Release this process's locks before it waits for the replacement command."""
    _release_lock()
    for release in _worktree_releases:
        release()


@contextmanager
def worktree_cleanup(top: Path, item: str, *, own_merge: bool = False):
    """Hold the guard from the check for active users through removal."""
    key = repo.forge_dir(top) / ("worktree-" + item.replace("/", "-").casefold())
    with codex._one_at_a_time(key):
        for path in key.parent.glob(f"{key.name}.*.use"):
            if own_merge and path.name.startswith(f"{key.name}.{os.getpid()}."):
                continue  # This land command is done with its checkout when merge finishes.
            if not codex._dropped_if_dead(path):
                yield False
                return
        yield True


def _release_lock() -> None:
    """Release this process's per-item land lock before handing off to another Forge release."""
    global _active_lock
    if _active_lock is not None:
        codex._unlock(_active_lock)
        _active_lock.close()
        _active_lock = None


def checkout_command(top: Path) -> list[str] | None:
    """Run the Forge source project even before its version is available as a package."""
    if not all((top / name).is_file() for name in ("src/forge/cli.py", "uv.lock", "forge.toml")):
        return None
    try:
        if tomllib.loads((top / "forge.toml").read_text("utf-8")).get("repo") == "forge-source":
            return [shutil.which("uv") or "uv", "run", "--frozen", "--project", str(top), "forge"]
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        pass  # Let the normal config check report malformed settings.
    return None


def checkout_pin(top: Path, item: str, args: list[str]) -> int | None:
    """Use the item checkout for a named land run, or the current source project for its pin."""
    from forge import runner_batch, runner_claim

    if os.environ.get(runner_batch.PIN) or os.environ.get(runner_claim.ENV) or stops.in_batch(top, item):
        return None  # The runner's release owns the final shared check or claimed recovery.
    if repo.ITEM.fullmatch(item):
        branches = (f"task/{item.replace('/', '-')}",) if "/" in item else (f"fix/{item}", f"forge/{item}")
        trees = story.worktrees(top)
        for branch in branches:
            if (folder := trees.get(branch)) is not None:
                if os.environ.get("FORGE_RUNNER") and repo.current_branch(folder) == branch and (folder / "forge.toml").is_file():
                    from forge import runner_recovery

                    saved = stops.recovery(top, item)
                    pin = repo._pin((folder / "forge.toml").read_text(encoding="utf-8"))
                    default_pin = repo._pin(story.show(top, story.landed_ref(top), "forge.toml") or "")
                    if saved.get("kind") == "routine" or repo._older(pin, default_pin):
                        lock = round_notes.land_lock(top, item)
                        if lock is None:
                            repo.refuse(REFUSALS["item_locked"], item=item)
                        with lock, stops.track_refusal(top, item, folder):
                            state = repo.read_state(item, folder) or {}
                            close.check_stop(item, state, folder)
                            if not stops.stopped(top, item) and not codex.record(top, item).get("question"):
                                head = saved.get("head") or repo.git("rev-parse", "HEAD", cwd=folder)
                                runner_recovery.update_branch(folder, item, branch, head)
                if folder == top:
                    break
                if command := checkout_command(folder):
                    _release_lock()
                    return subprocess.run([*command, *args], cwd=folder, env=repo.uv_env()).returncode
    if checkout_command(top):
        release = "v" + repo._pin((top / "forge.toml").read_text("utf-8"))  # pyright: ignore[reportPrivateUsage] -- reads pinned version from forge.toml
        if (release != f"v{__version__}" and repo.VERSION.fullmatch(release)
                and os.environ.get("FORGE_PINNED_RUN") != release):
            return repo.run_release(release, args, top)
    return None


def run_start_checkout(top: Path, base: str, args: list[str]) -> int:
    """Run new work from published Forge source without changing the invoking checkout."""
    from forge import runner

    with tempfile.TemporaryDirectory(prefix="forge-start-") as folder:
        repo.git("worktree", "add", "--detach", "-q", folder, base, cwd=top)
        try:
            command = checkout_command(Path(folder))
            assert command is not None
            env = {**repo.uv_env(), "FORGE_START_BASE": base, "FORGE_FROM_CHECKOUT": str(top / "src"),
                   "FORGE_NO_RUNNER": "1"}
            env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(Path(folder) / "src"), env.get("PYTHONPATH"))))
            status = subprocess.run([*command, *args], cwd=top, env=env).returncode
        finally:
            repo.git("worktree", "remove", "--force", folder, cwd=top)
    # The background runner must outlive this temporary source checkout.
    if status == 0:
        runner.wake(top)
    return status


def land(args: argparse.Namespace) -> int:
    if os.environ.get("FORGE_RUNNER"):
        # The item checkout selects Forge's version. Keep it free for removal during land.
        os.chdir(machine.main_checkout(Path.cwd()))
    words = ["--all"] if getattr(args, "all", False) else list(args.item)
    words += [f"--{opt}={val}" for opt in ("tool", "note") if (val := getattr(args, opt, None)) is not None]
    with repo.land_fetch_recovery("forge land " + " ".join(map(repo.quote, words))):
        return _land(args)


def _land(args: argparse.Namespace) -> int:
    tool = getattr(args, "tool", None)
    if tool and (len(args.item) != 1 or getattr(args, "all", False)):
        repo.refuse(REFUSALS["tool_all"])
    if bool(args.item) == bool(getattr(args, "all", False)):
        repo.refuse(REFUSALS["one_or_all"])
    if not tool and os.environ.get(QUEUED) != "1":
        from forge import doctor

        if removed := doctor.tidy_finished(repo.root(), requested=args.item):
            say(f"Removed {removed} finished folders.")
    if len(args.item) != 1:  # --all, or several named items: the same queue, the named ones only
        if getattr(args, "note", None) is not None:
            repo.refuse(REFUSALS["note_all"])
        top = repo.root()
        main = story.landed_ref(top)
        trees = story.worktrees(top)
        left_out = set()
        for name in args.item:
            if not repo.ITEM.fullmatch(name):
                repo.refuse(repo.REFUSALS["bad_item"], item=name)
            if task._merged(main, name, top):
                branches = ((f"task/{name.replace('/', '-')}",) if "/" in name
                            else (f"fix/{name}", f"forge/{name}"))
                if not any(branch in trees for branch in branches):
                    say(f"Left out {name}: its pull request already merged.")
                    left_out.add(name)
                continue
            with using_worktree(top, name):
                close._worktree(name)  # a teammate's published item gets its checkout; unknown everywhere refuses
        return _land_all(set(args.item), left_out)
    item = args.item[0]
    if not (match := repo.ITEM.fullmatch(item)):
        repo.refuse(repo.REFUSALS["bad_item"], item=item)
    if match["key"] and not match["task"]:
        return stops.resume_story(item, tool=tool, note=getattr(args, "note", None))
    queued = os.environ.pop(QUEUED, "") == "1"
    if item == merge.ENABLE:
        repo.refuse(merge.REFUSALS["owner_merges"], item=item)
    global _active_lock
    main_root = repo.root()
    _active_lock = _active_lock or round_notes.land_lock(main_root, item)
    if _active_lock is None:
        repo.refuse(REFUSALS["item_locked"], item=item)
    try:
        with using_worktree(main_root, item):
            if tool:
                task.require_active(item, allow_stopped=not queued and not os.environ.get("FORGE_RUNNER"))
                branches = [f"task/{item.replace('/', '-')}"] if "/" in item else [f"fix/{item}", f"forge/{item}"]
                top = task.pick_up(item, branches, tool=tool)
                if top is None:
                    repo.refuse(close.REFUSALS["not_started"], item=item)
            if not queued and not os.environ.get("FORGE_RUNNER"):
                stops.lift(main_root, item)
            from forge import runner_claim
            claim = runner_claim.from_env()
            if claim is not None:
                try:
                    with runner_claim.activate(main_root, claim):
                        if not tool:
                            top = close._worktree(item)
                        runner_claim.verify_checkout(top, claim)
                        with stops.track_refusal(main_root, item, top):
                            return _land_one(args, item, top, queued)
                except runner_claim.ClaimLost as error:
                    say(str(error))
                    return land_outcome.publish(item, "wait", "progress", "claim_aborted", message=str(error))
            if not tool:
                top = close._worktree(item)
            with stops.track_refusal(main_root, item, top):
                return _land_one(args, item, top, queued)
    finally:
        _release_lock()


def needs_build(top: Path, item: str, state: dict) -> bool:
    """Would land start a worker before closing this checkout?"""
    if state.get("kind") in ("story-done", "adopt") or (state.get("land") or {}).get("conflict"):
        return False
    head = repo.git("rev-parse", "HEAD", cwd=top)
    if _completed_handback(top, item, head):
        return False
    status = state.get("status", "started")
    return (task.unbuilt_fix(item, state, top)
            or status == "started" and head == repo.git(
                "log", "-1", "--diff-filter=A", "--format=%H", "--", repo.state_path(item), cwd=top)
            or status == "working" and repo.git("log", "-1", "--format=%s", cwd=top) == f"{item} is working")


def _land_one(args: argparse.Namespace, item: str, top: Path, queued: bool) -> int:
    pin = repo.config(top)["version"]
    state, branch = repo.read_state(item, top) or {}, repo.current_branch(top)
    tool = getattr(args, "tool", None)
    step = argparse.Namespace(item=item, dismiss=None, because=None, wait_for_progress=True,
                              note=getattr(args, "note", None), words="land")
    if queued:
        step.check_slot = _check_slot
    rounds = 0
    conflict_retry = False
    review_retry = False
    released = False
    report = land_outcome.requested(item) and not queued
    build_only = report and os.environ.pop(BUILD_ONLY, None) == item
    try:
        if report and (task._merged(story.landed_ref(repo.root()), item, repo.root()) or _merged(top, branch)):
            if _needs_merge_cleanup(top, item, state):
                merge.merge(step)
            return land_outcome.publish(item, "cleanup", "already_merged")
        if merge.queue_status(repo.root(), top, item):
            return land_outcome.publish(item, "wait", "queue")
        close.check_stop(item, state, top)
        from forge import runner_claim, runner_recovery
        if active_claim := runner_claim.active_for(branch):
            runner_recovery.update_branch(top, item, branch, active_claim.head)
        fix = state.get(mainred.FIELD)
        if fix and fix != mainred.RELEASED:
            default = repo.default_branch(top)
            base = f"origin/{default}"
            repo.git("fetch", "-q", "origin", default, cwd=top)
            if task._merged(base, fix, top):
                pr = close._pull_request(top, branch) or {}
                while True:
                    try:
                        close._merge_default(top, item, branch, default, {**pr, "mergeStateStatus": "BEHIND"},
                                             repo.config(top), refreshed=True, publish=False)
                        break
                    except repo.Refused as error:
                        if _repair_conflict(step, top, error):
                            return land_outcome.publish(item, "wait", "progress")
                state = repo.read_state(item, top) or state
                mainred.save(top, item, state, None)
                close._push_ready(top, branch)
            elif mainred.ended(top, base, fix):
                mainred.save(top, item, state, mainred.RELEASED)
                released = True
                say(f"{item}: the fix {fix} was dropped or stopped; the branch goes back to its builder.")
            else:
                say(f"{item} waits for {fix}: the default branch repair is still open.")
                return land_outcome.publish(item, "wait", "repair", fix)
        # A session round carries its count until ready or a recorded choice.
        saved = state.get("land") or {}
        rounds = int(os.environ.pop("FORGE_LAND_ROUNDS", "0")) or (
            saved.get("rounds", 0) if state.get("status") != "ready" and saved.get("stop") == state.get("stop")
            else 0)
        merged = not report and _merged(top, branch)
        if _pending(top, item):  # a round is out with the session's subagent, whatever the status
            _save_tool(top, item, state, tool)
            _problems(top, item)
            say(f"Next: run the subagent, forge handback {item}, then forge land {item}")
            return land_outcome.publish(item, "wait", "progress")
        from forge import box_rounds
        remote_round = (box_rounds.pending(top, item) or {}).get("operation") not in (None, "review")
        noted = step.note is not None and state.get("kind") not in ("story-done", "adopt")
        if remote_round or not merged and (released or noted or needs_build(top, item, state)):
            if released and not remote_round:
                # Closing first would publish records over the CI run that has the failed test logs.
                rounds = 1
                announcement = f"Fix round {rounds} of 1: the worker fixes the failing checks."
            else:
                announcement = f"Building {item}."
            step.land_rounds = rounds
            step.tool = tool
            if _handed_out(step, top, announcement):
                return land_outcome.publish(item, "wait", "progress")
            del step.tool
        else:
            _save_tool(top, item, state, tool)
        if build_only:
            if question := codex.record(top, item).get("question"):
                repo.refuse(worker.REFUSALS["question"], item=item, question=ask_tool.format_worker_question(question, target=item))
            if needs_build(top, item, repo.read_state(item, top) or state):
                raise repo.Refused("The build round did not finish. The worker left no committed work.",
                                   f"forge work {item}")
            return land_outcome.publish(item, "wait", "progress", "built")
        while True:
            repo.resume_pin(top, pin, rounds)
            step.land_rounds = rounds
            if report and not merged and rounds < 1:
                current_state = repo.read_state(item, top) or state
                if (not land_repair.check_missing_row(top, item, current_state)
                        and (uncommitted := land_repair.check_uncommitted(top, item, current_state))):
                    rounds += 1
                    step.land_rounds = rounds
                    step.repair_note = uncommitted.brief
                    if _handed_out(step, top, f"Fix round {rounds} of 1: the worker fixes {uncommitted.what}."):
                        return land_outcome.publish(item, "wait", "progress")
                    step.repair_note = ""
                    continue
            say(f"Closing {item}.")
            try:
                if close_code := close.close(step):
                    return close_code
            except subprocess.CalledProcessError as error:
                if (report and rounds < 1 and error.cmd == ["git", "merge"]
                        and land_repair.BLOCKED_MERGE in (error.stderr or "")
                        and (repair := land_repair.check_uncommitted(
                            top, item, repo.read_state(item, top) or state, blocked_merge=True))):
                    rounds += 1
                    step.land_rounds = rounds
                    step.repair_note = repair.brief
                    if _handed_out(step, top, f"Fix round {rounds} of 1: the worker fixes {repair.what}."):
                        return land_outcome.publish(item, "wait", "progress")
                    step.repair_note = ""
                    continue
                raise
            except repo.Refused as error:
                if error.entry is close.REFUSALS["conflict"] or (report and error.entry is close.REFUSALS["replay_conflict"]):
                    if report and not land_repair.authorized(top, item, repo.read_state(item, top) or state):
                        raise
                    if _repair_conflict(step, top, error, allow_replay=report):
                        return land_outcome.publish(item, "wait", "progress")
                    continue
                if error.entry is checks.REFUSALS["conflict"] and not conflict_retry:
                    conflict_retry = True
                    continue
                red = error.entry is checks.REFUSALS["red"]
                failing = []
                if red:
                    with checks.phase(top, item, "check_recovery"):
                        failing = worker._failing(branch)
                        if (str(error).splitlines()[0] == checks.REFUSALS["red"][0].format(
                                names="forge-pr-check") and len(failing) == 1 and
                                failing[0][0] == "forge-pr-check" and any(
                                    f"The committed review at the head of {branch} is {problem}" in failing[0][1]
                                    for problem in ("missing.", "for a commit that isn't part of this branch.",
                                                    "out of date:"))):
                            if review_retry:
                                raise repo.Refused(str(error).split("\nNext: ")[0], f"forge close {item}",
                                                   error.code, error.entry) from None
                            review_retry = True
                            continue
                        if _rerun(top, item, branch):
                            continue
                        if mainred.hold(top, item, failing):
                            repair = (repo.read_state(item, top) or {}).get(mainred.FIELD, "")
                            return land_outcome.publish(item, "wait", "repair", repair)
                current_state = repo.read_state(item, top) or state
                repair = land_repair.from_refusal(top, item, current_state, error, failing=failing) if report else None
                if report and (
                    (red and repair is None)
                    or (error.entry is close.REFUSALS["tests_failed"]
                        and (repair is None and land_repair.proof.uncommitted(top)
                             or not land_repair.authorized(top, item, current_state)))
                ):
                    raise
                what = (repair.what if repair
                        else "the review's serious findings" if error.entry is close.REFUSALS["blocked"]
                        else "the failing tests" if error.entry is close.REFUSALS["tests_failed"]
                        # In a queue run, close's own check gate decides (a skipped required check
                        # fails there too); one change's fix rounds still use the worker's reading.
                        else "the failing checks" if red and not report and (queued or failing) else "")
                if not what:
                    raise
                policy = (not red and owner_choices.policy_pending(repo.read_state(item, top) or {}))
                if queued and not policy and not (red and failing):
                    raise repo.Refused(str(error).split("\nNext: ")[0], f"forge land {item}",
                                       error.code, error.entry) from None
                if rounds >= 1 and not policy:
                    rounds += 1  # this stop says why itself, so no stop line
                    say(f"Stopped after one fix round: {item} still has {what}.")
                    raise
                if repair and repair.kind == "missing_row":
                    land_repair.apply_plan_repair(top, item, repair)
                rounds += 1
                announcement = ("The owner's policy permits this repair round." if policy else
                                f"Fix round {rounds} of 1: the worker fixes {what}.")
                step.land_rounds = rounds
                step.repair_note = repair.brief if repair else ""
                if _handed_out(step, top, announcement):
                    return land_outcome.publish(item, "wait", "progress")
                step.repair_note = ""
                continue
            stacked_on = (repo.read_state(item, top) or {}).get("stacked_on")
            if stacked_on and not task._merged(
                    f"origin/{repo.default_branch(top)}", stacked_on, top):
                return land_outcome.publish(item, "wait", "dependency", stacked_on)
            # Merged since close looked: close again, so its merged path reports and tidies.
            if not merged and _merged(top, branch):
                merged = True
                continue
            if merged:  # Forge's tidy-up, where the agent merges and the item was recorded ready
                if not _needs_merge_cleanup(top, item, state):
                    return land_outcome.publish(item, "merged", "verified")
            elif close.merger(top, state) != "agent":
                url = json.loads(close._gh(top, "pr", "view", branch, "--json", "url"))["url"]
                repo.git("fetch", "-q", "origin", repo.default_branch(top), cwd=top)
                nightly = merge.red(top, item=item)
                if nightly:
                    repo.refuse(merge.REFUSALS["red_default"], run=nightly)
                say(f"{item} is ready; a human merges its pull request: {url}")
                return land_outcome.publish(item, "wait", "human", url)
            from forge import runner_batch
            if not merged and not os.environ.get(runner_batch.PIN) and stops.in_batch(top, item):
                if not queued and not os.environ.get("FORGE_RUNNER") and stops.retry_batch(top, item, ready_items(top, "")):
                    say("The runner will check these pull requests together again.")
                say(f"{item} waits for the shared check.")
                return land_outcome.publish(item, "wait", "progress", "batch")
            say(f"Merging {item}.")
            try:
                code = merge.merge(step)
                if report and (merged or _merged(repo.root(), branch)):
                    return land_outcome.publish(item, "merged", "verified", code=code)
                return land_outcome.publish(item, "wait", "queue", code=code)
            except runner_batch.Changed:
                return land_outcome.publish(item, "wait", "progress", "batch")
            except repo.Refused as error:
                if error.entry is close.REFUSALS["conflict"] or (report and error.entry is close.REFUSALS["replay_conflict"]):
                    if report and not land_repair.authorized(top, item, repo.read_state(item, top) or state):
                        raise
                    if _repair_conflict(step, top, error, allow_replay=report):
                        return land_outcome.publish(item, "wait", "progress")
                    continue
                if error.entry is checks.REFUSALS["conflict"] and not conflict_retry:
                    conflict_retry = True
                    continue
                if report:
                    failing = []
                    if error.entry is checks.REFUSALS["red"]:
                        with checks.phase(top, item, "check_recovery"):
                            failing = worker._failing(branch)
                            if _rerun(top, item, branch):
                                continue
                            if mainred.hold(top, item, failing):
                                held = (repo.read_state(item, top) or {}).get(mainred.FIELD, "")
                                return land_outcome.publish(item, "wait", "repair", held)
                    if repair := land_repair.from_refusal(top, item, repo.read_state(item, top) or state,
                                                          error, failing=failing):
                        if rounds >= 1:
                            rounds += 1
                            say(f"Stopped after one fix round: {item} still has {repair.what}.")
                            raise
                        if repair.kind == "missing_row":
                            land_repair.apply_plan_repair(top, item, repair)
                        rounds += 1
                        step.land_rounds = rounds
                        step.repair_note = repair.brief
                        if _handed_out(step, top, f"Fix round {rounds} of 1: the worker fixes {repair.what}."):
                            return land_outcome.publish(item, "wait", "progress")
                        step.repair_note = ""
                        continue
                raise
    except subprocess.CalledProcessError as error:
        if error.cmd == ["git", "merge"]:
            worker.refuse_blocked_merge(top, item, "land", error.stderr or "")
        raise
    except repo.Refused as error:
        if error.entry is checks.REFUSALS["evidence_pending"]:
            checks.evidence_pending(item, str(error).splitlines()[0].removeprefix(
                "Evidence is pending: ").removesuffix("."), "land")
        _problems(top, item)
        if rounds <= 1 and error.entry is not checks.REFUSALS["wait_ended"]:
            say(f"Stopped: {item} needs you.")
        if error.entry == close.REFUSALS["hotspot"]:
            problem, _, next_step = str(error).partition("\nNext: ")
            raise repo.Refused(problem, f"{next_step}, then forge land {item}",
                               NEEDS_CHOICE, error.entry) from None
        raise


def _needs_merge_cleanup(top: Path, item: str, state: dict) -> bool:
    try:
        receipt = json.loads(repo.ready_path(item, top).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    return (isinstance(receipt, dict) and receipt.get("review") == "clean"
            and not receipt.get("tidied") and close.merger(top, state) == "agent")


def _save_tool(top: Path, item: str, state: dict, tool: str | None) -> None:
    if tool and state.get("tool") != tool:
        state["tool"] = tool
        repo.commit_state(f"{item} is built with {tool}", repo.write_state(item, state, top), top=top)


def conflict_base(top: Path, item: str, default: str) -> str | None:
    """Give land one repair round against each published default commit."""
    base = repo.git("rev-parse", f"origin/{default}", cwd=top)
    attempted = ((repo.read_state(item, top) or {}).get("land") or {}).get("conflict")
    return base if base != attempted else None


def _repair_conflict(step: argparse.Namespace, top: Path, error: repo.Refused, *,
                     allow_replay: bool = False) -> bool:
    allowed = (close.REFUSALS["conflict"], close.REFUSALS["replay_conflict"]) if allow_replay else (close.REFUSALS["conflict"],)
    if error.entry not in allowed:
        raise error
    close.check_stop(step.item, repo.read_state(step.item, top) or {}, top)
    base = conflict_base(top, step.item, repo.default_branch(top))
    if base is None:
        raise error
    repair = argparse.Namespace(**vars(step))
    repair.conflict_base = base
    repair.note = None
    return _handed_out(repair, top, "The worker gets one attempt to resolve the merge conflict.")


def _handed_out(step: argparse.Namespace, top: Path, announcement: str) -> bool:
    """Run a round; a round handed to the session's subagent stops land until its hand-back."""
    with codex.hold(top, step.item, "Build", notes=True):
        say(announcement)
        worker.work(step)
    step.note = None
    if not _pending(top, step.item):
        return False
    _problems(top, step.item)
    say(f"Next: run the subagent, forge handback {step.item}, then forge land {step.item}")
    return True


def _completed_handback(top: Path, item: str, head: str) -> bool:
    handed = codex.record(top, item).get("native") or {}
    return (handed.get("head"), handed.get("outcome")) == (head, "completed")


def _pending(top: Path, item: str) -> bool:
    """A round handed to the session's subagent that its session still holds."""
    pending = codex._json(codex._item_file(top, item, ".json", "Build")).get("pending") or {}
    return any(run["id"] == (pending.get("entry") or {}).get("id") for run in machine.entries())


def _problems(top: Path, item: str) -> None:
    """Show the coordinator the evidence that also goes into the worker's brief."""
    state = repo.read_state(item, top) or {}
    findings = score.open_findings(state.get("review") or {})
    _, failing = worker._fix_round(top, item, state)
    if findings:
        say("Open findings:")
        for finding in findings:
            say(f"- {finding.get('title', '')} ({finding.get('file', '')}:"
                f"{finding.get('line', '')}): {finding.get('body', '')}")
    if failing:
        say("Failing checks:")
        for name, tail in failing:
            say(f"- {name}\n{tail}")


def _rerun(top: Path, item: str, branch: str) -> bool:
    """Recover confirmed interruptions in GitHub jobs whose checks close could not classify."""
    default = repo.default_branch(top)
    cfg = repo.config(top)
    if cfg["test_place"] != "ci":
        return False
    listed = checks.github.pr_checks_listed(top, branch)
    if listed is None:
        return False
    failing = [check for check in listed if check.get("bucket") not in ("pass", "skipping")]
    # forge-pr-check verifies the review itself; replaying CI cannot repair its findings.
    if any(check.get("name", "") == "forge-pr-check" or check.get("name", "").startswith("forge-pr-check (")
           for check in failing):
        return False
    logs = _failed_logs(top, branch)
    if not logs:
        return False
    if not all(_infrastructure(text) for texts in logs.values() for text in texts):
        return False
    changed = [path for path in repo.git("diff", "--name-only", "-z", "--no-renames",
                                         f"origin/{default}...HEAD", cwd=top).split("\0") if path]
    if _names({run: [text for text in texts if not _workerd(text)]
               for run, texts in logs.items()}, changed):
        return False
    attempts = {run: checks.github.run_attempt(top, run) for run in logs}
    if None in attempts.values():
        checks.evidence_pending(item, "the current GitHub check attempt is missing")
    runs: dict[str, list[str]] = {}
    for check in failing:
        runs.setdefault(re.search(r"/runs/(\d+)/", check["link"])[1], []).append(check.get("name", "a check"))
    restart = [run for run in runs if attempts[run] == 1]
    if not restart:
        checks.evidence_pending(item, "fresh GitHub checks for this revision are missing")
    for run in restart:
        names = runs[run]
        for name in names:
            say(f"Re-running {name} once after a confirmed workerd pool crash." if
                any(_workerd(log) for log in logs[run]) else
                f"Re-running {name} once: its failure names none of this change's files and "
                "CI runs this repo's tests.")
    late = _restart(top, item, restart, 1, confirmed=True)
    if late == "gh":
        return False
    if late:
        checks.evidence_pending(item, f"GitHub has not started {', '.join(runs[late])} again")
    return True


def _own(check: dict, skip: set[int]) -> bool:
    """Forge's own review: its status, and the run of forge.yml's pull_request_target workflow."""
    run = re.search(r"/runs/(\d+)/", check.get("link") or "")
    return check.get("name", "").startswith("forge-pr-check") or (
        check.get("name") == "Review pull request" and bool(run) and int(run[1]) in skip)


def _failed_logs(top: Path, branch: str, skip: set[int] = frozenset()) -> dict[str, list[str]] | None:
    """Run id to the full failed-job logs of the checks that failed, leaving out Forge's own review (its
    status, and the "Review pull request" job of a run in skip). None when any other failing check is not
    a "fail" with a job link."""
    listed = checks.github.pr_checks_listed(top, branch)
    if listed is None:
        return None
    failed: dict[str, list[tuple[str, str]]] = {}
    for check in listed:
        if check.get("bucket") in ("pass", "skipping") or _own(check, skip):
            continue
        job = re.search(r"/runs/(\d+)/job/(\d+)", check.get("link") or "")
        if check.get("bucket") != "fail" or not job:
            return None
        failed.setdefault(job[1], []).append((check.get("name", ""), job[2]))
    runs: dict[str, list[str]] = {}
    for run, jobs in failed.items():
        groups = any(re.fullmatch(r"test group \d+ of \d+", name) for name, _ in jobs)
        for name, job_id in jobs:
            if groups and name == "tests":
                continue  # The generated aggregate can fail its shell check after a failed group.
            text = _job_log(top, job_id)
            if text is None:
                return None
            runs.setdefault(run, []).append(text)
    return runs


def _names(logs: dict[str, list[str]], paths) -> bool:
    """Whether a failed log holds one of the paths, written with / or \\."""
    return any(path in text or path.replace("/", "\\") in text
               for texts in logs.values() for text in texts for path in paths)


PYTEST_TIMEOUT = r"Failed: Timeout (?:>[^\s]+s|\(>[^\s]+s\) from pytest-timeout\.)"


def _product_failure(text: str) -> bool:
    text = mainred.clean_log(text)
    progress = "".join(re.findall(
        r"(?m)^[ \t]*(?:[^\n]*\.py[ \t]+)?([.FEsxXR]+)(?:[ \t]+\[[ \t]*\d+%\])?[ \t]*$", text))
    reports = re.findall(r"\b(?:FAILED|ERROR)\b[^\n]*", text)
    timeouts = sum(bool(re.fullmatch(r"FAILED [^\n]+ - " + PYTEST_TIMEOUT, report.strip()))
                   for report in reports)
    # A completed test-body timeout accounts for its own F. Any other progress
    # failure still blocks when a later hang prevents pytest's final traceback.
    # Inspect failure reports, not rendered source such as threading.py's RuntimeError.
    return ("E" in progress or progress.count("F") > timeouts or len(reports) > timeouts
            or bool(re.search(r"AssertionError|Error: expect|"
                              r"\bE\s+(?:\w*(?:Error|Exception):|assert\b|Failed: (?!Timeout (?:>|\(>)))", text)))


def _infrastructure(text: str) -> bool:
    return not _product_failure(text) and (_workerd(text) or bool(re.search(
        r"The (?:self-hosted |hosted )?runner[^\n]*lost communication|"
        r"the runner lost its network|The job(?: running on runner [^\n]*)? (?:has )?exceeded the maximum execution time|"
        r"The runner[^\n]*(?:shutdown|shut down)|" + PYTEST_TIMEOUT, text, re.I)))


def _workerd(text: str) -> bool:
    return bool(re.search(
        r"\b(?:workerd|workers pool|workers runtime)\b.{0,800}"
        r"(?:\b(?:crash(?:ed)?|startup failed|failed to start)\b|WebSocket.{0,100}\b1009\b)",
        mainred.clean_log(text), re.I | re.S))


def _job_log(top: Path, job: str, run: str = "", conclusion: str = "") -> str | None:
    """Read test output, or GitHub's runner-loss annotation when no log survived."""
    # gh's failed-step filter omits cancelled jobs and cancelled steps of a timed-out job.
    option = "--log" if conclusion in ("cancelled", "timed_out") else "--log-failed"
    log = repo.run("gh", "run", "view", *([run] if run else []), "--job", job, option, cwd=top)
    text = log.stdout
    if _product_failure(text):
        return text
    if not log.returncode and (conclusion in ("cancelled", "timed_out") or _infrastructure(text)):
        return text
    if log.returncode and "log not found" not in (log.stderr + log.stdout).lower():
        return None
    try:
        jobs = checks._ask(top, "", "[.]", f"repos/{{owner}}/{{repo}}/actions/jobs/{job}")
        url = jobs[0].get("check_run_url") if jobs else None
        annotations = checks._ask(top, "", ".", f"{url}/annotations") if url else []
    except repo.Refused:
        annotations = []
    evidence = "\n".join(str(entry.get("message", "")) for entry in annotations)
    if _infrastructure(evidence):
        return text + "\n" + evidence
    return text if not log.returncode or conclusion == "cancelled" else None


def _interruption(top: Path, run: str, *, exhausted_attempt: int | None = None,
                  tests_only: bool = False) -> bool:
    attempt = ("--attempt", str(exhausted_attempt)) if exhausted_attempt is not None else ()
    shown = repo.run("gh", "run", "view", run, "--json", "jobs", *attempt, cwd=top)
    try:
        jobs = json.loads(shown.stdout)["jobs"] if not shown.returncode else []
    except (ValueError, KeyError, TypeError):
        jobs = []
    if tests_only:
        jobs = [job for job in jobs if job.get("name") == "tests"
                or re.fullmatch(r"test group \d+ of \d+", job.get("name", ""))]
    failed = [job for job in jobs if job.get("conclusion") in
              ("failure", "cancelled", "timed_out", "startup_failure")]
    if not failed:
        return False
    groups = any(re.fullmatch(r"test group \d+ of \d+", job.get("name", "")) for job in failed)
    for job in failed:
        if groups and job.get("name") == "tests":
            continue  # The generated aggregate can fail its shell check after a failed group.
        conclusion = job.get("conclusion", "")
        text = _job_log(top, str(job.get("databaseId", "")), run, conclusion)
        interrupted = conclusion == "cancelled" or (conclusion == "timed_out" and exhausted_attempt is None)
        if text is None or _product_failure(text) or not (interrupted or _infrastructure(text)):
            return False
    return True


def _restart(top: Path, item: str, runs: list[str], attempt: int, *, confirmed: bool = False,
             tests_only: bool = False) -> str:
    """Return the run that is still waiting, or gh for a refusal."""
    from forge.workflows.close_remote import write

    folder = repo.forge_dir(top) / "reruns"
    receipts = {run: folder / f"{run}-{attempt}" for run in runs}
    if not confirmed and not all(receipts[run].is_file() or _interruption(top, run, tests_only=tests_only)
                                 for run in runs):
        return "gh"
    for run in runs:
        def observed():
            shown = repo.run("gh", "run", "view", run, "--json", "attempt,status", cwd=top)
            state = json.loads(shown.stdout) if not shown.returncode else {}
            if type(state.get("attempt")) is not int or not state.get("status"):
                return None
            return state["attempt"] > attempt or state["status"] != "completed"

        done = write(top, ("run", "rerun", run, "--failed"), observed, item,
                     "GitHub's restart of the failed jobs", receipt=receipts[run])
        if done is not None and done.returncode:
            problem = (done.stderr or done.stdout).strip()
            if re.search(r"HTTP\s+(401|403)|permission|not accessible by integration",
                         problem, re.I):
                raise repo.Refused("GitHub refused permission to restart the failed jobs.",
                                   f"sign in with a GitHub account that can restart workflow runs, then forge close {item}")
            raise repo.Refused(f"GitHub refused to restart the failed jobs. {problem}",
                               f"forge close {item}")
    # ponytail: FORGE_CHECKS_WAIT is the wait seam, as in checks.wait (tests set 0 to look once).
    deadline = time.monotonic() + float(os.environ.get("FORGE_CHECKS_WAIT", "600"))
    for run in runs:
        while (checks.github.run_attempt(top, run) or 0) <= attempt:
            left = deadline - time.monotonic()
            if left <= 0:
                return run
            time.sleep(min(checks.POLL, left))
    return ""


def _merged(top: Path, branch: str) -> bool:
    return (close._pull_request(top, branch) or {}).get("state") == "MERGED"


def _check_slot(waiting: bool | str) -> None:
    """Lend this child's place during CI, then wait for the queue to return it."""
    if waiting == "pools":
        say(SLOT_POOLS)
        return
    say(SLOT_WAIT if waiting else SLOT_RESUME)
    if not waiting and not sys.stdin.readline():
        raise SystemExit("The land queue ended before this close could resume.")


_check_slot._pools = True  # type: ignore[attr-defined] -- signal CI pool updates to land --all


def _land_all(only: set[str], left_out: set[str]) -> int:
    """One run per repo, from the main checkout: a merge may remove the worktree it started in."""
    top = machine.main_checkout(Path.cwd())
    os.chdir(top)
    # Never deleted: the system lets go of the lock when its run ends, however it ends.
    with (repo.forge_dir(top) / "land-all.lock").open("ab") as lock:
        if not codex._try_lock(lock):
            repo.refuse(REFUSALS["one_run"])
        try:
            return _queue(top, only, left_out)
        finally:
            codex._unlock(lock)


def _item_worktrees(top: Path):
    for branch, tree in story.worktrees(top).items():
        kind, _, name = branch.partition("/")
        if kind not in ("task", "fix", "forge") or not repo.ITEM.fullmatch(name):
            continue
        with using_worktree(top, name):
            if tree.is_dir():  # Cleanup may have finished while we acquired the lease.
                yield branch, tree


def ready_items(top: Path, current: str) -> set[str]:
    """Other active agent-merge items with close evidence at their current head.

    Read close receipts directly: a report can hide tasks during a plan read,
    and its cached optional checks do not revoke a completed local close.
    """
    found = set()
    main = story.landed_ref(top)
    for branch, tree in _item_worktrees(top):
        entry = task.branch_item(branch, tree)
        if not entry:
            continue
        item, state = entry
        if item == current:  # close already established this item's readiness
            continue
        state = nextstep.at_ref(top, item, state)
        if (state.get("status") not in IN_CLOSE or close.merger(tree, state) != "agent"
                or state.get("stop") and not state["stop"].get("choice")
                or task._merged(main, item, top)
                or state.get("stacked_on") and not task._merged(main, state["stacked_on"], top)):
            continue
        if nextstep._item_readiness(item, state, tree)[0] == "ready":
            found.add(item)
    return found


def land_order(tree: Path, item: str) -> tuple[int, str]:
    return (int(repo.git("log", "-1", "--diff-filter=A", "--format=%ct", "--",
                         repo.state_path(item), cwd=tree) or 0), item)


def _queue(top: Path, only: set[str], left_out: set[str]) -> int:
    """Close and merge every change in close, bases before stacked fixes, otherwise oldest first.
    Run up to the agent places at once. An unready change waits for a ready agent merge or
    for an older change that shares a file. With `only`, just those changes."""
    repo.git("fetch", "-q", "origin", cwd=top)
    default = repo.default_branch(top)
    hold = repo.merge_setting(top) == "agent"
    live = {run.get("item") for run in machine.entries() if run.get("repo_root") == top.as_posix()}
    changes, needs, stacked, branches, item_pools, item_meta = [], {}, {}, {}, {}, {}
    ready_to_merge = set()
    prs = {pr.get("headRefName"): pr for pr in board._machine_prs(top)}
    for branch, tree in _item_worktrees(top):
        found = task.branch_item(branch, tree)
        if not found:
            continue
        item, state = found
        if only and item not in only:
            continue
        state = nextstep.at_ref(top, item, state, prs.get(branch))
        if state.get("status") == "dropped":
            continue
        age = land_order(tree, item)
        try:
            task.require_active(item, tree)
        except repo.Refused as error:
            problem, _, step = str(error).partition("\nNext: ")
            needs[item] = age, problem, step
            continue
        if state.get("stop"):  # close decides whether the owner recorded a choice
            try:
                close.check_stop(item, state, tree)
            except repo.Refused as error:
                problem, _, step = str(error).partition("\nNext: ")
                needs[item] = age, problem, step
                continue
            state = repo.read_state(item, tree) or state
        status = state.get("status")
        if status not in IN_CLOSE and not _completed_handback(tree, item, repo.git("rev-parse", "HEAD", cwd=tree)):
            say(f"Left out {item}: its builder is not done yet.")
            left_out.add(item)
        elif item in live or any(run.get("process") and codex._alive(run["process"]) is not False
                                 for run in board.active_runs(tree, item)):  # a live CI wait
            say(f"Left out {item}: another command works on it.")
            left_out.add(item)
        else:
            pr = close._pull_request(tree, branch)
            merged = bool(pr and pr.get("state") == "MERGED")
            if merged and not _needs_merge_cleanup(tree, item, state):
                say(f"Left out {item}: its pull request already merged.")
                left_out.add(item)
            else:
                files = {path for path in repo.git("diff", "--name-only", "-z", "--no-renames",
                                                   f"origin/{default}...HEAD", cwd=tree).split("\0")
                         if path and path != spotted.PATH and not path.startswith(".factory/")}
                active_pr = prs.get(branch)
                is_ready = merged or nextstep._item_readiness(item, state, tree, board._checks(
                    active_pr, repo.config(tree)["checks"])[0], pr=active_pr)[0] == "ready"
                if hold and is_ready and close.merger(tree, state) == "agent":
                    ready_to_merge.add(item)
                changes.append((age, item, files, is_ready))
                stacked[item] = checks.github.item_dependencies(top, item, state)
                branches[item] = branch
                item_meta[item], item_pools[item] = checks.github.land_pool_entry(
                    top, item, tree, state, base=f"origin/{default}", is_ready=is_ready, pr=active_pr, merged=merged)
    changes.sort()
    queued = {item: age for age, item, *_ in changes}
    dependencies = TopologicalSorter({
        item: [dep for dep in stacked[item] if dep in queued]
        for _, item, *_ in changes})
    dependencies.prepare()
    available = list(dependencies.get_ready())
    order = {}
    while available:
        item = min(available, key=queued.__getitem__)
        available.remove(item)
        order[item] = len(order)
        dependencies.done(item)
        available.extend(dependencies.get_ready())
    changes.sort(key=lambda change: order[change[1]])
    running: dict[str, tuple[subprocess.Popen, threading.Thread, list[str]]] = {}
    slots: dict[str, str] = {}
    finished, waiting, merged, ready_prs, queued_prs = set(), set(), [], [], []
    pending_evidence = {}
    main_waits = {}
    collided: dict[str, int] = {}  # how often an item met another change's git lock

    with runner_events.EventWaiter(watch_files=False) as waiter:
        while len(finished) < len(changes):
            waiter.begin_pass()
            before, limit, slot_blocked = len(finished), machine.half_cores(), False
            busy_pools = checks.github.busy_ci_pools(top)
            # A returning child takes a free place before any new close starts.
            for item, (child, _, _) in running.items():
                if slots[item] == SLOT_RESUME and child.poll() is None:
                    if sum(value == "active" for value in slots.values()) >= limit:
                        slot_blocked = True
                        break
                    slots[item] = "active"
                    with suppress(BrokenPipeError):  # The child ended after poll; the result below owns it.
                        child.stdin.write("resume\n")
                        child.stdin.flush()
            for index, (age, item, files, ready) in enumerate(changes):
                if item in running or item in finished:
                    continue
                deps = stacked[item]
                missing = next((dep for dep in deps if dep not in queued
                                and not task._merged(f"origin/{default}", dep, top)), None)
                if missing:
                    needs[item] = (age, *needs[missing][1:]) if missing in needs else (
                        age, f"its base {missing} is not merged.", f"forge land {missing}")
                    finished.add(item)
                    continue
                if hold and any(dep in queued for dep in deps):
                    if any(dep in queued and dep not in finished for dep in deps):
                        continue
                    shared_wait = next((dep for dep in deps if main_waits.get(dep) == "the shared check"), None)
                    if shared_wait:
                        main_waits[item] = main_waits[shared_wait]
                        finished.add(item)
                        continue
                    failed_dep = next((dep for dep in deps if dep in needs or dep in pending_evidence), None)
                    if failed_dep:
                        results = needs if failed_dep in needs else pending_evidence
                        results[item] = (age, *results[failed_dep][1:])
                        finished.add(item)
                        continue
                # The hold first, so a held change says whom it waits for whatever the places are doing.
                older = next(((other, min(files & theirs)) for _, other, theirs, _ in changes[:index]
                              if other not in finished and files & theirs), None)
                if older and not ready and hold:
                    if item not in waiting:
                        say(f"{item} waits for {older[0]}: both change {older[1]}.")
                        waiting.add(item)
                    continue
                if not ready and any(
                        all(task._merged(f"origin/{default}", dep, top) for dep in stacked[other])
                        and slots.get(other) != SLOT_WAIT and not (item_pools[other] & busy_pools)
                        for other in ready_to_merge - finished):
                    continue
                if checks.github.land_pool_blocked(
                        item, item_pools, item_meta, busy_pools, ready_to_merge, running, slots, SLOT_WAIT):
                    continue
                # Keep queue order: the next change starts once every started one has entered close.
                if any(child.poll() is None and f"Closing {other}." not in lines
                       for other, (child, _, lines) in running.items()):
                    continue
                if sum(value == "active" for value in slots.values()) >= limit:
                    slot_blocked = True
                    continue
                say(f"Starting {item}.")
                running[item] = _child(top, item, slots, waiter)
            for age, item, *_ in changes:
                if item not in running or running[item][0].poll() is None:
                    continue
                child, reader, lines = running.pop(item)
                reader.join()
                slots.pop(item)
                child.stdin.close()
                # Two closes fetching at the same moment can collide on git's lock of a shared ref, and the
                # retry can collide again, so an item starts again up to twice.
                # A short network outage is retried the same way.
                lock = any("cannot lock ref" in line for line in lines)
                # Forge's own words after the gh read retries ran out count too.
                pending = any(line.startswith("Evidence is pending: ") for line in lines)
                net = pending or any(m in line for line in lines
                                     for m in (*repo.NETWORK, repo.REFUSALS["no_github"][0]))
                if child.returncode and collided.get(item, 0) < 2 and (lock or net):
                    if not lock:  # wait 10 s, then 30 s, so the two tries span a short outage
                        time.sleep(float(os.environ.get("FORGE_NETWORK_RETRY_WAIT", "10")) * 3 ** collided.get(item, 0))
                    collided[item] = collided.get(item, 0) + 1
                    say(f"{item} met " + ("another change's git lock" if lock else
                        "a wait for evidence" if pending else "a short network problem")
                        + "; starting it again.")
                    running[item] = _child(top, item, slots, waiter)
                    continue
                finished.add(item)
                url = next((line.rsplit(": ", 1)[1] for line in lines
                            if line.startswith(f"{item} is ready; a human merges")), None)
                wait_prefix = f"{item} waits for "
                fix = next((line.removeprefix(wait_prefix).partition(":")[0] for line in lines
                            if line.startswith(wait_prefix)), None)
                if child.returncode == 0 and f"{item} waits for the shared check." in lines:
                    main_waits[item] = "the shared check"
                elif child.returncode == 0 and fix:
                    main_waits[item] = f"the fix {fix}"
                elif child.returncode == 0 and (queued_url := next((line.removeprefix(
                        f"{item} is queued on GitHub: ") for line in lines
                        if line.startswith(f"{item} is queued on GitHub: ")), None)) is not None:
                    queued_prs.append((order[item], f"{item} {queued_url}"))
                elif child.returncode == 0 and url:
                    ready_prs.append((order[item], f"{item} {url}"))
                    say(f"{item} is ready for a human merge.")
                elif child.returncode == 0 and _merged(top, branches[item]):
                    merged.append(item)
                    checks.github.refresh_land_pools(top, default, item_pools, item_meta, finished)
                    say(f"{item} merged.")
                elif child.returncode == 0:  # exit 0 is not a merge: GitHub must say so
                    after = next((line[len("Next: "):] for line in reversed(lines) if line.startswith("Next: ")),
                                 f"forge land {item}")  # a subagent handoff names its own next step
                    why = next((line.split(": ", 1)[1].rstrip(".") for line in lines if line.startswith("Fix round ")),
                               "its builder has the round")
                    needs[item] = (age, f"{why}, so its pull request is not merged yet.", after)
                    say(f"{item} stopped: {needs[item][1]}")
                elif pending:
                    pending_evidence[item] = _stop(item, age, lines, child.returncode)
                else:
                    needs[item] = _stop(item, age, lines, child.returncode)
                    say(f"{item} stopped: {needs[item][1]}")
            if len(finished) < len(changes) and len(finished) == before:
                need_poll = (slot_blocked and sum(value == "active" for value in slots.values()) < machine.half_cores(0)
                             or bool(busy_pools) and not (checks.github.ci_pool_state(top)["waiting_items"] & running.keys()))
                waiter.wait(time.monotonic() + 1.0 if need_poll else None)
    stopped = sorted(needs, key=lambda item: needs[item][0])
    ready_prs = [line for _, line in sorted(ready_prs)]  # queue order: bases before stacked fixes
    summary = (f"Merged ({len(merged)}): {', '.join(merged) or 'none'} · Ready to merge ({len(ready_prs)}): "
               f"{', '.join(ready_prs) or 'none'}")
    if queued_prs:
        summary += f" · Queued on GitHub ({len(queued_prs)}): " + ", ".join(
            line for _, line in sorted(queued_prs))
    say(summary + f" · Needs you ({len(stopped)}): {', '.join(stopped) or 'none'}"
        + (f" · Waiting ({len(main_waits) + len(pending_evidence)}): "
           + ", ".join([*main_waits, *pending_evidence]) if main_waits or pending_evidence else "")
        + (f" · Left out ({len(left_out)}): {', '.join(sorted(left_out))}" if left_out else ""))
    for item, reason in main_waits.items():
        say(f"- {item}: it waits for {reason}.")
    for item in stopped:
        say(f"- {item}: {needs[item][1]}\n  Next: {needs[item][2]}")
    for item, (_, reason, command) in pending_evidence.items():
        say(f"- {item}: {reason}\n  Next: {command}")
    return 1 if stopped or pending_evidence else 0


def _stop(item: str, age: int, lines: list[str], code: int | None) -> tuple[int, str, str]:
    """What stopped a change: land's refusal, which follows its stop line and may run over several lines."""
    at = max((n for n, line in enumerate(lines) if line.startswith("Next: ")), default=0)
    said = max((n for n, line in enumerate(lines[:at]) if line == f"Stopped: {item} needs you."),
               default=at - 2) + 1
    return (age, "\n".join(lines[said:at]), lines[at][len("Next: "):]) if at else (
        age, f"its land run ended with exit code {code}.", f"forge land {item}")


def _child(top: Path, item: str, slots: dict[str, str], waiter: runner_events.EventWaiter) -> tuple[subprocess.Popen, threading.Thread, list[str]]:
    """forge land <item> in its own process, since close and merge change the working folder; its
    lines come out prefixed with the change's name."""
    code = (f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r}); "
            "from forge.cli import main; raise SystemExit(main())")
    child = subprocess.Popen([sys.executable, "-c", code, "land", item], cwd=top,
                             env={**os.environ, QUEUED: "1"},
                             stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace")
    lines: list[str] = []
    slots[item] = "active"
    waiter.watch_child(child, tag=("child", item))

    def relay() -> None:
        for line in child.stdout:
            text = line.rstrip("\n")
            if text == SLOT_POOLS:
                waiter.signal(("pools", item))
            elif text in (SLOT_WAIT, SLOT_RESUME):
                slots[item] = text
                waiter.signal(("slot", item))
            else:
                lines.append(text)
                say(f"{item}: {text}")
                if text == f"Closing {item}.":
                    waiter.signal(("closing", item))
    reader = threading.Thread(target=relay, daemon=True)
    reader.start()
    return child, reader, lines


COMMANDS = [{
    "words": "land", "run": "land", "changes_state": True,
    "help": "Build, close, fix and merge a task or fix",
    "args": [(('item',), {"nargs": "*", "help": "the task or fix to land; name several to land only those"}),
             (("--note",), {"metavar": "TEXT", "help": "guide the first round this run starts"}),
             (("--tool",), {"choices": ["claude", "codex", "antigravity"], "metavar": "FAMILY",
                            "help": "build this item with this tool, now and in later rounds"}),
             (("--all",), {"action": "store_true",
                           "help": "close and merge every change in close, oldest first"})],
    "position": 165,
    "listing": (
        "| `forge land <item>` / `forge land <item> <item> ...` / `forge land --all` | Builds, closes, "
        "runs at most one fix round and merges a task or fix where the repo allows agent merges; "
        "`--all` closes and merges every change in close, and several named items only those, oldest "
        "first, several at a time, with its own close and checks for each item; `--note \"<text>\"` "
        "guides one item's first round and `--tool <family>` chooses one item's builder; run it in the background |"
    ),
}]
