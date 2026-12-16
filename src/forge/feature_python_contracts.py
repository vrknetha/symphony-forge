"""Compatibility path for forge.workflows.feature_python_contracts."""
import sys

from .workflows import feature_python_contracts

sys.modules[__name__] = feature_python_contracts
