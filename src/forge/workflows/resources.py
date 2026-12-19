"""Bundled package and checkout resource paths shared across workflow modules."""
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
TEMPLATES = PACKAGE / "templates"
SOURCE = PACKAGE.parents[1]
