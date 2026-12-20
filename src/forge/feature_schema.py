"""Compatibility path for forge.workflows.feature_schema."""
import sys

from .workflows import feature_schema

sys.modules[__name__] = feature_schema
