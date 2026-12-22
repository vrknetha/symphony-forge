"""Ship bundled security audit skill to both agent hosts and retire the plain English skill."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Any

RETIRED_SKILL = "skills/simplified-technical-english"
# Exact SHA-256 digests (CRLF normalized to LF) of the 7 former bundled files.
RETIRED_FILES = {
    "LICENSE": "46cd8b8b6a54de3476fcd19e1274669a6c6e006e9877435fc9cb4aeb168b89c2",
    "NOTICE.md": "d1c78c8a1b8125eb3c6e7b43d85e0b18ede625c8c34ea95e3760eb75b251a9da",
    "SKILL.md": "4ee03513471591a65a44ea8e38e48b42490a185fabbddf83cf5ecc632661e0df",
    "examples/before-after.md": "b8ad7ffc15228e8e3dd9a8f17f21309caddff19628be13a03cf77319eafeeafd",
    "references/substitutions.md": "0c5a1d0a92466422adf0731805f4731eccc96c75ff6d029287bf679cebb274d1",
    "references/writing-rules.md": "3e42a14e35abdea6959cdfcf390e05bb1dcae1dc7120c02c3a588ae924455ab5",
    "scripts/ste_check.py": "71850aa6f0aebaf980b176c59a18d13c713640ecd30d773e2fd04cf09a2244a2",
}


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


def _is_bundled_file(top: Path, path: Path, digest: str) -> bool:
    if has_symlink_ancestor(top, path) or path.is_symlink() or _is_junction(path) or not path.is_file():
        return False
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() == digest


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    from forge.workflows import resources

    paths = sorted((resources.TEMPLATES / "skills/security-audit").rglob("*"))
    shipped = {f"{host}/{path.relative_to(resources.TEMPLATES).as_posix()}":
               path.read_bytes().decode("utf-8")
               for host in (".claude", ".codex") for path in paths if path.is_file()}
    for host in (".claude", ".codex"):
        for name, digest in RETIRED_FILES.items():
            rel = f"{host}/{RETIRED_SKILL}/{name}"
            if _is_bundled_file(top, top / rel, digest):
                shipped[rel] = ""
    return shipped
