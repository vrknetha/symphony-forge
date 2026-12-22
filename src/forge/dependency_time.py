"""Compatibility path for forge.workflows.dependency_time."""
import sys

from .workflows import dependency_time

sys.modules[__name__] = dependency_time
