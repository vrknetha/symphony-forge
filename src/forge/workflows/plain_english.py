"""Ship bundled security audit skill to both agent hosts and retire the plain English skill."""
from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

RETIRED_SKILL = "skills/simplified-technical-english"
# Retired MIT parts of the previously bundled skill; removed on sync and upgrade.
RETIRED_FILES = ("SKILL.md", "LICENSE", "NOTICE.md", "references/writing-rules.md",
                 "references/substitutions.md", "examples/before-after.md", "scripts/ste_check.py")
_SKILL_MARKER = "Forge bundles this skill from github.com/0xpili/simplified-technical-english"
_NOTICE_MARKER = (
    "Forge note: Forge ships this skill without references/word-list.md, the words from the\n"
    "ASD-STE100 dictionary. Get the official dictionary free of charge from https://www.asd-ste100.org."
)


def _is_junction(path: Path) -> bool:
    """Return True for a Windows directory junction (reparse mount point), False on POSIX."""
    if os.name != "nt":
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if not (getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)):
        return False
    tag = getattr(st, "st_reparse_tag", 0)
    if tag:
        return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return not path.is_symlink() and stat.S_ISDIR(st.st_mode)


def has_symlink_ancestor(top: Path, target: Path) -> bool:
    """Return True when target's parent escapes top or passes through a symlinked or junctioned directory."""
    return not target.parent.is_relative_to(top) or any(
        parent.is_symlink() or _is_junction(parent)
        for parent in target.parents
        if parent != top and parent.is_relative_to(top)
    )


def _has_marker(top: Path, path: Path, marker: str) -> bool:
    if has_symlink_ancestor(top, path) or not path.is_file() or path.is_symlink():
        return False
    try:
        return marker in path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False


def _is_forge_bundled(top: Path, host: str) -> bool:
    base = top / host / RETIRED_SKILL
    if not base.exists() or has_symlink_ancestor(top, base / "SKILL.md"):
        return False
    skill = base / "SKILL.md"
    if skill.exists() or skill.is_symlink():
        return _has_marker(top, skill, _SKILL_MARKER)
    return any(_has_marker(top, base / name, _NOTICE_MARKER) for name in ("LICENSE", "NOTICE.md"))


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    from forge.workflows import resources

    paths = sorted((resources.TEMPLATES / "skills/security-audit").rglob("*"))
    shipped = {f"{host}/{path.relative_to(resources.TEMPLATES).as_posix()}":
               path.read_bytes().decode("utf-8")
               for host in (".claude", ".codex") for path in paths if path.is_file()}
    for host in (".claude", ".codex"):
        if not _is_forge_bundled(top, host):
            continue
        for name in RETIRED_FILES:
            rel = f"{host}/{RETIRED_SKILL}/{name}"
            path = top / rel
            if not has_symlink_ancestor(top, path) and (path.is_file() or path.is_symlink()):
                shipped[rel] = ""
    return shipped
