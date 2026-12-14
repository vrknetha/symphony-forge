"""Compatibility path for forge.workflows.feature_api."""
import sys

from .workflows import feature_api

sys.modules[__name__] = feature_api
