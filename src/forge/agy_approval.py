"""Compatibility path for the Antigravity approval transcript adapter."""
import sys

from forge.adapters import agy_approval

sys.modules[__name__] = agy_approval
