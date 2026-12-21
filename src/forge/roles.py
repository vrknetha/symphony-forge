"""Compatibility path for forge.workflows.roles."""
import sys

from .workflows import roles

sys.modules[__name__] = roles
