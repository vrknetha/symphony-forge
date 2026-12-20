"""Compatibility path for forge.workflows.story."""
import sys

from .workflows import story

sys.modules[__name__] = story
