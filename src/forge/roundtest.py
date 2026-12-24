"""Compatibility path for forge.workflows.roundtest."""
import sys

from .workflows import roundtest

sys.modules[__name__] = roundtest
