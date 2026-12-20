"""Compatibility path for forge.workflows.citime."""
import sys

from .workflows import citime

sys.modules[__name__] = citime
