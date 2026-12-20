"""Compatibility path for forge.workflows.testlint."""
import sys

from .workflows import testlint

sys.modules[__name__] = testlint
