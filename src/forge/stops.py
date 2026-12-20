"""Compatibility path for forge.workflows.stops."""
import sys

from .workflows import stops

sys.modules[__name__] = stops
