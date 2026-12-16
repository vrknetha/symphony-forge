"""Compatibility path for the state score helpers."""
import sys

from forge.state import score

sys.modules[__name__] = score
