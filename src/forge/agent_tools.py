"""Compatibility path for forge.workflows.agent_tools."""
import sys

from .workflows import agent_tools

sys.modules[__name__] = agent_tools
