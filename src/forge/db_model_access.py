"""Compatibility path for the state model access helpers."""
import sys

from forge.state import db_model_access

sys.modules[__name__] = db_model_access
