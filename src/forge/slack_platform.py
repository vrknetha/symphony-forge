"""Compatibility path for the state Slack platform helpers."""
import sys

from forge.state import slack_platform

sys.modules[__name__] = slack_platform
