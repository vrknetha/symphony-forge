"""Compatibility path for forge.workflows.time_records."""
import sys

from .workflows import time_records

sys.modules[__name__] = time_records
