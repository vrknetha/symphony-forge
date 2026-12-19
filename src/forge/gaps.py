"""Compatibility path for forge.workflows.gaps."""
import sys

from .workflows import gaps

sys.modules[__name__] = gaps
