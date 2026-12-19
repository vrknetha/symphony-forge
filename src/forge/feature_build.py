"""Compatibility path for forge.workflows.feature_build."""
import sys

from .workflows import feature_build

sys.modules[__name__] = feature_build
