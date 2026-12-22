"""Lazy discovery of command declarations and shipped-file owners across package layers."""
from __future__ import annotations

import argparse
import ast
import functools
import pkgutil
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NoReturn

from forge import __version__
from forge.state import refuse
from forge.workflows import refusals

PACKAGE = Path(__file__).resolve().parents[1]
WORKFLOWS = Path(__file__).resolve().parent
CLI_FILE = PACKAGE / "cli.py"


@functools.cache
def _cli_tables() -> tuple[dict[str, str], dict[str, str]]:
    """Read ROUTES and GROUP_OWNERS from cli.py without importing forge.cli."""
    tree = ast.parse(CLI_FILE.read_text(encoding="utf-8"), filename=str(CLI_FILE))
    values: dict[str, dict[str, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in ("ROUTES", "GROUP_OWNERS"):
                    values[target.id] = ast.literal_eval(node.value)
                elif (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                      and target.value.id in values):
                    values[target.value.id][ast.literal_eval(target.slice)] = ast.literal_eval(node.value)
    return values["ROUTES"], values["GROUP_OWNERS"]


def routes() -> dict[str, str]:
    """Command names and their owning module short names from cli.py."""
    return _cli_tables()[0]


def group_owners() -> dict[str, str]:
    """Group command names and their owning module short names from cli.py."""
    return _cli_tables()[1]


def declaration_path(owner: str) -> Path:
    """Resolve an owner's declaration file in workflows/, adapters/ or root without importing them."""
    for layer in ("workflows", "adapters"):
        moved = PACKAGE / layer / f"{owner}.py"
        if moved.is_file() and re.search(r"^(?:COMMANDS|GROUP_HELP)\s*=",
                                         moved.read_text(encoding="utf-8"), re.M):
            return moved
    return PACKAGE / f"{owner}.py"


def load_declarations(owner: str, source: Path | None = None) -> dict[str, Any]:
    """Evaluate COMMANDS and GROUP_HELP from source without importing the owner module."""
    path = declaration_path(owner) if source is None else source
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        target.id: eval(compile(ast.Expression(node.value), str(path), "eval"))
        for node in tree.body if isinstance(node, ast.Assign) for target in node.targets
        if isinstance(target, ast.Name) and target.id in ("COMMANDS", "GROUP_HELP")}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        refuse(refusals.CLI["usage"], problem=f"{self.prog}: {message}", prog=self.prog)


class _Commands(argparse._SubParsersAction):
    """Argparse's normal choices and errors, with parsers built only when selected."""

    def __init__(self, *args: Any, prefix: str, load: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.prefix, self.load = prefix, load
        for words in routes():
            if words.startswith(prefix):
                self._name_parser_map.setdefault(words[len(prefix):].split()[0], None)

    def _description(self, words: str) -> str:
        route_map, group_map = _cli_tables()
        if words in route_map:
            return self._command(words)["help"]
        owner = group_map.get(words)
        if not owner or words not in self.load(owner).get("GROUP_HELP", {}):
            raise ValueError(f"group help missing: {words}")
        return self.load(owner)["GROUP_HELP"][words]

    def _command(self, words: str) -> dict[str, Any]:
        return next(command for command in self.load(routes()[words])["COMMANDS"]
                    if command["words"] == words)

    def _get_subactions(self) -> list[Any]:
        return [self._ChoicesPseudoAction(name, [], self._description(self.prefix + name))
                for name in self._name_parser_map]

    def __call__(self, parser: Any, namespace: Any, values: Any, option_string: Any = None) -> None:
        name = values[0]
        route_map = routes()
        if name in self._name_parser_map and self._name_parser_map[name] is None:
            words = self.prefix + name
            command = self._command(words) if words in route_map else None
            selected = _Parser(prog=f"{self._prog_prefix} {name}",
                               description=self._description(words) if command or
                               values[1:2] in (["--help"], ["-h"]) else None)
            if command:
                for names, options in command["args"]:
                    selected.add_argument(*names, **options)
                selected.set_defaults(words=words, handler=f"{route_map[words]}:{command['run']}",
                                      changes=command["changes_state"])
            else:
                selected.add_subparsers(action=_Commands, required=True, title="commands",
                                       prefix=words + " ", load=self.load)
            self._name_parser_map[name] = selected
        super().__call__(parser, namespace, values, option_string)


@functools.cache
def parser() -> _Parser:
    """Lazy command parser matching cli._parser() without importing forge.cli."""
    root = _Parser(prog="forge", usage="%(prog)s [-h] [--version] command ...",
                   description="Forge takes a story from approval to a merged pull request.")
    root.add_argument("--version", action="version", version=f"forge v{__version__}")
    declarations: dict[str, dict[str, Any]] = {}

    def load(owner: str) -> dict[str, Any]:
        if owner not in declarations:
            declarations[owner] = load_declarations(owner)
        return declarations[owner]

    root.add_subparsers(action=_Commands, prog=root.prog, required=True,
                        help=argparse.SUPPRESS, prefix="", load=load)
    return root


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
    route_map, group_map = _cli_tables()
    owners = dict.fromkeys((*route_map.values(), *group_map.values()))
    return {owner: declaration_path(owner) for owner in owners}


def commands() -> list[dict[str, Any]]:
    """All declared commands from the same lazy source used by CLI help and execution."""
    found: list[dict[str, Any]] = []
    seen_owners: set[str] = set()
    for owner in routes().values():
        if owner in seen_owners:
            continue
        seen_owners.add(owner)
        found.extend(load_declarations(owner).get("COMMANDS", ()))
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
