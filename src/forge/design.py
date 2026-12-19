"""Compatibility path for forge.workflows.design."""
import sys

from .workflows import design

sys.modules[__name__] = design
