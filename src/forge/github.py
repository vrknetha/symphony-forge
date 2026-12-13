"""Compatibility path for GitHub requests and their shared quota policy."""
import sys

from forge.git import github

sys.modules[__name__] = github
