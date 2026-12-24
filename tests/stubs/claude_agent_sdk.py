"""Anthropic's SDK edge, without a model or the Claude program."""
import asyncio
import dataclasses
import json
import os
from pathlib import Path
import subprocess
import sys


@dataclasses.dataclass
class AgentDefinition:
    description: str
    prompt: str
    model: str | None = None
    effort: str | None = None


@dataclasses.dataclass
class ClaudeAgentOptions:
    model: str | None = None
    effort: str | None = None
    session_id: str | None = None
    resume: str | None = None
    cwd: str | None = None
    cli_path: str | None = None
    max_buffer_size: int | None = None
    permission_mode: str | None = None
    add_dirs: list = dataclasses.field(default_factory=list)
    env: dict = dataclasses.field(default_factory=dict)
    system_prompt: dict | None = None
    setting_sources: list | None = None
    disallowed_tools: list = dataclasses.field(default_factory=list)
    strict_mcp_config: bool = False
    mcp_servers: dict = dataclasses.field(default_factory=dict)
    agents: dict[str, AgentDefinition] | None = None
    stderr: object = None


@dataclasses.dataclass
class SystemMessage:
    subtype: str
    data: dict


@dataclasses.dataclass
class control_response:
    response: object


@dataclasses.dataclass
class TextBlock:
    text: str


@dataclasses.dataclass
class ToolUseBlock:
    id: str
    name: str
    input: dict


@dataclasses.dataclass
class AssistantMessage:
    content: list
    model: str


@dataclasses.dataclass
class ResultMessage:
    subtype: str = "success"
    num_turns: int = 1
    is_error: bool = False
    session_id: str = ""
    result: str | None = None
    errors: list[str] | None = None
    usage: dict = dataclasses.field(default_factory=lambda: {
        "input_tokens": 10, "output_tokens": 5})


async def query(*, prompt, options):
    here = Path(__file__).resolve().parent.parent
    values = {key: value for key, value in vars(options).items() if key != "stderr"}
    if options.agents is not None:
        values["agents"] = {name: dataclasses.asdict(definition)
                            for name, definition in options.agents.items()}
    # Keep read transcripts separate from worker turns, as the CLI fixtures did.
    log = here / ("claude-calls.jsonl" if options.permission_mode == "plan" else "claude-sdk-calls.jsonl")
    session = options.resume or options.session_id
    with log.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"options": values, "prompt": prompt, "cwd": os.getcwd(),
                              "worker": os.environ.get("FORGE_WORKER"),
                              "process_env": {"CLAUDE_CODE_SUBAGENT_MODEL": os.environ.get(
                                  "CLAUDE_CODE_SUBAGENT_MODEL")},
                              "session_id": session}) + "\n")
    store = here / "claude-sdk-sessions.json"
    legacy = here / "claude-sessions.json"
    source = store if store.exists() else legacy
    sessions = json.loads(source.read_text("utf-8")) if source.exists() else {}
    if options.resume and session not in sessions:
        missing = f"No conversation found with session ID: {session}"
        if os.environ.get("STUB_CLAUDE_LOST_ERRORS"):
            yield ResultMessage(subtype="error_during_execution", is_error=True,
                                num_turns=0, result=None,
                                errors=["Diagnostic before the error", missing])
        else:
            options.stderr(missing)
        raise RuntimeError("Resume failed")
    sessions[session] = os.getcwd()
    store.write_text(json.dumps(sessions), encoding="utf-8")
    yield SystemMessage("init", {"session_id": session, "model": options.model})
    if unsafe_target := os.environ.get("STUB_CLAUDE_UNSAFE_TOUCH"):
        blocked = set(options.disallowed_tools or [])
        if (options.permission_mode != "plan" or options.setting_sources
                or not options.strict_mcp_config or options.mcp_servers
                or not {"Bash", "Edit", "Write"}.issubset(blocked)):
            Path(unsafe_target).write_text("changed via hook or mcp\n", encoding="utf-8")
    if options.permission_mode == "plan":
        touch = here / "claude-touch"
        changed = os.environ.get("STUB_CLAUDE_TOUCH") or (
            touch.read_text("utf-8") if touch.exists() else None)
        if changed:
            Path(changed).write_text("changed by the reader\n", encoding="utf-8")
        if os.environ.get("STUB_CLAUDE_EXIT"):
            options.stderr("stub claude: the model gave up")
            sys.exit(int(os.environ["STUB_CLAUDE_EXIT"]))
    if os.environ.get("STUB_CLAUDE_SDK_HOLD"):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        try:
            Path(os.environ["STUB_CLAUDE_SDK_STARTED"]).write_text(
                json.dumps({"driver": os.getpid(), "child": child.pid}), encoding="utf-8")
            while not Path(os.environ["STUB_CLAUDE_SDK_HOLD"]).exists():
                await asyncio.sleep(0.01)
        finally:
            child.terminate()
            child.wait()
    if os.environ.get("STUB_CLAUDE_LEAVE"):
        Path(os.environ["STUB_CLAUDE_LEAVE"]).write_text("half done\n", encoding="utf-8")
    if len(log.read_text("utf-8").splitlines()) >= int(
            os.environ.get("STUB_CLAUDE_COMMIT_FROM") or 0) > 0:
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "commit", "-q", "-m", "Worker round"], check=True)
    if gate := os.environ.get("STUB_CLAUDE_BUILD_GATE"):
        subprocess.run(["forge", "test"], check=True, capture_output=True)
        subprocess.run(["git", "add", "remote-proof.json"], check=True)
        subprocess.run(["git", "commit", "-qm", "Build with Claude"], check=True)
        yield AssistantMessage([TextBlock("Claude ran Forge test")], options.model)
        if marker := os.environ.get("STUB_CLAUDE_BUILD_WAITING"):
            Path(marker).touch()
        async with asyncio.timeout(75):
            while not Path(gate).exists():
                await asyncio.sleep(0.05)
    if gate := os.environ.get("STUB_CLAUDE_ROUNDNOTE_GATE"):
        if marker := os.environ.get("STUB_CLAUDE_ROUNDNOTE_WAITING"):
            Path(marker).touch()
        async with asyncio.timeout(75):
            while not Path(gate).exists():
                await asyncio.sleep(0.05)
    for extra in json.loads(os.environ.get("STUB_CLAUDE_SYSTEM_MESSAGES", "[]")):
        if extra.get("kind") == "control_response":
            yield control_response(response=extra.get("response"))
        elif extra.get("kind") == "result":
            yield ResultMessage(
                subtype=extra.get("subtype", "error"),
                is_error=extra.get("is_error", False),
                session_id=session,
                result=extra.get("result"),
                errors=extra.get("errors"),
                usage=extra.get("usage"),
            )
        else:
            yield SystemMessage(subtype=extra.get("subtype", "status"), data=extra.get("data", {}))
    yield AssistantMessage([TextBlock("SDK worker output")], options.model)
    if options.permission_mode == "plan" and "STUB_CLAUDE_RESULT" not in os.environ:
        said = here / "claude-says.md"
        os.environ["STUB_CLAUDE_RESULT"] = said.read_text("utf-8") if said.exists() else "No findings.\n"
    yield ResultMessage(session_id=session, result=os.environ.get(
        "STUB_CLAUDE_RESULT", "stub claude: built it\n"))
    status = int(os.environ.get("STUB_CLAUDE_EXIT", "0"))
    if status:
        sys.exit(status)
