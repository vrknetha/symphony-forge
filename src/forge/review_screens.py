"""Compatibility path for forge.workflows.review_screens."""
import sys

from .workflows import review_screens

sys.modules[__name__] = review_screens
