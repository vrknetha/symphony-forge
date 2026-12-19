"""Compatibility path for forge.workflows.runner_claim."""
import sys

from .workflows import runner_claim

sys.modules[__name__] = runner_claim
