"""Compatibility path for forge.workflows.ui_checks."""
import sys

from .workflows import ui_checks

sys.modules[__name__] = ui_checks
