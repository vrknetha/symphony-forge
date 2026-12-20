"""Compatibility path for forge.workflows.feature_python."""
import sys

from .workflows import feature_python

sys.modules[__name__] = feature_python
