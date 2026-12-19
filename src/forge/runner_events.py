"""Compatibility path for the native OS runner event adapter."""
import sys

from forge.adapters import runner_events

sys.modules[__name__] = runner_events
