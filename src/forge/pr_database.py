"""Compatibility path for forge.workflows.pr_database."""
import sys

from .workflows import pr_database

sys.modules[__name__] = pr_database
