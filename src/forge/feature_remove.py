"""Compatibility path for forge.workflows.feature_remove."""
import sys

from .workflows import feature_remove

COMMANDS = [{"words": "task feature-check", "help": "Check that a removed feature left nothing behind.",
             "args": [(["plural"], {})], "run": "check", "changes_state": False, "position": 106,
             "listing": "| `forge task feature-check <plural>` | Checks that a removed feature left nothing behind |"}]

feature_remove.COMMANDS = COMMANDS
sys.modules[__name__] = feature_remove
