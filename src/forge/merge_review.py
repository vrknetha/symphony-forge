"""Compatibility path for forge.workflows.merge_review."""
import sys

from .workflows import merge_review

sys.modules[__name__] = merge_review
