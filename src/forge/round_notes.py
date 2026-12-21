"""Compatibility path for forge.workflows.round_notes."""
import sys

from .workflows import round_notes

sys.modules[__name__] = round_notes
