"""Compatibility path for forge.workflows.db_boundaries."""
import sys

from .workflows import db_boundaries

sys.modules[__name__] = db_boundaries
