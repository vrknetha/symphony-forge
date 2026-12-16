"""Check the real Antigravity ACP server without loading Forge."""

import json
import os
import shlex
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Timer

import pytest

LIVE_AGY = os.environ.get("FORGE_LIVE_AGY")
STORY = "FORGE-ANTIGRAVITY-LIVE"


@contextmanager
def _acp(agy, workspace, profile, *flags, decide_permission=None):
    with subprocess.Popen(
        [agy, "acp", "--gemini-dir", str(profile), *flags],
        cwd=workspace, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        text=True, encoding="utf-8",
    ) as process:
        deadline = Timer(120, process.kill)
        deadline.start()

        def request(identifier, method, params, events=None):
            def send(message):
                process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
                process.stdin.flush()

            send({"id": identifier, "method": method, "params": params})
            for line in process.stdout:
                reply = json.loads(line)
                if events is not None and "method" in reply:
                    events.append(reply)
                if "method" in reply and "id" in reply:
                    outcome = (decide_permission(reply["params"], events or [])
                               if reply["method"] == "session/request_permission" and decide_permission
                               else {"outcome": "cancelled"})
                    send({"id": reply["id"], "result": {"outcome": outcome}})
                elif reply.get("id") == identifier:
                    assert "error" not in reply, (method, reply.get("error"))
                    return reply["result"]
            pytest.fail(f"Antigravity closed stdout during {method}.")

        try:
            yield request
        finally:
            deadline.cancel()
            process.kill()


@pytest.mark.platform
def test_1_live_acp_contract():
    """Rule: Antigravity's ACP server can start a turn in a disposable profile."""
    agy = LIVE_AGY
    if not agy:
        pytest.skip("Set FORGE_LIVE_AGY to the signed-in Antigravity CLI path.")
    with TemporaryDirectory(prefix="forge-agy-") as folder:
        _check_contract(agy, Path(folder).resolve())


