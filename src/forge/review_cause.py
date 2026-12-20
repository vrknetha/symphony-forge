"""Compatibility path for forge.workflows.review_cause."""
import sys

from .workflows import review_cause

sys.modules[__name__] = review_cause
