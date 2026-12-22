"""Compatibility path for forge.workflows.slack_post."""
import sys

from .workflows import slack_post

sys.modules[__name__] = slack_post
