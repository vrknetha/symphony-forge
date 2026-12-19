"""Compatibility path for the packaged UI skills location."""
import sys

from forge.state import design_payload

sys.modules[__name__] = design_payload
