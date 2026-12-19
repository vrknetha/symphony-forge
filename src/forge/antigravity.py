"""Compatibility path for forge.workflows.antigravity."""
import sys

from .workflows import antigravity

sys.modules[__name__] = antigravity
