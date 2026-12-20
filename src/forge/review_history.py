"""Compatibility path for forge.workflows.review_history."""
import sys

from .workflows import review_history

sys.modules[__name__] = review_history
