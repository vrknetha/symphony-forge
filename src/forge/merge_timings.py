"""Compatibility path for forge.workflows.merge_timings."""
import sys

from .workflows import merge_timings

sys.modules[__name__] = merge_timings
