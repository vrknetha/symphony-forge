"""Compatibility path for the Windows desktop notice adapter."""
import sys

if __name__ == "__main__":
    import runpy
    from pathlib import Path

    runpy.run_path(str(Path(__file__).with_name("adapters") / "windows_notice.py"), run_name="__main__")
else:
    from forge.adapters import windows_notice

    sys.modules[__name__] = windows_notice
