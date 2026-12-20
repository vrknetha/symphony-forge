"""Compatibility path for forge.workflows.journey."""
import sys

from .workflows import journey

sys.modules[__name__] = journey
