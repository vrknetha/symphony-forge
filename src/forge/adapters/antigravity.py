"""Run Antigravity sessions over its newline-delimited Agent Client Protocol."""
from __future__ import annotations

from contextlib import AbstractContextManager, contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from threading import Timer
from typing import Any, Callable

from forge.adapters.process_control import GROUP, _stop, identity
from forge.git.transport import quote
from forge.state import Refused, refuse
from forge.state.event_log import record_progress

MINIMUM = (1, 5, 12)
PROGRAM = os.environ.get("AGY_BIN") or "agy"
INSTALL = "install Antigravity CLI 1.5.12 or newer (https://antigravity.google/docs/getting-started), then run agy and sign in"
OLD = "Antigravity {version} is installed, and Forge needs 1.5.12 or newer."
SIGNED_OUT = "Antigravity is not signed in."
FULL_FLAGS = ("--dangerously-skip-permissions",)
_GIT_PREPARATION_ENV = "FORGE_AGY_GIT_PREPARATION_ENV"


class NoSession(Exception):
    """The server no longer has the requested conversation."""


def _version(text: str) -> tuple[int, ...]:
    match = re.search(r"\b(\d+)\.(\d+)\.(\d+)\b", text)
    return tuple(map(int, match.groups())) if match else ()


def version() -> str:
    try:
        result = subprocess.run([PROGRAM, "--version"], capture_output=True,
                                text=True, check=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def problem(installed: str | None = None) -> str:
    installed = version() if installed is None else installed
    if not installed:
        return "Forge cannot run the Antigravity CLI (agy)."
    return OLD.format(version=installed) if _version(installed) < MINIMUM else ""


def _permission(params: dict, mode: str, questions: list[str], tool_kinds: dict[str, str]) -> dict:
    tool = params["toolCall"]
    options = params["options"]
    if tool.get("toolCallId", "").startswith("interaction_"):
        names = ", ".join(option["name"] for option in options)
        questions.append(f"\n\nQuestion: {tool['title']} (options: {names})")
        return {"outcome": "cancelled"}
    kind = tool.get("kind") or tool_kinds.get(tool.get("toolCallId"))
    allow = mode == "full" or kind in ("read", "search", "execute", "think")
    kinds = (("allow_always", "allow_once") if mode == "full" else ("allow_once",)) if allow else ("reject_once",)
    for option_kind in kinds:
        for option in options:
            if option["kind"] == option_kind:
                return {"outcome": "selected", "optionId": option["optionId"]}
    return {"outcome": "cancelled"}


def turn(item: str, prompt: str, *, cwd: Path, mode: str, model: str, effort: str,
         again: str, ran: dict, resume: str | None, group: bool, probe: bool,
         extract_json: Callable[[str], dict] | None, exact_effort: bool,
         log: Path, kind: str, profile: Callable[[], Path], worker_env: Callable[[], dict[str, str]],
         agent_process: Callable[[subprocess.Popen[str], Path], AbstractContextManager],
         worker_step: Callable[[str, dict[str, Any]], str],
         on_usage: Callable[[dict[str, int | None]], None] | None = None) -> dict:
    questions, chunks = [], []
    refused_tools: list[str] = []
    message_id = None
    message_starts = [0]
    tool_names: dict[str, str] = {}
    tool_kinds: dict[str, str] = {}
    read_refusal = ("A tool was refused in read-only mode. File-writing tools, web tools, tool servers "
                    "and destructive commands are blocked. Continue the original request using the "
                    "supplied evidence and read-only commands and file tools in the repo copy.")
    unfinished = (("{detail}", "") if probe else
                  ("Antigravity ended its turn without finishing ({detail}); see {log}.", "{again}"))
    try:
        folder = profile()
        program = shutil.which(PROGRAM)
        if not program:
            raise FileNotFoundError(PROGRAM)
        command = [str(Path(program).absolute()), "acp", "--gemini-dir", str(folder)]
        if mode == "full":
            command.extend(FULL_FLAGS)
        env = worker_env()
        if mode == "read":
            # Git settings used to prepare evidence must not change the agent's shell.
            for key, value in json.loads(env.pop(_GIT_PREPARATION_ENV, "{}")).items():
                if value is None:
                    env.pop(key, None)
                else:
                    env[key] = value
        with log.open("a", encoding="utf-8") as out, subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=out, text=True, encoding="utf-8",
            **(GROUP if group else {}),
        ) as process, agent_process(process, log), _probe_deadline(process, probe):
            assert process.stdin is not None and process.stdout is not None
            serial = 0

            def send(message: dict) -> None:
                process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                process.stdin.flush()

            def call(method: str, params: dict) -> dict:
                nonlocal serial, message_id
                serial += 1
                send({"id": serial, "method": method, "params": params})
                for line in process.stdout:
                    message = json.loads(line)
                    name = message.get("method")
                    data = message.get("params", {})
                    if name and "id" in message:
                        answer: dict[str, Any]
                        if name == "session/request_permission":
                            outcome = _permission(data, mode, questions, tool_kinds)
                            tool = data["toolCall"]
                            tool_id = tool.get("toolCallId")
                            id_only = (mode == "read" and tool_id and not tool.get("kind")
                                       and not tool_id.startswith("interaction_"))
                            if (kind == "review" or kind == "ask" and not (tool_id or "").startswith("interaction_")
                                    or tool_kinds.get(tool_id) == "execute"
                                    or id_only or mode == "read" and tool.get("kind") == "execute") and (
                                outcome["outcome"] == "cancelled" or any(
                                option["kind"] == "reject_once" and option["optionId"] == outcome.get("optionId")
                                for option in data["options"]
                            )):
                                refused_tools.append(tool.get("title") or tool_names.get(tool_id) or tool_id
                                                     or tool.get("name") or tool.get("kind") or "unknown tool")
                                message_starts.append(len(chunks))
                            answer = {"result": {"outcome": outcome}}
                        else:
                            answer = {"error": {"code": -32601, "message": "Method not found"}}
                        send({"id": message["id"], **answer})
                    elif name == "session/update":
                        update = data.get("update", {})
                        event = update.get("sessionUpdate")
                        if event == "agent_message_chunk":
                            if kind == "review" and (current_id := update.get("messageId")) != message_id:
                                message_starts.append(len(chunks))
                                message_id = current_id
                            chunks.append(update.get("content", {}).get("text", ""))
                        if mode == "read" and event in ("tool_call", "tool_call_update"):
                            tool_id = update.get("toolCallId")
                            tool_kind = update.get("kind") or (
                                "execute" if update.get("name") == "run_command" else None)
                            if tool_id and tool_kind:
                                tool_kinds[tool_id] = tool_kind
                            if event == "tool_call":
                                message_starts.append(len(chunks))
                                if tool_id and (title := update.get("title") or update.get("name")):
                                    tool_names[tool_id] = title
                            raw_output = update.get("rawOutput")
                            if ((kind in ("ask", "review") or tool_kinds.get(tool_id) == "execute")
                                    and update.get("status") == "failed" and isinstance(raw_output, str)
                                    and "permission check failed" in raw_output.lower()):
                                refused_tools.append(update.get("title") or tool_names.get(tool_id)
                                                     or update.get("name") or update.get("kind") or tool_id or "unknown tool")
                                message_starts.append(len(chunks))
                        if event == "tool_call":
                            raw = update.get("rawInput") or {}
                            action = update.get("kind")
                            if not probe and (run_id := ran.get("run_id")) and action in ("execute", "edit", "read"):
                                step = worker_step("Edit" if action == "edit" else action,
                                    {"command": raw.get("CommandLine"), "path": raw.get("Path") or
                                     next(iter(update.get("locations", [])), {}).get("path")})
                                record_progress(log.parent, item, run_id, step=step)
                    elif message.get("id") == serial:
                        if "error" not in message:
                            return message.get("result") or {}
                        error = message["error"]
                        detail = str(error.get("message", error))
                        lowered = detail.lower()
                        if "trajectory not found" in lowered or (
                            method == "session/resume" and (error.get("code") == -32002
                            or "session not found" in lowered or "unknown session" in lowered)
                        ):
                            raise NoSession()
                        if any(word in lowered for word in (
                            "sign in", "signed in", "authenticate", "authentication required", "log in",
                        )):
                            step = "run agy and sign in with Google, or with a Gemini API key or Vertex AI"
                            if os.environ.get("SSH_CONNECTION"):
                                step += f" (over ssh, sign in for Forge's profile: agy acp --gemini-dir {quote(folder)} --login)"
                            refuse((SIGNED_OUT, f"{step}, then {{again}}"), again=again)
                        refuse(unfinished, detail=detail, log=log, again=again)
                refuse(unfinished, detail="no answer", log=log, again=again)

            init = call("initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            version = init.get("agentInfo", {}).get("version", "")
            if _version(version) < MINIMUM:
                refuse((OLD, "run agy update, then {again}"), version=version, again=again)
            capabilities = init.get("agentCapabilities", {}).get("sessionCapabilities", {})
            if capabilities.get("resume") is None:
                refuse(unfinished, detail="session resume is unavailable", log=log, again=again)
            context = {"cwd": str(cwd), "mcpServers": []}
            session = (call("session/resume", {**context, "sessionId": resume}) if resume
                       else call("session/new", context))
            if probe:
                if not session.get("sessionId"):
                    refuse(unfinished, detail="Antigravity did not start a session")
                process.stdin.close()
                process.wait()
                if process.returncode:
                    refuse(unfinished, detail="Antigravity did not finish the sign-in check")
                return session
            chat = resume or session["sessionId"]
            ran["chat"] = chat
            options = {option["id"]: option for option in session.get("configOptions", [])}

            def select(option_id: str, value: str) -> None:
                changed = call("session/set_config_option", {
                    "sessionId": chat, "configId": option_id, "value": value,
                })
                options.update({option["id"]: option for option in changed.get("configOptions", [])})

            def offered(option_id: str) -> list[str]:
                return [value["value"] for value in options.get(option_id, {}).get("options", [])]

            if model != "default":
                if model not in offered("model"):
                    refuse(("Antigravity offers no model {model} on this account; it offers {values}.",
                                 "ask the owner, then set models.{kind}.antigravity in forge.toml, then {again}"),
                                model=model, values=", ".join(offered("model")), kind=kind, again=again)
                select("model", model)
            current = options["model"]["currentValue"]
            levels = offered("thought_level")
            if effort and effort in levels:
                select("thought_level", effort)
            elif exact_effort:
                refuse(("Antigravity's {model} cannot use thinking level {effort}. Available levels: {values}.",
                             "{retry}. Use an available --effort level or omit --effort."),
                            model=current, effort=effort, values=", ".join(levels) or "none",
                            retry=again.replace(f" and --effort {effort}", ""))
            elif effort:
                print(f"Antigravity's {current} has no thinking level {effort}; it runs at its own level.")
            level = options.get("thought_level", {}).get("currentValue")
            print(f"Antigravity runs {current} at {level or 'its own level'}.", flush=True)
            ran.update(model=current, effort=level)
            usage: dict[str, int | None] = {
                "inputTokens": None, "cachedReadTokens": None, "cachedWriteTokens": None,
                "outputTokens": None, "thoughtTokens": None,
            }
            tokens: dict[str, int | None] = {}

            def ask(text: str) -> dict:
                result = call("session/prompt", {
                    "sessionId": chat, "prompt": [{"type": "text", "text": text}],
                })
                reported = result.get("usage")
                for key in usage:
                    value = reported.get(key) if isinstance(reported, dict) else None
                    previous = usage[key]
                    if type(value) is int:
                        usage[key] = (previous if previous is not None else 0) + value
                if on_usage is not None:
                    on_usage(dict(usage))
                cached = usage["cachedReadTokens"]
                input_tokens = usage["inputTokens"]
                total_input = (input_tokens + cached
                               if input_tokens is not None and cached is not None else input_tokens)
                tokens.update(input_tokens=total_input,
                              cached_input_tokens=cached, output_tokens=usage["outputTokens"],
                              reasoning_output_tokens=usage["thoughtTokens"])
                ran.update(tokens)
                return result

            def review_report(result: dict) -> str:
                if not (extract_json and refused_tools and result.get("stopReason") in ("end_turn", "cancelled")):
                    return ""
                # Tool calls can interrupt the text stream. Autoreview validates the report.
                messages = ["".join(chunks[start:end]) for start, end in
                            zip(message_starts, message_starts[1:] + [len(chunks)]) if start < end]
                for text in (*reversed(messages), "".join(chunks + questions)):
                    try:
                        completion = extract_json(text).get("review_completion")
                    except (SystemExit, ValueError, RecursionError):
                        continue
                    if completion in ("complete", "incomplete"):
                        return text
                return ""

            result = ask(prompt)
            report = review_report(result)
            # ACP permission requests can omit the tool kind.
            stop = result.get("stopReason")
            retry = (not report if extract_json else kind == "ask" or stop == "cancelled"
                     or not "".join(chunks[message_starts[-1]:]).strip())
            before_retry = len(refused_tools)
            if refused_tools and stop in ("end_turn", "cancelled") and retry:
                chunks.clear()
                questions.clear()
                message_starts[:] = [0]
                message_id = None
                result = ask(read_refusal
                             + (" Return the JSON review report specified in the original request." if extract_json else ""))
                report = review_report(result)
                if not extract_json and kind != "ask" and (
                    len(refused_tools) > before_retry or not "".join(chunks).strip()
                ):
                    refuse(unfinished, detail="a tool was refused", log=log, again=again)
            stop = result.get("stopReason")
            if kind == "ask" and stop == "end_turn":
                if not "".join(chunks).strip():
                    raise Refused("Antigravity finished without answer text.", again)
                if len(refused_tools) == before_retry:
                    refused_tools.clear()
                if refused_tools:
                    raise Refused("Antigravity could not finish the answer.", again)
            if stop != "end_turn" and not (extract_json and refused_tools):
                refuse(unfinished, detail=stop or "no answer", log=log, again=again)
            process.stdin.close()
            response = {"session": chat, "text": "".join(chunks + questions), "stop": stop,
                        "model": current, "tokens": tokens}
            if refused_tools:
                response["refused_tool"] = " ".join(refused_tools[-1].split()) or "unknown tool"
                response["report"] = report
            return response
    except Refused as error:
        if kind == "ask" and refused_tools:
            names = dict.fromkeys(" ".join(name.split()) or "unknown tool" for name in refused_tools)
            raise Refused(f"Refused calls: {', '.join(names)}.\n{error}", "", error.code) from None
        raise
    except (OSError, ValueError, KeyError, TypeError) as error:
        refuse(unfinished, detail=str(error), log=log, again=again)


@contextmanager
def _probe_deadline(process: subprocess.Popen[str], probe: bool):
    if not probe:
        yield
        return
    def stop() -> None:
        if process.poll() is None:
            _stop(identity(process.pid) or {"pid": process.pid}, True)
    timer = Timer(30, stop)
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        timer.join()
