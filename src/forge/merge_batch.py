"""Compatibility path for forge.workflows.merge_batch."""
import sys

from .workflows import merge_batch

sys.modules[__name__] = merge_batch
