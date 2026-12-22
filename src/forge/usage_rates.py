"""Compatibility path for forge.workflows.usage_rates."""
import sys

from .workflows import usage_rates

sys.modules[__name__] = usage_rates
