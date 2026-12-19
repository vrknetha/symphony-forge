"""Compatibility path for forge.workflows.machine."""
import sys

from .workflows import machine

sys.modules[__name__] = machine
