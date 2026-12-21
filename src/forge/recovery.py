"""Compatibility path for forge.workflows.recovery."""
import sys

from .workflows import recovery

sys.modules[__name__] = recovery
