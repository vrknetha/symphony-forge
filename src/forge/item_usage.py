"""Compatibility path for forge.workflows.item_usage."""
import sys

from .workflows import item_usage

sys.modules[__name__] = item_usage
