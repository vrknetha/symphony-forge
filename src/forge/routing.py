"""Compatibility path for forge.workflows.routing."""
import sys

from .workflows import routing

sys.modules[__name__] = routing
