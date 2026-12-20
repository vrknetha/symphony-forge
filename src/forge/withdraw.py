"""Compatibility path for forge.workflows.withdraw."""
import sys

from .workflows import withdraw

sys.modules[__name__] = withdraw
