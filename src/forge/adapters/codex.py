"""Drive the pinned Codex SDK in its own process and record its turn events."""
from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from forge.adapters import sdk_env as sdk
from forge.adapters.process_control import GROUP as GROUP
from forge.adapters.process_control import _alive as _alive
from forge.adapters.process_control import _stop as _stop
from forge.adapters.process_control import identity as identity
from forge.adapters.process_control import kill_driver_group
from forge.adapters.sdk_env import READY as READY
from forge.git.item_records import _item_file as _item_file
from forge.git.transport import git, run
from forge.state import refuse
from forge.state.event_log import record_progress
from forge.state.item_records import now
from forge.state.locks import _one_at_a_time as _one_at_a_time
from forge.state.run_files import RECORD_REFUSAL
from forge.state.run_files import append_turn as _append
from forge.state.run_files import read_record as _json
from forge.state.run_files import write_record as _record

# The one SDK version Forge drives. Moving it is a deliberate change that reruns the contract and
# smoke tests.
SDK_PIN = "0.177.1"
# Written last by the install, so a half-finished install never looks ready.
# Loads the SDK and makes its client, which starts no server, to see it has the approval handler
# Forge replaces. Then runs its bundled Codex program with --version (a missing program, a failing
# one or a hang raises), and prints both package versions and what the program said.
PROBE = ("import importlib.metadata as m, subprocess, sys, openai_codex, openai_codex.client, "
         "codex_cli_bin; "
         "hasattr(openai_codex.client.CodexClient(), '_approval_handler') or "
         "sys.exit('the SDK client has no _approval_handler for Forge to replace'); "
         "said = subprocess.run([codex_cli_bin.bundled_codex_path(), '--version'], "
         "capture_output=True, text=True, timeout=30, check=True).stdout.split(); "
         "print(*(f'{name} {m.version(name)}' "
         "for name in ('openai-codex', 'openai-codex-cli-bin')), ' '.join(said), sep=', ')")
WANTED = f"openai-codex {SDK_PIN}, openai-codex-cli-bin {SDK_PIN}, codex-cli {SDK_PIN}"
# Both packages at the pin, and the program's output ending in it.
GOOD = re.compile(re.escape(f"openai-codex {SDK_PIN}, openai-codex-cli-bin {SDK_PIN}, ")
                  + rf"(.* )?{re.escape(SDK_PIN)}")

# The driver the SDK's Python runs for one turn, in a process group of its own, so the driver, the
# app-server it starts and whatever that starts can be stopped together.
TURN = Path(__file__).with_name("codex_turn.py")
# The Codex setting each key of a kind's [models] entry overrides. The app-server reads a dotted
# key as a path, as `codex -c` does, so it sets one setting inside [agents] and keeps the rest.
OVERRIDES = {"model": "model", "effort": "model_reasoning_effort",
             "subagents": "agents.default_subagent_model",
             "subagent_effort": "agents.default_subagent_reasoning_effort"}
QUIET = {"model_verbosity": "low", "model_reasoning_summary": "none",
         "memories.use_memories": False, "skills.bundled.enabled": False,
         "developer_instructions": "Write no progress commentary. Write only the final handoff and any question."}

