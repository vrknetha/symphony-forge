"""Ship the pinned, licensed design skills to both client agent hosts."""
import json
import os
import subprocess
from collections.abc import Collection
from pathlib import Path, PurePosixPath

from forge.workflows import companion

WEB_FOLDERS = {"frontend/package.json", "web/package.json", "apps/web/package.json"}
WEB_DEPS = {"react", "react-dom", "vue", "svelte", "@angular/core", "next", "vite"}
WEB_SKILLS = (
    "animate", "choreograph", "gestures", "remove-animations", "animation-performance",
    "fix-layout-shift", "mobile-native", "break-ui", "review-animations", "improve-animations",
    "find-animation-opportunities", "pick-ui-library",
)
SKIP_DIRS = {
    "node_modules", "vendor", "Pods", "Carthage", ".venv", ".git",
    ".build", "build", "dist", ".next", ".expo", "DerivedData",
}
SKILLS = frozenset(("impeccable", "emil-design-eng", *WEB_SKILLS, "animate-expo", "write-swift"))


def stack_input(name: str) -> bool:
    path = PurePosixPath(name)
    return not SKIP_DIRS.intersection(path.parts[:-1]) and (
        path.name == "package.json" or path.suffix == ".swift")


def required(top: Path) -> tuple[str, ...]:
    if (top / ".git").exists():
        paths = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
             "--", ":(glob)**/package.json", ":(glob)**/*.swift"],
            cwd=top, capture_output=True, check=True,
        ).stdout.decode("utf-8", errors="surrogateescape").split("\0")
    else:
        # The sync snapshot is plain files, with no index or ignore rules.
        paths = []
        for folder, dirs, files in os.walk(top):
            dirs[:] = [name for name in dirs if name not in SKIP_DIRS]
            paths.extend((Path(folder) / name).relative_to(top).as_posix() for name in files)

    frontend = swift = False
    dependencies: set[str] = set()
    for name in set(paths):
        if not stack_input(name) or not (top / name).is_file():
            continue
        if name.endswith(".swift"):
            swift = True
            continue
        try:
            package = json.loads((top / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(package, dict):
            continue
        frontend |= name in WEB_FOLDERS
        for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
            if isinstance(declared := package.get(section), dict):
                dependencies.update(declared)
    expo = "expo" in dependencies
    return ("impeccable", "emil-design-eng",
            *(WEB_SKILLS if frontend or expo or WEB_DEPS & dependencies else ()),
            *(("animate-expo",) if expo else ()), *(("write-swift",) if swift else ()))


def managed_path(path: str) -> bool:
    parts = path.split("/")
    return (len(parts) >= 4 and parts[0] in (".claude", ".codex")
            and parts[1] == "skills" and parts[2] in SKILLS)


def files(top: Path, paths: Collection[str] | None, *, install: bool) -> dict[str, str]:
    selected = required(top)
    if paths is not None:
        paths = {path for path in paths if managed_path(path) and path.split("/")[2] in selected}
        if not paths:
            return {}
    payload = companion.load("ui", install=install)
    if payload is None:
        return {}
    source = payload.TEMPLATES / "skills"
    if paths is not None:
        return {rel: path.read_bytes().decode("utf-8") for rel in paths
                if (path := source / rel.split("/", 2)[2]).is_file()}
    return {f"{host}/skills/{path.relative_to(source).as_posix()}":
            path.read_bytes().decode("utf-8")
            for name in selected
            for path in sorted((source / name).rglob("*")) if path.is_file()
            for host in (".claude", ".codex")}
