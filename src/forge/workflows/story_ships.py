"""Shipped design support and reference docs owned by story."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from forge.workflows import resources


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    templates = resources.TEMPLATES
    return {
        ".forge/design/support.js": (templates / "design/support.js").read_text(encoding="utf-8"),
        **{f"{host}/skills/forge/standards.md":
           (templates.parent / "standards.md").read_text(encoding="utf-8")
           for host in (".claude", ".codex")},
        **{rel: "" for host in (".claude", ".codex")
           if (path := top / (rel := f"{host}/skills/forge/migrate-skill.md")).is_file() or path.is_symlink()},
        **{f"{host}/skills/forge/{name}-reference.md":
           (templates / f"{name}-reference.md").read_text(encoding="utf-8")
           for host in (".claude", ".codex")
           for name in ("run", "slow-ci", "prototype", "adopt", "settings", "close", "plan")},
        **{f"{host}/skills/forge/fde.md":
           resources._synced_text(".codex/skills/forge/fde.md", "fde.md")
           for host in (".claude", ".codex")},
    }
