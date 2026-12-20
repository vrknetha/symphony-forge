"""Compatibility path for forge.workflows.native."""
import sys

from .workflows import native

sys.modules[__name__] = native
