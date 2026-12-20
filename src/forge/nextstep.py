"""Compatibility path for forge.workflows.nextstep."""
import sys

from .workflows import nextstep

sys.modules[__name__] = nextstep
