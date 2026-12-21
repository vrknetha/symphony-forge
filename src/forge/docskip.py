"""Compatibility path for the docs-only rule."""
import sys

from forge.state import docskip

sys.modules[__name__] = docskip
