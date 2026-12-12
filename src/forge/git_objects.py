"""Compatibility path for Git object helpers."""
import sys

from forge.git import git_objects

sys.modules[__name__] = git_objects