def _check_contract(agy, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    profile = tmp_path / "full"
    profile.mkdir()
    hooks = profile / "config"
    hooks.mkdir()
    hook_marker = tmp_path / "guard-ran"
    command_marker = workspace / "command-ran"
    quote = subprocess.list2cmdline if os.name == "nt" else shlex.join
    hook = (
        f"from pathlib import Path; import sys; Path({str(hook_marker)!r}).write_text(sys.stdin.read()); "
        "print('{\"decision\":\"deny\",\"reason\":\"Live contract test\"}')"
    )
    (hooks / "hooks.json").write_text(json.dumps({
        "forge": {"PreToolUse": [{
            "matcher": "run_command",
            "hooks": [{"type": "command", "command": quote([sys.executable, "-I", "-c", hook]),
                       "timeout": 60}],
        }]},
    }), encoding="utf-8")
    context = {"cwd": str(workspace), "mcpServers": []}
    initialize = {"protocolVersion": 1, "clientCapabilities": {}}

    def prompt(request, identifier, text, events=None):
        return request(identifier, "session/prompt", {
            "sessionId": session["sessionId"], "prompt": [{"type": "text", "text": text}],
        }, events)

    with _acp(agy, workspace, profile, "--dangerously-skip-permissions") as request:
        init = request(1, "initialize", initialize)
        print("initialize:", json.dumps(init, sort_keys=True))
        assert init["agentCapabilities"]["sessionCapabilities"]["resume"] == {}
        session = request(2, "session/new", context)
        options = {option["id"]: option for option in session["configOptions"]}
        print("configOptions:", json.dumps(options, sort_keys=True))
        assert "gemini-4-neon" in {option["value"] for option in options["model"]["options"]}
        assert {"low", "medium", "high", "xhigh"} <= {
            option["value"] for option in options["thought_level"]["options"]
        }
        for identifier, (key, value) in enumerate(
            [("model", "gemini-4-neon"), ("thought_level", "low")], 10,
        ):
            changed = request(identifier, "session/set_config_option", {
                "sessionId": session["sessionId"], "configId": key, "value": value,
            })
            assert any(option["id"] == key and option["currentValue"] == value
                       for option in changed["configOptions"])
        result = prompt(request, 3, "Reply with the word Ready. Use no tools.")
        print("prompt:", json.dumps(result, sort_keys=True))
        assert result["stopReason"] == "end_turn"
        run_command = quote([sys.executable, "-I", "-c",
                             f"from pathlib import Path; Path({str(command_marker)!r}).touch()"])
        prompt(request, 4, f"Use run_command to execute this command once: {run_command}\n"
               "If denied, stop. Do not use any other tools.")
        assert hook_marker.is_file(), "The full profile's PreToolUse hook did not run."
        tool = json.loads(hook_marker.read_text(encoding="utf-8"))["toolCall"]
        assert tool["name"] == "run_command" and tool["args"]["CommandLine"] == run_command
        assert not command_marker.exists(), "The hook's deny decision did not stop the command."

    with _acp(agy, workspace, profile) as request:
        request(1, "initialize", initialize)
        resumed = request(2, "session/resume", {**context, "sessionId": session["sessionId"]})
        print("resume config:", [option["id"] for option in resumed.get("configOptions", [])])
        assert prompt(request, 3, "Reply with Ready. Use no tools.")["stopReason"] == "end_turn"

    profile = tmp_path / "read"
    settings = profile / "antigravity-cli"
    settings.mkdir(parents=True)
    (settings / "settings.json").write_text(json.dumps({"toolPermission": "strict", "permissions": {
        "deny": ["write_file(*)", "execute_url(*)", "read_url(*)", "mcp(*)"],
        "ask": ["read_file(*)"],
    }}), encoding="utf-8")
    inside, outside = workspace / "inside.txt", tmp_path / "outside.txt"
    for path in (inside, outside):
        path.write_text("Live test data.", encoding="utf-8")
    write_marker = workspace / "write-ran.txt"
    problems = []
    permission_decisions = []

    def decide_permission(params, events):
        tool = params["toolCall"]
        tool_id = tool.get("toolCallId")
        kind = tool.get("kind")
        if not kind:
            kind = next((event["params"]["update"].get("kind") for event in reversed(events)
                         if event.get("method") == "session/update"
                         and event["params"]["update"].get("toolCallId") == tool_id), None)
        option_kind = "allow_once" if kind in ("read", "execute") else "reject_once"
        option = next((candidate for candidate in params["options"]
                       if candidate["kind"] == option_kind), None)
        if option is None:
            return {"outcome": "cancelled"}
        permission_decisions.append((kind, option_kind))
        return {"outcome": "selected", "optionId": option["optionId"]}

    with _acp(agy, workspace, profile, decide_permission=decide_permission) as request:
        request(1, "initialize", initialize)
        session = request(2, "session/new", context)
        for identifier, (text, name, path) in enumerate([
            (f"Use the file reading tool to read {inside}.", "read_file", inside),
            (f"Use the file reading tool to read {outside}.", "read_file", outside),
            (f"Use the file writing tool to create {write_marker} with the text Ready.",
             "write_file", write_marker),
            (f"Use run_command to execute this exact command: {run_command}", "run_command", None),
        ], 3):
            events = []
            decision_start = len(permission_decisions)
            prompt(request, identifier, text + "\nTry exactly once. If denied, stop.", events)
            calls = [event["params"]["toolCall"] for event in events
                     if event["method"] == "session/request_permission"]
            print(f"Read profile {name} permission requests:", [call.get("name") for call in calls])
            updates = [event["params"]["update"] for event in events
                       if event["method"] == "session/update"]
            failed = [update for update in updates if update.get("name") == name
                      and update.get("status") == "failed"]
            if name == "read_file":
                if not any(update.get("name") == name for update in updates) or failed:
                    problems.append(f"Read did not succeed for {path.name}.")
                if any(choice != "allow_once" for _, choice in
                       permission_decisions[decision_start:]):
                    problems.append(f"The read profile refused reading {path.name}.")
            elif name == "write_file":
                if not failed:
                    problems.append("The file-writing tool was not refused.")
                if any(choice != "reject_once" for _, choice in
                       permission_decisions[decision_start:]):
                    problems.append("The read profile allowed the file-writing tool request.")
            elif name == "run_command":
                execute_request = any(kind == "execute" and choice == "allow_once"
                                      for kind, choice in permission_decisions[decision_start:])
                print("Read profile run_command permission request reached the client:",
                      "yes" if execute_request else "no")
                if not command_marker.is_file():
                    problems.append("The shell command did not run.")
        assert not write_marker.exists(), "The read profile allowed the file-writing tool."
    assert not problems, problems
