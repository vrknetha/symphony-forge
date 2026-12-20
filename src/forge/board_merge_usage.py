"""Compatibility path for forge.workflows.board_merge_usage."""
import sys

from .workflows import board_merge_usage

sys.modules[__name__] = board_merge_usage
