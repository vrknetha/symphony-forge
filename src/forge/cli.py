"""The forge command. Each command is declared by its owning module."""
import argparse
import ast
import contextlib
import functools
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, NoReturn

from forge import __version__
from forge.git import transport as repo
from forge.state import Refused, refuse
import forge

REFUSALS = {
    "usage": ("{problem}.", "{prog} --help"),
    "not_built": ("forge {command} is not built yet.", "forge --help"),
    "failed": ("{command} failed: {problem}", "forge doctor"),
}

# Names and display order are known without reading command implementations. Arguments,
# descriptions and handlers still belong to their owners.
ROUTES = {
    "init": "init", "sync": "sync", "doctor": "doctor", "test": "fasttest",
    "upgrade": "upgrade", "next": "nextstep", "board": "board", "lanes": "machine", "stop": "machine",
    "note": "live_note", "start": "intake", "ask": "ask", "story drop": "intake", "story new": "story", "story done": "story", "read": "planrun", "assign": "task",
    "story approve": "approval", "task start": "task", "task withdraw": "withdraw", "task feature": "feature", "task feature-check": "feature_remove", "fix start": "task", "fix drop": "task", "fix allow-large": "task", "fix amend": "task",
    "work": "worker", "handback": "native", "close": "close", "merge": "merge", "land": "land", "release": "release",
    "spec save": "records", "spec confirm": "records", "spec measure": "records",
    "spec payback": "payback", "decision new": "records", "decision accept": "records",
    "decision open": "open_decisions", "decision answer": "open_decisions",
    "roadmap add": "records", "roadmap retire": "records",
    "hook context": "nextstep", "hook handoff": "nextstep", "hook approval": "approval",
    "hook deny": "deny", "hook usage": "native_usage", "hook pre-commit": "githooks", "hook pre-push": "githooks",
    "hook merge-roadmap": "sync", "hook pr-check": "prcheck",
}
GROUP_OWNERS = {"story": "story", "task": "task", "fix": "task", "spec": "records",
                "decision": "records", "roadmap": "records", "hook": "nextstep"}
EVERYDAY = ("start", "next", "board", "lanes", "ask", "work", "test", "close", "land", "merge")
INTERNAL = {"hook", "handback"}


