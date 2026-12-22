"""Compatibility path for forge.workflows.owner_touches."""
import sys

from .workflows import owner_touches

sys.modules[__name__] = owner_touches
