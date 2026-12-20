"""Compatibility path for forge.workflows.board."""
import sys

from .workflows import board

sys.modules[__name__] = board
