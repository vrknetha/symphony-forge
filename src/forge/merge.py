"""Compatibility path for forge.workflows.merge."""
import sys

from .workflows import merge

sys.modules[__name__] = merge
