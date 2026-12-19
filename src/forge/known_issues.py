"""Compatibility path for forge.workflows.known_issues."""
import sys

from .workflows import known_issues

sys.modules[__name__] = known_issues
