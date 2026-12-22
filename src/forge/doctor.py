"""Compatibility path for forge.workflows.doctor."""
import sys

from .workflows import doctor

sys.modules[__name__] = doctor
