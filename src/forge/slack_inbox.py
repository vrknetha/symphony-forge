"""Compatibility path for the state Slack inbox helpers."""
import sys

from forge.state import slack_inbox

sys.modules[__name__] = slack_inbox
