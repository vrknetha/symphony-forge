"""Compatibility path for forge.workflows.function_selection."""
import sys

from .workflows import function_selection

sys.modules[__name__] = function_selection
