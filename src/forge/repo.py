"""Compatibility names for repository operations and the remaining workflow helpers."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

from forge import __version__
from forge.git import transport
from forge.git.git_objects import blob_hash, commit_log
from forge.git.item_records import _item_file, _work_branch, commit_state, read_state, ready_path, roadmap, write_state
from forge.git.settings import (
    _config_text, _pin, _sample_settings, _signoff_texts, _with_local, config, default_config,
    grouped, is_prototype, merge_setting, pytest_split, review_settings, sample_data, set_version,
)
from forge.git.transport import (
    CACHES, NETWORK, TEST_PATHS, WORK_BRANCH_REFS, _blob_lock, _common_path, _immutable_git_read,
    _land_command, blob_bytes, blob_texts, checkout_changes, command_cache, command_fact, current_branch,
    default_branch, fetch_tags, forge_dir, generated_files, git, land_fetch_recovery, merge_open, quote,
    read_blob, replayed_tags, require_finished_merge, resolve_commit, root,
)
from forge.state import Refused, refuse
from forge.state.item_records import ITEM, add_step, date_transitions, now, state_path, without_size_stop
from forge.state.settings import (
    CHOICES, CLAUDE_GRILL_DEFAULT, DEFAULTS, DESIGN_DEFAULTS, EXPLORE_DEFAULTS, FAMILIES, KEYS, KINDS,
    LOCAL, REFUSALS, SIGNOFF, SUBAGENTS, SUBAGENT_DEFAULT, VERSION, WORKER_DEFAULTS, _config_problem,
    _models_problem, design_models, model_source, models, setting_sources, subagent_budget, test_place,
    user_facing, worker, worker_family, worker_models,
)


def __getattr__(name: str) -> Any:
    if name == "_command_cache":
        return transport._command_cache
    if name in ("work_log", "record_timing", "record_event", "record_progress", "record_run"):
        from forge import event_log
        return getattr(event_log, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def run(*args: str, cwd: str | os.PathLike[str] | None = None,
        input: str | None = None, env: dict[str, str] | None = None,
        timeout: float | None = None, retry_github: bool = True) -> subprocess.CompletedProcess[str]:
    """Keep GitHub request policy above the shared process runner."""
    def execute():
        return transport.run(*args, cwd=cwd, input=input, env=env, timeout=timeout)

    if args[0] != "gh":
        return execute()
    from forge.git import github

    done = (github.request(args, lambda: github.run(args, execute, cwd))
            if retry_github else github.run(args, execute, cwd))
    if args[:3] == ("gh", "pr", "merge") and not done.returncode:
        # Merges must show at once; other pull request changes wait for the minute cache.
        (forge_dir(cwd) / "prs-cache.json").unlink(missing_ok=True)
    return done


def worker_step(name: str, inputs: dict[str, Any]) -> str:
    """Describe only the tool's action, never its output or message contents."""
    actions = {"webSearch": "searching the web", "imageGeneration": "generating an image",
               "sleep": "waiting", "subAgentActivity": "working with a helper",
               "enteredReviewMode": "reviewing", "exitedReviewMode": "finishing the review",
               "contextCompaction": "compacting context"}
    if name in actions:
        return actions[name]
    command = inputs.get("command")
    if isinstance(command, str):
        return "committing" if re.search(r"\bgit\s+commit\b", command) else "running " + " ".join(command.split())
    path = inputs.get("file_path") or inputs.get("path")
    return ("editing " if name in ("Edit", "Write", "fileChange") else "reading ") + " ".join(str(path).split()) if path else "using " + name


