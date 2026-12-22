"""Compatibility path for forge.workflows.fullrun."""
import sys

from .workflows import fullrun

sys.modules[__name__] = fullrun
