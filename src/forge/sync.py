"""Compatibility path for forge.workflows.sync."""
import sys

from .workflows import sync

sys.modules[__name__] = sync
