"""Compatibility path for forge.workflows.merge_records."""
import sys

from .workflows import merge_records

sys.modules[__name__] = merge_records
