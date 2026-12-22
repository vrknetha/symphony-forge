"""Compatibility path for forge.workflows.runner_questions."""
import sys

from .workflows import runner_questions

sys.modules[__name__] = runner_questions
