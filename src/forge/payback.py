"""Compatibility path for forge.workflows.payback."""
import sys

from .workflows import payback

sys.modules[__name__] = payback
