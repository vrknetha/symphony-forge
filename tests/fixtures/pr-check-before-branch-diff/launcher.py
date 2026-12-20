"""The forge command. Each command is declared by its owning module."""
import argparse
import ast
import importlib.metadata
import json
import os
import pkgutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, NoReturn

from forge import __version__, machine, repo
import forge

REFUSALS = {
    "usage": ("{problem}.", "{prog} --help"),
    "not_built": ("forge {command} is not built yet.", "forge --help"),
    "failed": ("{command} failed: {problem}", "forge doctor"),
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        repo.refuse(REFUSALS["usage"], problem=f"{self.prog}: {message}", prog=self.prog)


def _parser() -> _Parser:
    parser = _Parser(prog="forge",
                     description="Forge takes a story from approval to a merged pull request.")
    parser.add_argument("--version", action="version", version=f"forge v{__version__}")
    commands = parser.add_subparsers(required=True, title="commands")
    groups: dict[str, Any] = {}
    declarations = []
    group_help = {}
    seen_owners: set[str] = set()
    for pkg_name, pkg_path in (("forge", forge.__path__),
                               ("forge.workflows", [str(Path(forge.__file__).resolve().parent / "workflows")])):
        for info in pkgutil.iter_modules(pkg_path):
            if info.ispkg or info.name in seen_owners:
                continue
            source = Path(info.module_finder.path) / f"{info.name}.py"
            names = {target.id for node in ast.parse(source.read_text(encoding="utf-8")).body
                     if isinstance(node, ast.Assign) for target in node.targets
                     if isinstance(target, ast.Name)}
            if not names.intersection({"COMMANDS", "GROUP_HELP"}):
                continue
            seen_owners.add(info.name)
            module = importlib.import_module(f"{pkg_name}.{info.name}")
            for group, help_text in getattr(module, "GROUP_HELP", {}).items():
                if group in group_help:
                    raise ValueError(f"group help declared twice: {group}")
                group_help[group] = help_text
            for command in getattr(module, "COMMANDS", []):
                declarations.append((command["position"], command["words"],
                                     f"{info.name}:{command['run']}", command["changes_state"],
                                     command["help"], command["args"]))
    for _, words, target, changes, text, arguments in sorted(declarations):
        name, _, sub = words.partition(" ")
        if sub and name not in groups:
            if name not in group_help:
                raise ValueError(f"group help missing: {name}")
            group = commands.add_parser(name, help=group_help[name], description=group_help[name])
            groups[name] = group.add_subparsers(required=True, title="commands")
        command = (groups[name] if sub else commands).add_parser(sub or name, help=text,
                                                                 description=text)
        for names, options in arguments:
            command.add_argument(*names, **options)
        # "handler", not "target": `forge read` has a positional argument named target.
        command.set_defaults(words=words, handler=target, changes=changes)
    return parser


def _run(argv: list[str] | None) -> int:
    # A forge installed from this repo runs its old code, so run this checkout's; never another repo's.
    top = repo.run("git", "rev-parse", "--show-toplevel").stdout.strip()
    url = json.loads(next((d.read_text("direct_url.json") or "{}" for d in importlib.metadata.distributions(name="symphony-forge")), "{}")).get("url") or ""
    made = urllib.request.url2pathname(urllib.parse.urlparse(url).path) if url.startswith("file:") else ""
    # Without git's variables: inside a hook GIT_DIR would answer for every folder.
    common = [Path(subprocess.run(["git", "-C", path or os.devnull, "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True,
                                  env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")}).stdout.strip() or os.devnull).resolve() for path in (top, made)]
    src = str(Path(top, "src"))
    if (top and common[0] == common[1] and os.environ.get("FORGE_FROM_CHECKOUT") != src
            and Path(forge.__file__).resolve().parent != Path(src, "forge")):
        print(f"Running this checkout's code in {Path(src, 'forge')}, not the installed Forge.", file=sys.stderr)
        return subprocess.run([sys.executable, "-c", "from forge.cli import main; raise SystemExit(main())", *(argv or sys.argv[1:])],
                              env={**os.environ, "PYTHONPATH": src, "FORGE_FROM_CHECKOUT": src}).returncode
    args, extra = _parser().parse_known_args(argv)
    if extra and not args.words.startswith("hook "):
        repo.refuse(REFUSALS["usage"],
                    problem=f"forge {args.words}: unrecognized arguments: {' '.join(extra)}",
                    prog=f"forge {args.words}")
    args.args = extra
    if args.changes and not args.words.startswith("hook "):
        repo.check_pin(item=getattr(args, "item", None) or "", words=args.words)
    module, name = args.handler.split(":")
    try:
        function = getattr(importlib.import_module(f"forge.{module}"), name, None)
    except ModuleNotFoundError as exc:
        if exc.name != f"forge.{module}":
            raise
        function = None
    if function is None:
        repo.refuse(REFUSALS["not_built"], command=args.words)
    try:
        result = function(args) or 0
        if result == 0 and args.words in ("init", "migrate", "sync", "next") and not getattr(args, "dry_run", False):
            machine.remember(Path.cwd())
        return result
    except subprocess.CalledProcessError as exc:
        # A git (or gh) failure the command didn't expect: show what the tool said.
        repo.refuse(REFUSALS["failed"], command=" ".join(map(str, exc.cmd[:2])),
                    problem=(exc.stderr or exc.stdout or f"exit code {exc.returncode}").strip())


def main(argv: list[str] | None = None) -> int:
    # UTF-8 whatever the console code page (Windows pipes use a legacy one), so "→" stays "→".
    # Hook input too: a plan read in the wrong code page would hash to another digest.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    try:
        return _run(argv)
    except repo.Refused as refusal:
        print(refusal, file=sys.stderr)
        return refusal.code
    except KeyboardInterrupt:  # Ctrl-C: the human stopped it on purpose, so no traceback
        return 130
