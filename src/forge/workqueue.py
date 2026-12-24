"""Compatibility path for forge.workflows.workqueue."""
import sys

from .workflows import workqueue

sys.modules[__name__] = workqueue
