"""One Claude turn, run only by the isolated SDK environment's Python."""
import asyncio
from dataclasses import asdict
import json
import sys

from claude_agent_sdk import (
    AgentDefinition, AssistantMessage, ClaudeAgentOptions, ResultMessage, SystemMessage, TextBlock, ToolUseBlock,
    query,
)

MESSAGE_BUFFER_MIB = 16
MESSAGE_BUFFER_BYTES = MESSAGE_BUFFER_MIB * 1024 * 1024


def emit(event):
    if event.get("type") == "result":
        event = {**event, "errors": event.get("errors") or []}
    print(json.dumps(event, ensure_ascii=False), flush=True)


def event(message):
    """Keep the message fields Forge consumes, in the stream format its log already uses."""
    if isinstance(message, SystemMessage):
        return {**message.data, "type": "system", "subtype": message.subtype}
    if isinstance(message, AssistantMessage):
        content = [{"type": "text" if isinstance(block, TextBlock) else "tool_use", **asdict(block)}
                   for block in message.content if isinstance(block, (TextBlock, ToolUseBlock))]
        payload = {"type": "assistant", "message": {"model": message.model, "content": content}}
        if parent_id := getattr(message, "parent_tool_use_id", None):
            payload["parent_tool_use_id"] = parent_id
        if (usage := getattr(message, "usage", None)) is not None:
            payload["message"]["usage"] = usage
        if msg_id := getattr(message, "message_id", None):
            payload["message"]["id"] = msg_id
        if sid := getattr(message, "session_id", None):
            payload["session_id"] = sid
        return payload
    if isinstance(message, ResultMessage):
        return {"type": "result", **asdict(message)}
    return {"type": type(message).__name__, **asdict(message)}


async def turn(request):
    read_only = request["permission_mode"] == "plan"
    options = ClaudeAgentOptions(
        cwd=request["cwd"], model=request["model"], effort=request["effort"],
        permission_mode=request["permission_mode"], resume=request.get("resume"),
        session_id=request.get("session_id"), add_dirs=request["add_dirs"],
        env={"FORGE_WORKER": "1"}, max_buffer_size=MESSAGE_BUFFER_BYTES,
        system_prompt={"type": "preset", "preset": "claude_code"},
        setting_sources=[] if read_only else ["user", "project", "local"],
        disallowed_tools=["Bash", "Edit", "Write", "NotebookEdit"] if read_only else [],
        strict_mcp_config=read_only,
        mcp_servers={},
        agents={name: AgentDefinition(**definition) for name, definition in request["agents"].items()},
        stderr=lambda line: print(line, file=sys.stderr, flush=True))
    failed = False
    async for message in query(prompt=request["prompt"], options=options):
        if output := event(message):
            emit(output)
        if isinstance(message, ResultMessage):
            failed = failed or message.is_error
    return 1 if failed else 0


if __name__ == "__main__":
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        status = asyncio.run(turn(json.load(sys.stdin)))
    except Exception as error:
        # The pinned SDK puts its overflow diagnostic in the decode error's line field.
        if getattr(error, "line", None) == (
                f"JSON message exceeded maximum buffer size of {MESSAGE_BUFFER_BYTES} bytes"):
            emit({"type": "buffer_limit", "mib": MESSAGE_BUFFER_MIB})
        # ResultError retains CLI diagnostics, including a missing resume session.
        if isinstance(getattr(error, "data", None), dict):
            emit({"type": "result", **error.data})
        print(str(error), file=sys.stderr, flush=True)
        status = getattr(error, "exit_code", None) or 1
    sys.exit(status)
