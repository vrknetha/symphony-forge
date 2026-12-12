"""Compatibility path for forge.adapters.claude_turn."""
import sys

if __name__ == "__main__":
    import runpy
    from pathlib import Path

    runpy.run_path(str(Path(__file__).with_name("adapters") / "claude_turn.py"), run_name="__main__")
else:
    from forge.adapters import claude_turn

    sys.modules[__name__] = claude_turn
