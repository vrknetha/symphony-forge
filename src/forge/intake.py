"""Compatibility path for forge.workflows.intake."""
import sys

from .workflows import intake

sys.modules[__name__] = intake
