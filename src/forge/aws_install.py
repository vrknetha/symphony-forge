"""Compatibility path for forge.adapters.aws_install."""
import sys

from forge.adapters import aws_install

sys.modules[__name__] = aws_install
