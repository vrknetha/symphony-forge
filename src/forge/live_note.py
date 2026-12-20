"""Compatibility path for the Codex live-note adapter."""
import sys

from forge.adapters import live_note

sys.modules[__name__] = live_note
