"""Compatibility path for forge.workflows.review_retry."""
import sys

from .workflows import review_retry

sys.modules[__name__] = review_retry
