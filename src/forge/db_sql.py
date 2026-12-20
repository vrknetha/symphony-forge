"""Compatibility path for the state SQL parser helpers."""
import sys

from forge.state import db_sql

sys.modules[__name__] = db_sql
