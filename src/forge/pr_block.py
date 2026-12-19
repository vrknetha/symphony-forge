"""Compatibility path for forge.workflows.pr_block."""
import sys

from .workflows import pr_block

sys.modules[__name__] = pr_block
