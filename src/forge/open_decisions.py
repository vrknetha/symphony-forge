"""Compatibility path for forge.workflows.open_decisions."""
import sys

from .workflows import open_decisions

sys.modules[__name__] = open_decisions
