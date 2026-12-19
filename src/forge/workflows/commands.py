"""Lazy discovery of command declarations and shipped-file owners across package layers."""
from __future__ import annotations

import ast
import pkgutil
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from forge import cli

PACKAGE = Path(__file__).resolve().parents[1]
WORKFLOWS = Path(__file__).resolve().parent


def _iter_modules() -> Iterator[tuple[str, str, Path]]:
    """Yield (import_name, short_name, path), preferring workflows/ over root shims."""
    seen: set[str] = set()
    for folder, prefix in ((WORKFLOWS, "forge.workflows"), (PACKAGE, "forge")):
        if not folder.is_dir():
            continue
        for info in pkgutil.iter_modules([str(folder)]):
            if info.ispkg or info.name in seen:
                continue
            seen.add(info.name)
            yield f"{prefix}.{info.name}", info.name, Path(info.module_finder.path) / f"{info.name}.py"


def command_owners() -> dict[str, Path]:
    """Each command owner module and the file declaring its COMMANDS or GROUP_HELP."""
    owners = dict.fromkeys((*cli.ROUTES.values(), *cli.GROUP_OWNERS.values()))
    return {owner: cli.declaration_path(owner) for owner in owners}


def commands() -> list[dict[str, Any]]:
    """All declared commands from the same lazy source used by CLI help and execution."""
    found: list[dict[str, Any]] = []
    seen_owners: set[str] = set()
    for owner in cli.ROUTES.values():
        if owner in seen_owners:
            continue
        seen_owners.add(owner)
        found.extend(cli.load_declarations(owner).get("COMMANDS", ()))
    return found


def ship_owners(*, check_syntax: bool = True) -> list[tuple[str, str]]:
    """(short_name, import_name) for each module declaring top-level ships() without importing others."""
    found: list[tuple[str, str]] = []
    seen_short: set[str] = set()
    for import_name, short_name, path in _iter_modules():
        if short_name in seen_short:
            continue
        source = path.read_text(encoding="utf-8")
        owns_files = (any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                          and node.name == "ships" for node in ast.parse(source).body)
                      if check_syntax else bool(re.search(r"^(?:async\s+)?def ships\s*\(", source, re.M)))
        if owns_files:
            seen_short.add(short_name)
            found.append((short_name, import_name))
    return found
