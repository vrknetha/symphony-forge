"""Compatibility path for forge.workflows.plain_english."""
import sys

from .workflows import plain_english

sys.modules[__name__] = plain_english
