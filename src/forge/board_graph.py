"""Compatibility path for forge.workflows.board_graph."""
import sys

from .workflows import board_graph

sys.modules[__name__] = board_graph