REFUSALS = {
    "chat_owner": ("More than one worktree holds docs/specs/{item}.md, so sync can't tell which "
                   "branch owns its earlier reader chat.", ""),
    "chat_origin": ("Codex has no starting commit for the earlier reader chat of "
                    "docs/specs/{item}.md, so sync can't tell which branch owns it.", ""),
    "chat_dirty": ("The chat record at {path} has uncommitted changes, so sync left it alone.",
                   "commit or undo those changes, then forge sync"),
    "install": ("uv {step} failed while installing the Codex SDK: {said}", "forge doctor --fix"),
    "untrusted": ("Codex doesn't trust this project, so it would skip Forge's hooks; Forge starts "
                  "no Codex turn here.", "{fix}"),
    # One line: the review in Codex's /hooks is the next step, so the refusal has no Next line.
    "hook": ("Codex doesn't trust the project's {hook} in {path} and it isn't Forge's, so Forge "
             "started no Codex turn; review it in Codex's /hooks, then run forge {command} {item} "
             "again.", ""),
    "handler": ("Forge couldn't put in its handler that declines every Codex request, so it "
                "started no conversation.", "forge doctor --fix"),
    "start": ("Codex didn't start within two minutes, so Forge stopped it; its log is {log}.",
              "forge {command} {item}"),
    "driver": ("Forge can't read the start time and command of its Codex driver, process {pid}, "
               "so it stopped the driver before any conversation.", "forge {command} {item}"),
    "server": ("Forge can't read the start time and command of the Codex app-server, process "
               "{pid}, so it stopped Codex before any conversation.", "forge {command} {item}"),
    "old_run": ("forge {command} {item} is running on an earlier Forge release, which doesn't save "
                "its own chat, so sync can't move that chat yet.",
                "let forge {command} {item} finish, then forge sync"),
    "busy": ("forge {command} {item} is already running as process {pid}, and only one runs per "
             "item; wait for it to finish.", "forge {command} {item}"),
    "unknown": ("Forge can't read the start time and command of process {pid}, so it can't tell "
                "who holds {lock}; it counts it as held.",
                "delete {lock} once no forge {command} runs on {item}"),
    "leftover": ("Process {pid}, which an earlier forge {command} {item} left, may still be "
                 "running Codex, and Forge can't read its start time and command to be sure, so "
                 "it counts it as running.", "stop process {pid} if it runs, then forge {command} "
                 "{item}"),
    "running": ("Codex says the last turn of {item} is still running, so Forge starts no second "
                "one.", "wait for it to end in the Codex app, then forge {command} {item}"),
    "unread": ("Codex didn't say how the last turn of {item} ended, so Forge starts no second one; "
               "its log is {log}.", "forge {command} {item}"),
    "record": RECORD_REFUSAL,
}
# The token counts an end line carries, blank when Codex reports none.
TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens")
USAGE_FIELDS = {"inputTokens": "input_tokens", "cachedInputTokens": "cached_input_tokens",
                "outputTokens": "output_tokens", "reasoningOutputTokens": "reasoning_output_tokens"}


def sdk_env() -> Path:
    """The SDK's environment, with the user's other app data. XDG_DATA_HOME moves it."""
    return sdk.data_root() / "codex-sdk" / f"openai-codex-{SDK_PIN}"


def sdk_problem(cache: Path | None = None) -> str:
    """Why the pinned SDK can't be used, in one sentence, or "" when it can."""
    env = sdk_env()
    if not installed():
        return f"The Codex SDK {SDK_PIN} isn't installed in {env}."
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with _one_at_a_time(cache):
            marker = env / READY
            try:
                stamp = marker.stat().st_mtime_ns
            except FileNotFoundError:
                return sdk_problem()
            key = [str(marker.resolve()), stamp]
            saved = _json(cache)
            if saved.get("marker") == key and isinstance(saved.get("problem"), str):
                return saved["problem"]
            problem = sdk_problem()
            _record(cache, marker=key, problem=problem)
            return problem
    done = run(str(sdk.python(env)), "-c", PROBE)
    said = (done.stdout.strip() or done.stderr.strip()
            or f"it exited with status {done.returncode} without output").splitlines()[-1]
    if done.returncode or not GOOD.fullmatch(said):
        return f"The Codex SDK in {env} should be {WANTED}, but its Python says: {said}"
    return ""


def install() -> None:
    """Install the pinned SDK with uv into a fresh environment; the ready marker goes in last."""
    env = sdk_env()
    print(f"Installing the Codex SDK {SDK_PIN} into {env} with uv (about 300 MB).", flush=True)
    sdk.install(env, "openai-codex", SDK_PIN, REFUSALS["install"])
    print(f"Installed the Codex SDK {SDK_PIN} in {env}.")


def installed() -> bool:
    """Whether the pinned SDK, which is how Forge runs Codex, is installed."""
    return sdk.installed(sdk_env(), SDK_PIN)


def fast_said(selection: dict[str, Any]) -> str:
    """Say which speed Forge requested, without claiming Codex confirmed it."""
    if not selection.get("fast_wanted"):
        return "Codex speed: normal requested for this turn."
    if selection.get("tier", "default") != "default":
        return "Codex Fast: requested for this turn."
    return (f"Codex Fast: wanted, but {selection['model']} doesn't offer it, so this turn requests "
            "normal speed.")


