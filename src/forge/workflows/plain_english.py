"""Ship bundled security audit skill to both agent hosts and retire the plain English skill."""
from __future__ import annotations

from pathlib import Path
from typing import Any

RETIRED_SKILL = "skills/simplified-technical-english"
# Retired MIT parts of the previously bundled skill; removed on sync and upgrade.
RETIRED_FILES = ("SKILL.md", "LICENSE", "NOTICE.md", "references/writing-rules.md",
                 "references/substitutions.md", "examples/before-after.md", "scripts/ste_check.py")


def has_symlink_ancestor(top: Path, target: Path) -> bool:
    """Return True when target's parent escapes top or passes through a symlinked directory."""
    return not target.parent.is_relative_to(top) or any(
        parent.is_symlink() for parent in target.parents if parent != top and parent.is_relative_to(top)
    )


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    from forge.workflows import resources

    paths = sorted((resources.TEMPLATES / "skills/security-audit").rglob("*"))
    shipped = {f"{host}/{path.relative_to(resources.TEMPLATES).as_posix()}":
               path.read_bytes().decode("utf-8")
               for host in (".claude", ".codex") for path in paths if path.is_file()}
    for host in (".claude", ".codex"):
        if not (top / host / RETIRED_SKILL).exists():
            continue
        for name in RETIRED_FILES:
            rel = f"{host}/{RETIRED_SKILL}/{name}"
            path = top / rel
            if not has_symlink_ancestor(top, path) and (path.is_file() or path.is_symlink()):
                shipped[rel] = ""
    return shipped
