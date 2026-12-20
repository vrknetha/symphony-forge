"""Compatibility path for forge.workflows.proof."""
import sys

from .workflows import proof

sys.modules[__name__] = proof
