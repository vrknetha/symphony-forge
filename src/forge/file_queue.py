"""Compatibility path for forge.workflows.file_queue."""
import sys

from .workflows import file_queue

sys.modules[__name__] = file_queue
