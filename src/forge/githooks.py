"""Compatibility path for forge.workflows.githooks."""
import sys

from .workflows import githooks

sys.modules[__name__] = githooks
