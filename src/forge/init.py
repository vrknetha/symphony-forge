"""Compatibility path for forge.workflows.init."""
import sys

from .workflows import init

sys.modules[__name__] = init
