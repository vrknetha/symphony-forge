"""Compatibility path for forge.adapters.sdk_env."""
import sys

from forge.adapters import sdk_env

sys.modules[__name__] = sdk_env
