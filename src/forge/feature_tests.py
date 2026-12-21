"""Compatibility path for forge.workflows.feature_tests."""
import sys

from .workflows import feature_tests

sys.modules[__name__] = feature_tests
