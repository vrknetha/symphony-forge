"""Compatibility path for forge.adapters.claude_sdk."""
import sys

from forge.adapters import claude_sdk

sys.modules[__name__] = claude_sdk
