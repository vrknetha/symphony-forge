"""Compatibility path for the Slack file attachment adapter."""
import sys

from forge.adapters import slack_files

sys.modules[__name__] = slack_files
