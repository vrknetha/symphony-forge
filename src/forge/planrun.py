"""Compatibility path for forge.workflows.planrun."""
import sys

from .workflows import planrun

sys.modules[__name__] = planrun
