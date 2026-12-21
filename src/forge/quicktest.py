"""Compatibility path for forge.workflows.quicktest."""
import sys

from .workflows import quicktest

sys.modules[__name__] = quicktest
