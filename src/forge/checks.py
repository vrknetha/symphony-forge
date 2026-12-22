"""Compatibility path for forge.workflows.checks."""
import sys

from .workflows import checks

sys.modules[__name__] = checks
