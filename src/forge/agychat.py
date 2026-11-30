"""Antigravity chat detection and workspace startup response."""
from contextlib import redirect_stdout
from functools import wraps
from io import StringIO
import json
import os


def here() -> str | None:
    # shortcut: manual agy -p also sets the marker, use a chat-only signal when available.
    if (os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
            and "FORGE_WORKER" not in os.environ and "FORGE_RUNNER" not in os.environ):
        return "antigravity"
    return None


def context(hook):
    @wraps(hook)
    def run(args):
        if not os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
            return hook(args)
        if "FORGE_WORKER" in os.environ:
            return 0
        with redirect_stdout(StringIO()) as output:
            status = hook(args)
        print(json.dumps({"injectSteps": [
            {"systemMessage": {"systemMessage": output.getvalue()}}
        ]}))
        return status

    return run
