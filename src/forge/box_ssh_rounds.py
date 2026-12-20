"""Compatibility path for forge.workflows.box_ssh_rounds."""
import sys

from .workflows import box_ssh_rounds

sys.modules[__name__] = box_ssh_rounds