class _Commands(argparse._SubParsersAction):
    """Argparse's normal choices and errors, with parsers built only when selected."""

    def __init__(self, *args: Any, prefix: str, load: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.prefix, self.load = prefix, load
        for words in ROUTES:
            if words.startswith(prefix):
                self._name_parser_map.setdefault(words[len(prefix):].split()[0], None)

    def _description(self, words: str) -> str:
        if words in ROUTES:
            return self._command(words)["help"]
        owner = GROUP_OWNERS.get(words)
        if not owner or words not in self.load(owner).get("GROUP_HELP", {}):
            raise ValueError(f"group help missing: {words}")
        return self.load(owner)["GROUP_HELP"][words]

    def _command(self, words: str) -> dict[str, Any]:
        return next(command for command in self.load(ROUTES[words])["COMMANDS"]
                    if command["words"] == words)

    def _get_subactions(self) -> list[Any]:
        # Only help needs the descriptions of siblings; running a command never reads them.
        return [self._ChoicesPseudoAction(name, [], self._description(self.prefix + name))
                for name in self._name_parser_map]

    def format_root_help(self, formatter: argparse.HelpFormatter) -> str:
        advanced = [name for name in self.choices if name not in INTERNAL and name not in EVERYDAY]
        for title, names in (("Everyday", EVERYDAY), ("Advanced", advanced)):
            formatter.start_section(title)
            for name in names:
                formatter.add_argument(self._ChoicesPseudoAction(name, [], self._description(name)))
            formatter.end_section()
        return formatter.format_help()

    def __call__(self, parser: Any, namespace: Any, values: Any, option_string: Any = None) -> None:
        name = values[0]
        if name in self._name_parser_map and self._name_parser_map[name] is None:
            words = self.prefix + name
            command = self._command(words) if words in ROUTES else None
            selected = _Parser(prog=f"{self._prog_prefix} {name}",
                               description=self._description(words) if command or
                               values[1:2] in (["--help"], ["-h"]) else None)
            if command:
                for names, options in command["args"]:
                    selected.add_argument(*names, **options)
                selected.set_defaults(words=words, handler=f"{ROUTES[words]}:{command['run']}",
                                      changes=command["changes_state"])
            else:
                selected.add_subparsers(action=_Commands, required=True, title="commands",
                                       prefix=words + " ", load=self.load)
            self._name_parser_map[name] = selected
        super().__call__(parser, namespace, values, option_string)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        refuse(REFUSALS["usage"], problem=f"{self.prog}: {message}", prog=self.prog)


class _RootParser(_Parser):
    commands: _Commands

    def format_help(self) -> str:
        return super().format_help() + "\n" + self.commands.format_root_help(self._get_formatter())


def declaration_path(owner: str) -> Path:
    """Resolve an owner's declaration file in workflows/, adapters/ or root without importing them."""
    root = Path(__file__).resolve().parent
    for layer in ("workflows", "adapters"):
        moved = root / layer / f"{owner}.py"
        if moved.is_file() and re.search(r"^(?:COMMANDS|GROUP_HELP)\s*=",
                                         moved.read_text(encoding="utf-8"), re.M):
            return moved
    return root / f"{owner}.py"


def load_declarations(owner: str, source: Path | None = None) -> dict[str, Any]:
    """Evaluate COMMANDS and GROUP_HELP from source without importing the owner module."""
    path = declaration_path(owner) if source is None else source
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        target.id: eval(compile(ast.Expression(node.value), str(path), "eval"))
        for node in tree.body if isinstance(node, ast.Assign) for target in node.targets
        if isinstance(target, ast.Name) and target.id in ("COMMANDS", "GROUP_HELP")}


@functools.cache
def _parser() -> _Parser:
    parser = _RootParser(prog="forge", usage="%(prog)s [-h] [--version] command ...",
                         description="Forge takes a story from approval to a merged pull request.")
    parser.add_argument("--version", action="version", version=f"forge v{__version__}")
    declarations: dict[str, dict[str, Any]] = {}

    def load(owner: str) -> dict[str, Any]:
        if owner not in declarations:
            # Evaluate only declarations, without importing the owner's runtime dependencies.
            declarations[owner] = load_declarations(owner)
        return declarations[owner]

    parser.commands = parser.add_subparsers(action=_Commands, prog=parser.prog, required=True,
                                            help=argparse.SUPPRESS, prefix="", load=load)
    return parser


