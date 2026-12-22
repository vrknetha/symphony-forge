"""Compatibility path for forge.workflows.slack."""
import sys

from .workflows import slack

if __name__ == "__main__":
    raise SystemExit(slack.main())
else:
    sys.modules[__name__] = slack
