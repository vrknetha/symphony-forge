"""Compatibility path for forge.workflows.owner_choices."""
import sys

from .workflows import owner_choices

sys.modules[__name__] = owner_choices
