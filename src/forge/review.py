"""Compatibility path for forge.workflows.review."""
import sys

from .workflows import review

sys.modules[__name__] = review
