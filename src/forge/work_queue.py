"""Compatibility path for forge.workflows.work_queue."""
import sys

from .workflows import work_queue

sys.modules[__name__] = work_queue