def claude_output(top: Path, item: str, ran: dict[str, Any], event: dict[str, Any]) -> str:
    """Read the same tool actions and result diagnostics for Claude workers and readers, and keep
    the model, effort, session and token use for the run's end."""
    from forge.event_log import record_progress

    run_id = ran["run_id"]
    if event.get("type") == "system" and event.get("subtype") == "init":
        chosen = {key: event[key] for key in ("model", "effort") if key in event}
        record_progress(top, item, run_id, **chosen)
        ran.update(chosen)
    response = event.get("response") or {}
    if event.get("type") == "control_response" and response.get("request_id") == "forge-live-settings":
        applied = (response.get("response") or {}).get("applied") or {}
        chosen = {key: applied[key] for key in ("model", "effort") if key in applied}
        record_progress(top, item, run_id, **chosen)
        ran.update(chosen)
    if event.get("type") == "result":
        ran.update(chat=event.get("session_id"), **claude_tokens(event.get("usage") or {}))
    content = (event.get("message") or {}).get("content", [])
    for tool in content:
        if isinstance(tool, dict) and tool.get("type") == "tool_use":
            record_progress(top, item, run_id,
                            step=worker_step(tool.get("name", "tool"), tool.get("input") or {}))
    if event.get("type") == "result":
        return str(event.get("result") or "\n".join(
            [str(event.get("subtype", "")), *event.get("errors", [])])) + "\n"
    return "".join(c.get("text", "") + "\n" for c in content
                   if isinstance(c, dict) and c.get("type") == "text")


def claude_tokens(usage: dict[str, Any]) -> dict[str, int | None]:
    """Claude's token use in Codex's terms: input counts cached input too; Claude has no
    reasoning count."""
    reported = {key: count for key, count in usage.items() if type(count) is int}
    total = reported.get("input_tokens")
    if total is not None:
        total += sum(reported.get(key, 0) for key in (
            "cache_read_input_tokens", "cache_creation_input_tokens"))
    return {"input_tokens": total, "cached_input_tokens": reported.get("cache_read_input_tokens"),
            "output_tokens": reported.get("output_tokens"), "reasoning_output_tokens": None}


def coordinator() -> str | None:
    """The coordinating app, if one can be identified."""
    from forge.state.agychat import coordinator_app

    return coordinator_app()


def route(cfg: dict[str, Any], tool: str, *, command: str, item: str) -> str:
    """A round runs natively in its coordinating app, otherwise through the tool's kit."""
    if os.environ.get("FORGE_RUNNER") == "1":
        return "kit"
    here = coordinator()
    if cfg["tools"] not in ("both", "antigravity") and here is None:
        refuse(REFUSALS["no_session"], command=command, item=item)
    return "native" if tool == here and here != "antigravity" else "kit"


def start_base(top: Path) -> str:
    """Keep runtime selection and branch creation on the same fetched commit."""
    def fetch() -> str:
        if base := os.environ.pop("FORGE_START_BASE", ""):
            return resolve_commit(top, base)
        from forge import task

        return resolve_commit(top, task.main_ref())

    return command_fact("start base", top, fetch)


def _starts_work(words: str, item: str, top: Path) -> bool:
    if words == "fix start":
        return not any(arg.partition("=")[0] == "--parent" for arg in sys.argv[3:])
    if words == "handback" and re.fullmatch(r"intake-[0-9a-f]{64}", item):
        from forge.state.run_files import read_record

        pending = read_record(_item_file(top, item, ".json", "Grill")).get("pending") or {}
        return "intake" in pending.get("result", {})
    return words in ("story new", "start")


def _start_pin(top: Path) -> bool:
    if run("git", "remote", "get-url", "origin", cwd=top).returncode:
        return False
    forwarded = "FORGE_START_BASE" in os.environ
    base = start_base(top)
    if (text := read_blob(top, f"{base}:forge.toml")) is None:
        return False
    pin = _pin(text)
    if not forwarded and _older(pin) and pin == _pin((top / "forge.toml").read_text("utf-8")):
        return False  # Keep the existing pending-upgrade rule when both pins agree.
    if forwarded or not VERSION.fullmatch(pin):
        _config_text(text)
        return True
    source = tomllib.loads(text).get("repo") == "forge-source" and all(
        run("git", "cat-file", "-e", f"{base}:{name}", cwd=top).returncode == 0
        for name in ("src/forge/cli.py", "uv.lock"))
    if pin == __version__:
        try:
            _config_text(text)
            return True
        except Refused:
            if not source:
                raise
    if not source:
        if not shutil.which("uv"):
            refuse(REFUSALS["pin"], installed=f"v{__version__}", pinned=f"v{pin}", package_version=pin)
        sys.exit(run_release(f"v{pin}", sys.argv[1:], top, start_base=base))
    from forge import land

    sys.exit(land.run_start_checkout(top, base, sys.argv[1:]))


