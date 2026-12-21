"""Compatibility path for forge.workflows.records."""
import sys

from .workflows import records

sys.modules[__name__] = records
