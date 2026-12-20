"""Compatibility path for forge.workflows.runner_log."""
import sys

from .workflows import runner_log

sys.modules[__name__] = runner_log
