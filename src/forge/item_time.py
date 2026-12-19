"""Compatibility path for forge.workflows.item_time."""
import sys

from .workflows import item_time

sys.modules[__name__] = item_time
