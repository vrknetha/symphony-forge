"""Compatibility path for forge.workflows.releases."""
import sys

from .workflows import releases

sys.modules[__name__] = releases
