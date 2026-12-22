"""Shipped test-audit skill files owned by review."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from forge.workflows import resources


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    return {f"{host}/skills/test-audit/{name}":
            resources._synced_text(f".codex/skills/test-audit/{name}",
                                   f"skills/test-audit/{name}")
            for host in (".claude", ".codex")
            for name in ("NOTICE.md", "SKILL.md")}