def check_pin(cwd: str | os.PathLike[str] | None = None, item: str = "", words: str = "",
              tool: str | None = None) -> None:
    """Run the release forge.toml pins through uv when the installed Forge isn't it, else refuse.

    A folder outside git, or a repo with no forge.toml yet (before init or migrate), has no pin.
    On the default branch a newer Forge runs while an upgrade fix waits: the default branch as last
    fetched still pins an older one, and a fix worktree pins the installed one.
    """
    from forge.git import github
    github.wait_for_reset = words in ("close", "merge", "land")
    if words == "work":
        from forge.worker import prepare
        _, top, _, _ = prepare(item, tool)
        if merge_open(top):
            return  # The installed Forge must recover this merge before reading its pin.
        cwd = top  # Select the release in the refreshed item, even from another checkout.
    else:
        done = run("git", "rev-parse", "--show-toplevel", cwd=cwd)
        if done.returncode:
            return
        top = Path(done.stdout.strip())
    if words == "land":
        from forge import story

        if ITEM.fullmatch(item):
            branches = ((f"task/{item.replace('/', '-')}",) if "/" in item
                        else (f"fix/{item}", f"forge/{item}"))
            trees = story.worktrees(top)
            for branch in branches:
                if branch in trees:
                    require_finished_merge(trees[branch], item)
        require_finished_merge(top, item)
    if not (top / "forge.toml").is_file():
        return
    try:
        if _starts_work(words, item, top) and _start_pin(top):
            return
    except subprocess.CalledProcessError as exc:
        from forge.cli import REFUSALS as CLI_REFUSALS

        refuse(CLI_REFUSALS["failed"], command=" ".join(map(str, exc.cmd[:2])),
               problem=(exc.stderr or exc.stdout or f"exit code {exc.returncode}").strip())
    if words == "land" or (words != "handback" and (top / "src/forge/cli.py").is_file()):
        from forge import land
        if (status := land.checkout_pin(top, item if words == "land" else "", sys.argv[1:])) is not None:
            sys.exit(status)
    opening = ""
    if words == "handback" and ITEM.fullmatch(item):
        from forge.native import opening_pin
        opening = opening_pin(top, item)
    older, retired = _pin(text := (top / "forge.toml").read_text(encoding="utf-8")), re.search(r"^\s*aws_runners\s*=", text, re.M)
    pinned = opening or (older if retired and VERSION.fullmatch(older) and _older(older) else config(top)["version"].removeprefix("v"))  # only an older pin reads aws_runners
    if pinned == __version__:
        return
    from forge import story

    trees = story.worktrees(top)
    here = {path: _pin((path / "forge.toml").read_text(encoding="utf-8"))
            for path in trees.values() if (path / "forge.toml").is_file()}
    landed_ref = story.landed_ref(top)
    landed = _pin(story.show(top, landed_ref, "forge.toml") or "")
    # Task start must update its story before an old checkout can hand it to the old release.
    if (words == "task start" and (task := ITEM.fullmatch(item)) and task["task"]
            and landed_ref == f"origin/{default_branch(top)}" and _older(pinned, landed)):
        return
    branch = current_branch(top)
    if not opening and branch == default_branch(top) and _older(pinned) and _older(landed):
        upgrade = next((branch[4:] for branch, path in trees.items()
                        if branch.startswith("fix/") and here.get(path) == __version__), "")
        if upgrade and not retired:  # else the old pin reads it
            print(f"Forge v{__version__} runs here while the upgrade in fix {upgrade} waits for its "
                  "merge.", file=sys.stderr)
            return
    branches = (f"fix/{item}", f"forge/{item}", f"task/{item.replace('/', '-')}", f"story/{item}")
    folder = next((trees[branch] for branch in branches if item and branch in trees), None)
    if not opening and folder is not None and folder != top and here.get(folder) == __version__:
        refuse(REFUSALS["pin_elsewhere"], item=item, folder=folder, installed=f"v{__version__}",
               pinned=f"v{pinned}", words=words)
    # Run the pinned release through uv instead, unless this already is that run (no loop).
    if shutil.which("uv") and os.environ.get("FORGE_PINNED_RUN") != f"v{pinned}":
        advice = (f" Merge origin/{default_branch(top)} into this branch to use Forge v{__version__} "
                  "and its rules." if _older(pinned) and landed == __version__
                  and landed_ref == f"origin/{default_branch(top)}"
                  and branch and branch != default_branch(top) else "")
        print(f"Forge v{__version__} is installed, but this repo pins v{pinned}, so v{pinned} runs "
              f"through uv.{advice}", file=sys.stderr)
        sys.exit(run_release(f"v{pinned}", sys.argv[1:], cwd))
    refuse(REFUSALS["pin"], installed=f"v{__version__}", pinned=f"v{pinned}", package_version=pinned)


