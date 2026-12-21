"""Compatibility path for forge.workflows.release_notes."""
import sys

from .workflows import release_notes

sys.modules[__name__] = release_notes
