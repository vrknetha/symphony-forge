"""Compatibility path for forge.workflows.close."""
import sys

from .workflows import close

sys.modules[__name__] = close
