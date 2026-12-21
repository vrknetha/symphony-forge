"""Compatibility path for forge.workflows.task."""
import sys

from .workflows import task

sys.modules[__name__] = task
