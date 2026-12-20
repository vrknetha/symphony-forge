"""Compatibility path for forge.workflows.runner_batch."""
import sys

from .workflows import runner_batch

sys.modules[__name__] = runner_batch
