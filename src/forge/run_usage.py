"""Compatibility path for token and duration usage receipts."""
import sys

from forge.workflows import run_usage

sys.modules[__name__] = run_usage
