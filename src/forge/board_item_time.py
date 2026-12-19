"""Compatibility path for forge.workflows.board_item_time."""
import sys

from .workflows import board_item_time

sys.modules[__name__] = board_item_time
