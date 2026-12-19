"""Compatibility path for forge.workflows.codex."""
import sys

from .workflows import codex

sys.modules[__name__] = codex
