"""Compatibility path for forge.workflows.ask_tool."""
import sys

from .workflows import ask_tool

sys.modules[__name__] = ask_tool
