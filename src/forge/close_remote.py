"""Compatibility path for forge.workflows.close_remote."""
import sys

from .workflows import close_remote

sys.modules[__name__] = close_remote
