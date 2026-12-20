"""Compatibility path for forge.workflows.runner_recovery."""
import sys

from .workflows import runner_recovery

sys.modules[__name__] = runner_recovery
