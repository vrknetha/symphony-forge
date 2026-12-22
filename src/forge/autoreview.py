"""Compatibility path for forge.workflows.autoreview."""
import sys

from .workflows import autoreview

sys.modules[__name__] = autoreview
