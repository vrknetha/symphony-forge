"""Antigravity chat detection and workspace startup response."""
from contextlib import redirect_stdout
from functools import wraps
from io import StringIO
import json
import os
import sys


def here() -> str | None:
    # shortcut: manual agy -p also sets the marker, use a chat-only signal when available.
    if (os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
            and "FORGE_WORKER" not in os.environ and "FORGE_RUNNER" not in os.environ):
        return "antigravity"
    return None


def context(hook):
    @wraps(hook)
    def run(args):
        payload = {}
        if not sys.stdin.isatty():
            try:
                data = json.load(sys.stdin)
            except ValueError:
                data = None
            if isinstance(data, dict):
                payload = data
        conversation = payload.get("conversationId")
        antigravity = (os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
                       or (payload.get("hookEventName") == "SessionStart"
                           and isinstance(conversation, str) and conversation))
        if (not antigravity or "hook_event_name" in payload
                or os.environ.get("CLAUDECODE") or os.environ.get("CODEX_THREAD_ID")):
            return hook(args, payload)
        if "FORGE_WORKER" in os.environ:
            return 0
        with redirect_stdout(StringIO()) as output:
            status = hook(args, payload)
        if message := output.getvalue():
            print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": message}}]}))
        return status

    return run
