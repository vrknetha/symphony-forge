"""Compatibility path for forge.workflows.board_trends."""
import sys

from .workflows import board_trends

sys.modules[__name__] = board_trends
