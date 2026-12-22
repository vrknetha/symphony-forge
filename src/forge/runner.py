"""Compatibility path for forge.workflows.runner."""
import sys

from .workflows import runner

sys.modules[__name__] = runner
