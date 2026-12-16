"""Compatibility path for the state agychat helpers."""
import sys

from forge.state import agychat

sys.modules[__name__] = agychat
