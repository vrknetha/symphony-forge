"""Antigravity's workspace startup hook response."""
from contextlib import redirect_stdout
from functools import wraps
from io import StringIO
import json
import os


def context(hook):
    @wraps(hook)
    def run(args):
        if not os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
            return hook(args)
        if os.environ.get("FORGE_WORKER"):
            return 0
        with redirect_stdout(StringIO()) as output:
            status = hook(args)
        print(json.dumps({"injectSteps": [
            {"systemMessage": {"systemMessage": output.getvalue()}}
        ]}))
        return status

    return run
