"""Compatibility path for forge.workflows.runner_view."""
import sys

from .workflows import runner_view

sys.modules[__name__] = runner_view
