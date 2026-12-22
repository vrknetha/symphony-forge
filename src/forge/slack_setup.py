"""Compatibility path for forge.workflows.slack_setup."""
import sys

from .workflows import slack_setup

sys.modules[__name__] = slack_setup
