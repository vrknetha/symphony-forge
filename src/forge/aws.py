"""Compatibility path for forge.adapters.aws."""
import sys

from forge.adapters import aws

sys.modules[__name__] = aws
