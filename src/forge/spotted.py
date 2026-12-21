"""Compatibility path for forge.workflows.spotted."""
import sys

from .workflows import spotted

sys.modules[__name__] = spotted
