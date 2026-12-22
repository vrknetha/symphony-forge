"""Compatibility path for forge.workflows.slack_transport."""
import sys

from .workflows import slack_transport

sys.modules[__name__] = slack_transport
