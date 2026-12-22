"""Compatibility path for forge.workflows.review_skip."""
import sys

from .workflows import review_skip

sys.modules[__name__] = review_skip
