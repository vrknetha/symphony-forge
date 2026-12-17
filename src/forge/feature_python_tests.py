"""Compatibility path for forge.workflows.feature_python_tests."""
import sys

from .workflows import feature_python_tests

sys.modules[__name__] = feature_python_tests
