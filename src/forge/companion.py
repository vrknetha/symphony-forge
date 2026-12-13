"""Compatibility path for forge.workflows.companion."""
import sys

from .workflows import companion

sys.modules[__name__] = companion
