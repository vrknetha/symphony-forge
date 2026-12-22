"""Compatibility path for forge.workflows.deny."""
import sys

from .workflows import deny

if __name__ == "__main__":
    deny.hook(None, antigravity=True)
else:
    sys.modules[__name__] = deny