def _run(argv: list[str] | None, holding: contextlib.ExitStack) -> int:
    words = sys.argv[1:] if argv is None else argv
    git_checked = os.environ.pop("FORGE_GIT_CHECKED", "") == "1"
    needs_git_check = words[:1] in (["test"], ["doctor"]) or words[:2] == ["hook", "pr-check"]
    if needs_git_check and not git_checked and not {"-h", "--help"}.intersection(words):
        version = repo.git("--version").removeprefix("git version ")
        match = re.match(r"(\d+)\.(\d+)", version)
        if match and tuple(map(int, match.groups())) < (2, 38):
            raise Refused(
                f"Found Git {version}. Forge needs Git 2.38 or newer. Install a newer Git on this runner. "
                "On Ubuntu, run sudo add-apt-repository -y ppa:git-core/ppa, "
                "then sudo apt-get update and sudo apt-get install -y git.", "")
        git_checked = True
    # A forge installed from this repo runs its old code, so run this checkout's; never another repo's.
    top = repo.run("git", "rev-parse", "--show-toplevel").stdout.strip()
    if top and Path(top, "src", "forge").is_dir():
        from importlib import metadata
        import urllib.request

        pkg_dir = str(Path(forge.__file__).resolve().parents[1])
        dists = (list(metadata.distributions(name="symphonyforge", path=[pkg_dir]))
                 or list(metadata.distributions(name="symphony-forge", path=[pkg_dir]))
                 or list(metadata.distributions(name="symphonyforge"))
                 or list(metadata.distributions(name="symphony-forge")))
        url = json.loads(next((d.read_text("direct_url.json") or "{}" for d in dists), "{}")).get("url") or ""
        made = urllib.request.url2pathname(urllib.parse.urlparse(url).path) if url.startswith("file:") else ""
        src = str(Path(top, "src"))
        forwarding = (made and os.environ.get("FORGE_FROM_CHECKOUT") != src
                      and Path(forge.__file__).resolve().parent != Path(src, "forge"))
        # Read the folders directly: a hook's GIT_DIR must not answer for both of them.
        if forwarding and repo._common_path(top) == repo._common_path(made):
            print(f"Running this checkout's code in {Path(src, 'forge')}, not the installed Forge.", file=sys.stderr)
            return subprocess.run([sys.executable, "-c", "from forge.cli import main; raise SystemExit(main())", *(argv or sys.argv[1:])],
                                  env={**os.environ, "PYTHONPATH": src, "FORGE_FROM_CHECKOUT": src,
                                       "FORGE_GIT_CHECKED": str(int(git_checked))}).returncode
    args, extra = _parser().parse_known_args(argv)
    if extra and not args.words.startswith("hook "):
        refuse(REFUSALS["usage"],
               problem=f"forge {args.words}: unrecognized arguments: {' '.join(extra)}",
               prog=f"forge {args.words}")
    args.args = extra
    waiting = args.words == "next" and args.wait and not args.watch
    if args.words == "next" and (args.move or args.before or args.after):
        if (len(args.move or []) != 1 or len(args.before or []) + len(args.after or []) != 1
                or args.wait or args.offline or args.queue or args.watch):
            refuse(REFUSALS["usage"], prog="forge next",
                   problem="Use --move ITEM with either --before OTHER or --after OTHER and no other options")
        args.queue = True
    if (top and not waiting and args.words != "note" and not args.words.startswith("hook ")
            and not getattr(args, "dry_run", False)
            and not (args.words == "next" and args.move)
            and Path(top, "forge.toml").is_file()):
        from forge.workflows import doctor

        doctor.retain_local(Path(top), share_history=args.words in ("board", "next"))
    if args.words == "next" and args.watch:
        from forge import runner_view

        return runner_view.watch(args, top)
    if args.words == "next" and args.queue and (args.wait or args.offline):
        refuse(REFUSALS["usage"], prog="forge next",
               problem="Use --queue on its own. Remove --wait or --offline")
    if args.words == "next" and args.offline:
        if args.wait:
            refuse(REFUSALS["usage"], prog="forge next",
                   problem="Use --offline or --wait. Remove one of these options")
        from forge import stops

        return stops.offline_report(repo.root())
    if args.words == "close" and args.reviewer and (args.show or args.no_review or args.resolve):
        refuse(REFUSALS["usage"], prog="forge close",
               problem="--reviewer cannot be used with --show, --no-review or --resolve")
    if args.words == "work":
        from forge.worker import stop_signals
        holding.enter_context(stop_signals(args))
    if args.words == "sync":
        # The user-scoped mod follows installed Forge; repo adapters follow its pin.
        from forge.workflows.sync import install_mod
        install_mod(repo.root())
    if args.words == "close" and getattr(args, "show", False):  # reads the saved review only, so no pin check
        from forge import review_skip
        return review_skip.show(args)
    if args.words in ("work", "land") and getattr(args, "note", None) is not None:
        from forge import round_notes

        item = args.item if args.words == "work" else (
            args.item[0] if len(args.item) == 1 and not args.all else None)
        if item is not None and round_notes.route(item, args.note, holding):
            return 0
    if args.changes and not args.words.startswith("hook ") and args.words != "release":
        from forge.repo import check_pin

        named = getattr(args, "item", None) or ""
        check_pin(item=named if isinstance(named, str) else (named[0] if named else ""),
                  words=args.words, tool=getattr(args, "tool", None))
    module, name = args.handler.split(":")
    root = Path(__file__).resolve().parent
    target = next(
        (f"forge.{layer}.{module}" for layer in ("workflows", "adapters")
         if (root / layer / f"{module}.py").is_file()),
        f"forge.{module}",
    )
    try:
        function = getattr(importlib.import_module(target), name, None)
    except ModuleNotFoundError as exc:
        if exc.name != target:
            raise
        function = None
    if function is None:
        refuse(REFUSALS["not_built"], command=args.words)
    wake_runner = not waiting and args.words not in ("test", "release", "task withdraw", "note") and (
        not args.words.startswith("hook ") or args.words in ("hook approval", "hook context"))
    runner_mod = None
    if wake_runner and args.words in ("land", "merge"):
        # Preload before merge removes the item checkout this process may be running from.
        from forge import runner as runner_mod
    try:
        with contextlib.ExitStack() as command:
            if args.words == "work" and not os.environ.get("FORGE_RUNNER"):
                from forge import stops, worker

                _, tree, _, _ = worker.prepare(args.item, args.tool)
                command.enter_context(stops.work_resumes(tree, args.item))
            result = function(args) or 0
        if result == 0 and args.words == "close" and args.resolve:
            from forge import stops

            stops.lift(Path.cwd(), args.item, keep_stop=True)
        # Give the command first use of its checkout. These commands and hooks own their cleanup.
        if (result == 0 and top and not args.words.startswith("hook ") and not getattr(args, "dry_run", False)
                and args.words not in ("doctor", "land", "next", "start", "release", "note")):
            from forge import doctor

            requested = (args.item,) if args.words in ("close", "merge") else ()
            if removed := doctor.tidy_finished(Path(top), requested=requested, all_prs=False):
                print(f"Removed {removed} finished folders.", file=sys.stderr)
        if result == 0 and not waiting and args.words in ("init", "sync", "next"):
            from forge import machine

            machine.remember(Path.cwd())
        if result == 0 and wake_runner:
            if runner_mod is None:
                from forge import runner as runner_mod
            runner_mod.wake(Path.cwd())
        return result
    except Refused as refusal:
        # A held part: start the runner, which waits for a passing full run and carries the part on.
        if args.words in ("land", "merge"):
            from forge import merge, runner, stops
            if refusal.entry is merge.REFUSALS["red_default"]:
                # An earlier notice would keep the runner off the part. Land's own lift skips the queued
                # children of land --all, so lift here for every person's merge or land.
                if not os.environ.get("FORGE_RUNNER"):
                    for item in [args.item] if args.words == "merge" else args.item:
                        stops.lift(Path.cwd(), item, keep_stop=True)
                runner.wake(Path.cwd())
        raise


def main(argv: list[str] | None = None) -> int:
    # UTF-8 whatever the console code page (Windows pipes use a legacy one), so "→" stays "→".
    # Hook input too: a plan read in the wrong code page would hash to another digest.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    try:
        with repo.command_cache(), contextlib.ExitStack() as holding:
            return _run(argv, holding)
    except (Refused, subprocess.CalledProcessError) as error:
        if isinstance(error, Refused):
            refusal = error
        else:
            # Keep the Git or GitHub diagnostic even when pin selection fails before dispatch.
            problem, step = REFUSALS["failed"]
            command = " ".join(map(str, error.cmd[:2]))
            detail = (error.stderr or error.stdout or f"exit code {error.returncode}").strip()
            refusal = Refused(problem.format(command=command, problem=detail), step)
        words = sys.argv[1:] if argv is None else argv
        if len(words) == 2 and words[0] == "land":
            from forge import land_outcome

            land_outcome.refused(words[1], refusal)
        print(refusal, file=sys.stderr)
        return refusal.code
    except KeyboardInterrupt:  # Ctrl-C: the human stopped it on purpose, so no traceback
        return 130
