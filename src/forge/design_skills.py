"""Compatibility path for forge.workflows.design_skills."""
import sys

from .workflows import design_skills

sys.modules[__name__] = design_skills
