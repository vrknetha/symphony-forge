"""Compatibility path for forge.workflows.feature."""
import sys

from .workflows import feature

COMMANDS = [{"words": "task feature", "help": "Build a feature from the starter.",
             "args": [(["plural"], {}), (["--one"], {"required": True}),
                      (["--field"], {"action": "append", "required": True})],
             "run": "build", "changes_state": True, "position": 105,
             "listing": "| `forge task feature <plural> --one <singular> --field '<name>:<kind>'` | Builds a feature from the starter |"}]

feature.COMMANDS = COMMANDS
sys.modules[__name__] = feature
