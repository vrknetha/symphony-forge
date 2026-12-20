"""Compatibility path for forge.workflows.host_access."""
import sys

from .workflows import host_access

sys.modules[__name__] = host_access
