"""Compatibility path for forge.workflows.upgrade."""
import sys

from .workflows import upgrade

sys.modules[__name__] = upgrade
