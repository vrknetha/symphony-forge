"""Compatibility path for forge.adapters.process_control."""
import sys

from forge.adapters import process_control

sys.modules[__name__] = process_control
