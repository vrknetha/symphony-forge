"""Compatibility path for the state Slack formatting helpers."""
import sys

from forge.state import slack_format

sys.modules[__name__] = slack_format