def resume_pin(top: Path, previous: str, rounds: int | None = None, *, accepted: bool = False,
               before: list[str] | None = None) -> None:
    """Hand a running command to a changed pin, finishing its nested close when needed."""
    release = "v" + _pin((top / "forge.toml").read_text(encoding="utf-8"))
    if release == previous or release == f"v{__version__}" or not VERSION.fullmatch(release):
        return
    print(f"Forge pin changed from {previous} to {release}; "
          f"continuing forge {sys.argv[1]} with {release}.", flush=True)
    if rounds is not None:
        os.environ["FORGE_LAND_ROUNDS"] = str(rounds)
    if accepted:
        os.environ["FORGE_CLOSE_ACCEPTED"] = "1"
    from forge import land
    # The selected release can remove this checkout. A waiting parent must not
    # hold its current directory open on Windows; children still start in top.
    os.chdir(forge_dir(top).parent.parent)
    land.release_for_handoff()
    if before and (status := run_release(release, before, top)):
        sys.exit(status)
    sys.exit(run_release(release, sys.argv[1:], top))


def run_release(release: str, args: list[str], cwd: str | os.PathLike[str] | None,
                *, start_base: str = "") -> int:
    """Run through uv. A pending handback uses the package for its opening release."""
    from forge import land
    handback = args[:1] == ["handback"]
    land._release_lock()  # A note command may already hold the land lock before pin selection.
    source = None if handback or start_base else land.checkout_command(Path(cwd or ".").resolve())
    env = {**uv_env(), "FORGE_PINNED_RUN": release}
    if start_base:
        env["FORGE_START_BASE"] = start_base
    if handback or start_base:
        env.pop("PYTHONPATH", None)  # Keep the invoking checkout out of the released package's imports.
    return subprocess.run(
        [*(source or [shutil.which("uv") or "uv", "tool", "run", "--from",
                      f"symphony-forge=={release.removeprefix('v')}", "forge"]), *args],
        cwd=cwd, env=env).returncode


def uv_env() -> dict[str, str]:
    """Keep a git hook's repository variables out of uv and the Forge it starts."""
    return {key: value for key, value in os.environ.items()
            if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")}


def _older(version: str, target: str = __version__) -> bool:
    """The version is a release older than the target (the installed Forge by default)."""
    release, installed = (re.match(r"(\d+)\.(\d+)\.(\d+)", v) for v in (version, target))
    return bool(release and installed and
                tuple(map(int, release.groups())) < tuple(map(int, installed.groups())))


def _is_same_or_inside(path: Path, folder: Path) -> bool:
    norm_path = Path(os.path.normcase(os.path.realpath(path)))
    norm_folder = Path(os.path.normcase(os.path.realpath(folder)))
    if norm_path.is_relative_to(norm_folder):
        return True
    try:
        if not folder.exists():
            return False
    except OSError:
        return False
    real_path = Path(os.path.realpath(path))
    for candidate in (real_path, *real_path.parents):
        try:
            if os.path.samefile(candidate, folder):
                return True
        except OSError:
            continue
    return False


def leave_folder(folder: Path, destination: Path) -> bool:
    """Move the current process to destination if its cwd is equal to or inside folder."""
    try:
        cwd = Path.cwd()
    except OSError:
        os.chdir(destination)
        return True
    if _is_same_or_inside(cwd, folder):
        os.chdir(destination)
        return True
    return False
