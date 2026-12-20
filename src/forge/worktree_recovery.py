"""Compatibility path for forge.workflows.worktree_recovery."""
import sys

from .workflows import worktree_recovery

sys.modules[__name__] = worktree_recovery
