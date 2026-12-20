"""Shipped remote-approval skill owned by approval."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from forge.workflows import resources


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    return {".claude/skills/remote-approval/SKILL.md":
            resources._synced_text(".claude/skills/remote-approval/SKILL.md",
                                   "skills/remote-approval/SKILL.md")}
