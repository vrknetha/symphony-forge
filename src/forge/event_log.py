"""Compatibility path for forge.workflows.event_log."""
import sys

from .workflows import event_log

sys.modules[__name__] = event_log
