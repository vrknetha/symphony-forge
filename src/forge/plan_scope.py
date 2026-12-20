"""Compatibility path for forge.workflows.plan_scope."""
import sys

from .workflows import plan_scope

sys.modules[__name__] = plan_scope
