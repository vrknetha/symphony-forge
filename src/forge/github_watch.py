"""Compatibility path for forge.workflows.github_watch."""
import sys

from .workflows import github_watch

sys.modules[__name__] = github_watch
