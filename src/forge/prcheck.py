"""Compatibility path for forge.workflows.prcheck."""
import sys

from .workflows import prcheck

sys.modules[__name__] = prcheck
