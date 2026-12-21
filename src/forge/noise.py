"""Compatibility path for forge.workflows.noise."""
import sys

from .workflows import noise

sys.modules[__name__] = noise
