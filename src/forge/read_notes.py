"""Compatibility path for forge.workflows.read_notes."""
import sys

from .workflows import read_notes

sys.modules[__name__] = read_notes
