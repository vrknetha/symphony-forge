"""Compatibility path for forge.workflows.land."""
import sys

from .workflows import land

sys.modules[__name__] = land
