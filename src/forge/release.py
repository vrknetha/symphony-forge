"""Compatibility path for forge.workflows.release."""
import sys

from .workflows import release

sys.modules[__name__] = release
