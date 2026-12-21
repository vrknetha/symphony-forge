"""Compatibility path for forge.workflows.ideas."""
import sys

from .workflows import ideas

sys.modules[__name__] = ideas
