"""Compatibility path for forge.workflows.approval."""
import sys

from .workflows import approval

sys.modules[__name__] = approval
