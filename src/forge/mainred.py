"""Compatibility path for forge.workflows.mainred."""
import sys

from .workflows import mainred

sys.modules[__name__] = mainred
