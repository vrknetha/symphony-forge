"""Compatibility path for forge.workflows.contextsize."""
import sys

from .workflows import contextsize

sys.modules[__name__] = contextsize
