"""Compatibility path for forge.workflows.escapes."""
import sys

from .workflows import escapes

sys.modules[__name__] = escapes
