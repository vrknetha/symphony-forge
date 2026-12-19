"""Location of the packaged UI skills."""
from pathlib import Path

TEMPLATES = (Path(__file__).parent.parent if __package__ == "forge.state" else Path(__file__).parent) / "templates"