def request(checkout: Path, kind: str, name: str, prompt: str, sandbox: str, *,
            config: dict[str, Any], hooks: list, thread: str | None, read: bool,
            archive: bool, ephemeral: bool, fast: bool | None, attach: dict[str, Any] | None,
            same_thread: bool, fresh_prompt: str | None) -> dict[str, Any]:
    root = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir",
                    cwd=checkout)).resolve().parent
    data: dict[str, Any] = {
        "cwd": str(checkout), "root": str(root), "name": name, "prompt": prompt, "sandbox": sandbox,
        "config": config, "thread": thread, "read": read, "archive": archive, "kind": kind,
        "ephemeral": ephemeral, "hooks": hooks,
    }
    if fast is not None:
        data["fast"] = fast
    if attach is not None:
        data.update(attach=True, **attach)
    if same_thread:
        data["same_thread"] = True
    if fresh_prompt is not None:
        data["fresh_prompt"] = fresh_prompt
    data["config"].update(QUIET)
    return data


def turn(checkout: Path, item: str, kind: str, command: str, log: Path, *,
         request: dict[str, Any], fresh: str, approval: str | None, note: str | None,
         echo: bool, activity: contextlib.AbstractContextManager[dict[str, Any]],
         env: dict[str, str], agent_started: Callable[[int, Path], None],
         listen: Callable[[Path, str, Callable[[str], dict[str, Any]]], contextlib.AbstractContextManager],
         prepare: Callable[[dict[str, Any]], None], on_thread: Callable[[str, Path], None],
         record_event: Callable[..., str], worker_step: Callable[[str, dict[str, Any]], str],
         usage_tracker: Any = None) -> dict[str, Any]:
    name = request["name"]
    record, turns = (_item_file(checkout, item, suffix, kind) for suffix in (".json", ".log"))
    started: dict[str, Any] = {}
    continued: dict[str, Any] = {}
    result: dict[str, Any] = {"conversation": None, "turn": None, "status": None, "text": None,
                              "usage": None}
    turn_usage: dict[str, int] = {}
    refused, server, untrusted = "", None, {}
    before_selection = []
    selected = request["read"] or request["archive"] or request.get("attach", False)
    # Codex writes any Unicode, and whoever reads this (a console, an agent, a test) reads UTF-8.
    # A Windows pipe's legacy code page would print the names' "·" as a byte UTF-8 can't read.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]  # CLI stdout is a text stream.
    with activity as ran, \
            log.open("a", encoding="utf-8", buffering=1) as out, subprocess.Popen(
            [str(sdk.python(sdk_env())), str(TURN)], cwd=checkout, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
            errors="replace", env=env, **GROUP) as driver, \
            contextlib.ExitStack() as channels:
        agent_started(driver.pid, log)
        if usage_tracker is not None:
            usage_tracker.set_run(ran.get("run_id"), ran.get("round"))
        out.write(f"--- forge {command} {item} at {now()}\n")
        started_by: dict[str, Any] | None = None

        writing = threading.Lock()
        answered = threading.Event()
        reply: dict[str, Any] = {}
        pending_note = ""

        def write(line: str) -> None:
            with writing:
                driver.stdin.write(line + "\n")
                driver.stdin.flush()

        def steer(message: str) -> dict[str, Any]:
            # The listener handles one sender at a time. Only the output loop can
            # confirm delivery, and it must stay free to acknowledge other records.
            nonlocal pending_note
            pending_note = message
            reply.clear()
            answered.clear()
            try:
                write(json.dumps({"note": message}))
            except (OSError, ValueError):  # stdin closed
                return {}
            answered.wait()
            return reply

        def recorded() -> None:
            """Tell the driver the id it sent is on record, so it goes on."""
            with contextlib.suppress(OSError):  # a driver that has gone waits for nothing
                write("recorded")

        def save_helper_usage(helper: dict[str, Any]) -> None:
            conv = result.get("conversation")
            hid = helper.get("thread_id") if isinstance(helper, dict) else None
            if not (conv and isinstance(hid, str) and hid and isinstance(helper, dict)):
                return
            cumulative = helper.get("cumulative")
            model = helper.get("model")
            has_cumulative = isinstance(cumulative, dict) and bool(cumulative)
            has_model = isinstance(model, str) and bool(model)
            if not (has_cumulative or has_model):
                return
            saved = _json(record)
            updates: dict[str, Any] = {}
            if has_cumulative:
                all_saved = dict(saved.get("helper_usage") or {})
                conv_map = dict(all_saved.get(conv) or {})
                conv_map[hid] = cumulative
                all_saved[conv] = conv_map
                updates["helper_usage"] = all_saved
            if has_model:
                all_models = dict(saved.get("helper_models") or {})
                model_map = dict(all_models.get(conv) or {})
                model_map[hid] = model
                all_models[conv] = model_map
                updates["helper_models"] = all_models
            _record(record, **updates)
        try:
            for line in driver.stdout:
                try:
                    said = json.loads(line)
                except ValueError:
                    said = None
                if not isinstance(said, dict):  # the driver's own output, such as a traceback
                    text = line.rstrip("\n")
                elif "driver" in said:
                    # The driver on record before it hears the request, so its group can always be
                    # stopped. Read once it says it runs: a macOS framework Python starts itself
                    # again under another command first, and the first one would match nothing.
                    started_by = identity(driver.pid)
                    if "command" not in (started_by or {}):
                        driver.kill()  # it hasn't read the request, so it has started nothing yet
                        refused = "driver"
                        break
                    _record(record, driver=started_by, app_server=None)
                    # One line, and stdin stays open: the driver ends its group once Forge's closes.
                    prepare(request)
                    if usage_tracker is not None and request.get("thread"):
                        saved = _json(record)
                        saved_helpers = (saved.get("helper_usage") or {}).get(request["thread"])
                        if isinstance(saved_helpers, dict) and saved_helpers:
                            request["helper_usage"] = saved_helpers
                        saved_models = (saved.get("helper_models") or {}).get(request["thread"])
                        if isinstance(saved_models, dict) and saved_models:
                            request["helper_models"] = saved_models
                    write(json.dumps(request))
                    if ran.get("run_id") and os.environ.get("FORGE_BOX_GUEST") != "1":
                        with contextlib.suppress(OSError, subprocess.CalledProcessError):
                            channels.enter_context(listen(checkout, ran["run_id"], steer))
                    text = ""
                elif "steered" in said or "unconfirmed" in said:
                    if said.get("steered"):
                        out.write(json.dumps({"note": pending_note, "at": now(),
                                              "turn": said["steered"]}) + "\n")
                    reply.update(said)
                    answered.set()
                    text = ""
                elif "pid" in said:
                    server = said["pid"]
                    found = identity(server)
                    if "command" not in (found or {}):  # nothing to stop it by after a crash
                        _stop(started_by, group=True)  # the group has the app-server too
                        refused = "server"
                        break
                    _record(record, app_server=found)
                    recorded()
                    text = f"Codex app-server: process {server}"
                elif "refused" in said:
                    refused, text, untrusted = said["refused"], "", said
                elif control := next((key for key in ("read", "archived", "attached") if key in said), None):
                    result[control], text = said[control], ""
                    if control == "read":
                        result["start"] = said.get("start")
                elif "attachment_failed" in said:
                    text = f"Could not attach the pull request to the Codex chat: {said['attachment_failed']}"
                elif "project" in said:
                    text = f"project={said['project']}"
                elif "project_skipped" in said:
                    text = f"project_skipped={said['project_skipped']}"
                elif "fresh" in said:  # Codex couldn't resume the conversation
                    fresh, text = said["fresh"], ""
                elif "billing" in said:
                    if usage_tracker is not None:
                        usage_tracker.set_billing(said["billing"])
                    text = ""
                elif "attempt_start" in said:
                    if usage_tracker is not None:
                        usage_tracker.start(is_retry=bool(said.get("is_retry")), model=said.get("model"))
                    text = ""
                elif "attempt_failed" in said:
                    if usage_tracker is not None:
                        usage_tracker.fail()
                    text = ""
                elif "helper_start" in said:
                    if usage_tracker is not None:
                        usage_tracker.start_helper(said["helper_start"])
                    save_helper_usage(said["helper_start"])
                    text = ""
                elif "helper_update" in said:
                    if usage_tracker is not None:
                        usage_tracker.update_helper(said["helper_update"])
                    save_helper_usage(said["helper_update"])
                    text = ""
                elif "helper_finish" in said:
                    if usage_tracker is not None:
                        usage_tracker.finish_helper(said["helper_finish"])
                    save_helper_usage(said["helper_finish"])
                    text = ""
                elif "selection" in said:
                    if usage_tracker is not None:
                        usage_tracker.set_model(said["selection"].get("model"))
                    if ran.get("run_id"):
                        record_progress(log.parent, item, ran["run_id"],
                                        model=said["selection"]["model"],
                                        effort=said["selection"]["effort"])
                        ran.update(model=said["selection"]["model"], effort=said["selection"]["effort"])
                    text = "\n".join(filter(None, [fast_said(said["selection"]),
                                                  *before_selection]))
                    before_selection.clear()
                    selected = True
                elif "speed" in said:
                    started.update(said["speed"])
                    record_event(checkout, item, "codex speed", run_id=ran.get("run_id"),
                                 **said["speed"])
                    text = ""
                elif "thread" in said:
                    if request.get("same_thread") and (not said["continued"] or said["thread"] != request["thread"]):
                        break
                    result["conversation"] = said["thread"]
                    if usage_tracker is not None:
                        usage_tracker.set_thread(said["thread"])
                    continued = {"continued": said["continued"],
                                 "fresh_start": None if said["continued"] else fresh}
                    # Codex may start the turn before Forge logs it, so a crash between the two
                    # leaves this for recover() to find the turn by. The turn starts from HEAD now,
                    # before Codex can commit anything. A new conversation drops the old one's
                    # ending HEAD, which a rewritten history may no longer hold.
                    begun = git("rev-parse", "HEAD", cwd=checkout)
                    ended = {} if said["continued"] else {"head": None}
                    pending = {"kind": kind, "start": begun, **continued,
                               **({"note": note} if note is not None else {})}
                    _record(record, conversation=said["thread"], checkout=str(checkout),
                            approval=approval, pending=pending, **ended,
                            **({"start": begun} if not said["continued"] else {}))
                    on_thread(said["thread"], record)
                    recorded()
                    text = f'Codex conversation "{name}": {said["thread"]}'
                    if not said["continued"] and fresh != "first turn":
                        text = f"Starting a new Codex conversation, because {fresh}.\n{text}"
                elif "turn" in said:
                    turn_usage.clear()
                    result["turn"] = said["turn"]
                    if usage_tracker is not None:
                        usage_tracker.set_model(said.get("model"))
                    started = {"conversation": result["conversation"], "turn": said["turn"],
                               "kind": kind, "started": now(),
                               **{key: said[key] for key in ("model", "fast_wanted", "requested_tier", "tier")},
                               **({"note": note} if note is not None else {})}
                    _append(turns, started)
                    _record(record, start=begun, pending=None, **continued)
                    text = ""
                elif "retry" in said:  # Codex was at capacity: the driver sends the turn again
                    result.update(status=None, text=None, usage=None)
                    _record(record, pending=pending)
                    recorded()
                    if ran.get("run_id"):
                        record_progress(log.parent, item, ran["run_id"], retry_at=(
                            datetime.fromisoformat(now()) + timedelta(seconds=said["retry"])).isoformat())
                    text = (f"Codex is at capacity, so Forge tries the turn again in "
                            f"{said['retry']:g} seconds (attempt {said['attempt']} of {said['of']}).")
                elif "declined" in said:
                    text = f"Declined Codex's request {said['declined']}"
                elif "accepted" in said:
                    text = f"Accepted Codex's request {said['accepted']}"
                elif "usage" in said:
                    if usage_tracker is not None:
                        usage_tracker.update_usage(said["usage"])
                    # The driver reports cumulative counts for this turn. Keep the difference
                    # so repeated updates and retries contribute only the usage they incurred.
                    changed = {}
                    for source, key in USAGE_FIELDS.items():
                        count = said["usage"].get(source)
                        previous = turn_usage.get(key)
                        if count is not None and count != previous:
                            turn_usage[key] = count
                            ran[key] = (ran.get(key) or 0) + count - (previous or 0)
                            changed[key] = ran[key]
                    if changed:
                        ran["chat"] = result["conversation"]
                        record_progress(log.parent, item, ran["run_id"], **changed)
                    text = ""
                elif "status" in said:
                    if usage_tracker is not None:
                        usage_tracker.finish(said["status"])
                    result.update(status=said["status"], text=said.get("text"), usage={
                        key: turn_usage.get(key) for key in TOKENS})
                    ran.update(chat=result["conversation"])
                    _append(turns, {**started, **continued, "status": said["status"],
                                    "ended": now(), **result["usage"]})
                    _record(record, head=git("rev-parse", "HEAD", cwd=checkout))
                    text = f"Codex ended the turn: {said['status']}"
                    text += f" ({said['error']})" if said.get("error") else ""
                else:
                    if said.get("event") in ("item/started", "item/completed") and ran.get("run_id"):
                        tool = (said.get("params") or {}).get("item") or {}
                        if tool.get("type") in ("commandExecution", "fileChange", "webSearch", "mcpToolCall",
                                                "dynamicToolCall", "collabAgentToolCall", "imageView",
                                                "imageGeneration", "sleep", "subAgentActivity",
                                                "enteredReviewMode", "exitedReviewMode", "contextCompaction"):
                            inputs = tool if tool["type"] != "fileChange" else {
                                "path": ", ".join(c.get("path", "") for c in tool.get("changes", []))}
                            tool_name = ".".join(str(v) for v in (tool.get("server") or tool.get("namespace"), tool.get("tool")) if v)
                            record_progress(log.parent, item, ran["run_id"],
                                            step=worker_step(tool_name or tool["type"], inputs))
                    text = _event(said)
                if text:
                    if not selected:
                        before_selection.append(text)
                        continue
                    if echo:
                        print(text, flush=True)
                    out.write(text + "\n")
        finally:  # on an error or Ctrl-C too: the driver ends its group once stdin closes
            with writing, contextlib.suppress(OSError):
                driver.stdin.close()
            answered.set()  # Release a sender before the listener joins on exit.
            for text in before_selection:
                if echo:
                    print(text, flush=True)
                out.write(text + "\n")
            driver.stdout.close()
            try:
                driver.wait(timeout=5)
            except subprocess.TimeoutExpired:  # it can't act (stopped, say): end its group here
                _stop_leftover(record)
                driver.kill()  # not on record yet, it has started nothing
                driver.wait()
            if os.name != "nt" and not kill_driver_group(driver.pid):
                refuse(REFUSALS["leftover"], pid=driver.pid, item=item, command=command)
            if usage_tracker is not None:
                usage_tracker.interrupt()
            ran["outcome"] = result.get("status") or "failed"
    if refused:
        refuse(REFUSALS[refused], log=log, item=item, command=command,
               pid=driver.pid if refused == "driver" else server,
               hook=untrusted.get("hook"), path=untrusted.get("path"))
    return result


