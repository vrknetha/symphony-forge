"""Compatibility names for repository operations and the remaining workflow helpers."""
from __future__ import annotations

import os
import re
import subprocess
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
    if name in ("start_base", "_starts_work", "_start_pin", "check_pin", "resume_pin",
                "run_release", "uv_env", "_older"):
        from forge.workflows import pins
        return getattr(pins, name)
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


def claude_output(top: Path, item: str, ran: dict[str, Any], event: dict[str, Any], *,
                  tracker: Any = None) -> str:
    """Read the same tool actions and result diagnostics for Claude workers and readers, and keep
    the model, effort, session and token use for the run's end."""
    from forge.event_log import record_progress

    if tracker is not None:
        tracker.record_claude_event(event)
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
    if event.get("type") == "result" and not event.get("parent_tool_use_id"):
        ran.update(chat=event.get("session_id"), **claude_tokens(event.get("usage") or {}))
    content = (event.get("message") or {}).get("content", [])
    for tool in content:
        if isinstance(tool, dict) and tool.get("type") == "tool_use":
            record_progress(top, item, run_id,
                            step=worker_step(tool.get("name", "tool"), tool.get("input") or {}))
    if event.get("type") == "result":
        if event.get("parent_tool_use_id"):
            return ""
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
