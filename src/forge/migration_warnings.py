"""Compatibility path for forge.workflows.migration_warnings."""
import sys

from .workflows import migration_warnings

sys.modules[__name__] = migration_warnings
