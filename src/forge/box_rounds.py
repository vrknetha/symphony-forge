"""Compatibility path for forge.workflows.box_rounds."""
import sys

from .workflows import box_rounds

if __name__ == "__main__":
    box_rounds.main()
else:
    sys.modules[__name__] = box_rounds
