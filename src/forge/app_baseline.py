"""Compatibility path for forge.workflows.app_baseline."""
import sys

from .workflows import app_baseline

sys.modules[__name__] = app_baseline
