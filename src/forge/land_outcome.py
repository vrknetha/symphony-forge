"""Compatibility path for forge.workflows.land_outcome."""
import sys

from .workflows import land_outcome

sys.modules[__name__] = land_outcome
