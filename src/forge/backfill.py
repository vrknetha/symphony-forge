"""Compatibility path for forge.workflows.backfill."""
import sys

from .workflows import backfill

sys.modules[__name__] = backfill
