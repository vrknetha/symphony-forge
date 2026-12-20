"""Compatibility path for forge.workflows.board_facts."""
import sys

from .workflows import board_facts

sys.modules[__name__] = board_facts
