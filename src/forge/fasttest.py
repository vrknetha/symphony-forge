"""Compatibility path for forge.workflows.fasttest."""
import sys

from .workflows import fasttest

sys.modules[__name__] = fasttest
