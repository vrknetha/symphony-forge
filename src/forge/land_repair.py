"""Compatibility path for forge.workflows.land_repair."""
import sys

from .workflows import land_repair

sys.modules[__name__] = land_repair
