"""Compatibility path for forge.workflows.worker."""
import sys

from .workflows import worker

sys.modules[__name__] = worker