def _event(said: dict[str, Any]) -> str:
    """The readable line of a finished item: a message, a command or changed files; else ""."""
    if said.get("event") != "item/completed":
        return ""
    item = (said.get("params") or {}).get("item") or {}
    if item.get("type") == "agentMessage":
        return item.get("text", "")
    if item.get("type") == "commandExecution":
        # The output as a whole once the command ends (its deltas are dropped): the last 40 lines,
        # enough to show why a test failed.
        output = (item.get("aggregatedOutput") or "").rstrip("\n").splitlines()
        cut = [f"(… {len(output) - 40} earlier lines in Codex's own log)"] if len(output) > 40 else []
        return "\n".join([f"$ {item.get('command')} ({item.get('status')})", *cut, *output[-40:]])
    if item.get("type") == "fileChange":
        paths = ", ".join(change.get("path", "") for change in item.get("changes") or [])
        return f"Changed {paths} ({item.get('status')})"
    return ""


def _stop_leftover(record: Path) -> tuple[bool, int | None]:
    """Stop what the item's last call left running: its driver's whole process group when the
    driver still runs as recorded, and its app-server when that does. Returns whether it stopped
    any, and the id of one Forge can't confirm has gone, which counts as running and stays on
    record."""
    saved = _json(record)
    stopped, unknown = False, None
    # By id and start time only: under load ps can read a just-started app-server's program name
    # alone, so the command on record needn't name Codex.
    for key, group in (("driver", True), ("app_server", False)):
        recorded = saved.get(key) or {}
        if not recorded:
            continue
        alive = _alive(recorded)
        if alive:
            _stop(recorded, group)
            stopped, alive = True, _alive(recorded)
        if alive is not False:
            unknown = recorded["pid"]
    return stopped, unknown
