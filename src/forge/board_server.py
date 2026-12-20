"""Compatibility path for forge.workflows.board_server."""
import sys

from .workflows import board_server

sys.modules[__name__] = board_server
