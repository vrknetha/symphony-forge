"""Compatibility path for forge.workflows.ask."""
import sys

from .workflows import ask

sys.modules[__name__] = ask
