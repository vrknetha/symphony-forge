"""Compatibility path for forge.workflows.box_ssh."""
import sys

from .workflows import box_ssh

sys.modules[__name__] = box_ssh
