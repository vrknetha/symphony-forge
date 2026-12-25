"""Advice for repos without fast_test; never edits their settings."""
from __future__ import annotations

import ast
import json
import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from forge import docskip
from forge.workflows import repo_runtime as repo

NODE_TEST = "[ ! -f package.json ] || (npm ci && npm test)"


def group_command(cfg: dict[str, Any]) -> str:
    """The PR command, or the full command that Forge's pytest picker splits."""
    command = cfg.get("fast_test") or cfg["test"]
    return cfg["test"] if re.search(r"\bforge test --pytest(?:\s|$)", command) else command


def group_warning(top: Path, cfg: dict[str, Any]) -> str:
    """Explain why CI uses one group for an unsplittable test command."""
    command = group_command(cfg)
    if (cfg.get("groups", 1) > 1 and "{group}" not in command
            and not repo.pytest_split(top, command)):
        return ("CI uses one group because the test command has no {group} placeholder. "
                "Add the runner's shard options with {group} and {groups} to use more groups.")
    return ""


NPM_VALUE_OPTIONS = ("--package", "-p", "--workspace", "-w", "--cache", "--prefix", "--registry",
                     "--userconfig", "--globalconfig")


def _npm_runner_index(words: list[str]) -> int:
    return _runner_index(words, 2, NPM_VALUE_OPTIONS)


def _runner_index(words: list[str], index: int, value_options: tuple[str, ...]) -> int:
    while index < len(words) and words[index].startswith("-"):
        if words[index] == "--":
            return index + 1
        index += 2 if words[index] in value_options else 1
    return index


def _scripts(top: Path) -> dict[str, str]:
    package = top / "package.json"
    return json.loads(package.read_text("utf-8")).get("scripts", {}) if package.is_file() else {}


def _packages(top: Path) -> dict[str, Any]:
    package_path = top / "package.json"
    if not package_path.is_file():
        return {}
    try:
        package = json.loads(package_path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(package, dict):
        return {}
    packages = {}
    for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        section_packages = package.get(section, {})
        if isinstance(section_packages, dict):
            packages.update(section_packages)
    return packages


def faster_checks(top: Path) -> None:
    """Name faster checks that fit this repo without changing its setup."""
    packages = _packages(top)
    if "@typescript/native" not in packages and isinstance(packages.get("typescript"), str):
        match = re.match(r"^[~^>=v]*(\d+(?:\.\d+){0,2})(?:\b|$)", packages["typescript"].strip())
        if match and int(match[1].split(".", 1)[0]) < 7:
            print("Faster type checks: TypeScript 7's native compiler can replace TypeScript "
                  f"{match[1]} here. Follow \"Faster checks for an existing app\" in the Forge guide, "
                  "then ask the owner.", flush=True)
    if "eslint" in packages and "oxlint" not in packages:
        print("Faster lint: Oxlint can replace ESLint here. Follow \"Faster checks for an existing app\" "
              "in the Forge guide, then ask the owner.", flush=True)
    if "oxlint" in packages and "@interfere/landmines" not in packages:
        print("Honest tests: the landmines testing rules can stop mocks, fixed sleeps and retries in tests "
              "here. Follow \"Faster checks for an existing app\" in the Forge guide, then ask the owner.",
              flush=True)


# Programs that only start another program, and the one word after Playwright or Cypress that runs tests.
LAUNCHERS = {"npx", "npm", "pnpm", "yarn", "bun", "bunx", "corepack", "exec", "dlx", "cross-env"}
BROWSER_RUNNERS = {"playwright": "test", "cypress": "run"}
SHELL_OPERATORS = re.compile(
    r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|[<>]&(?:\d+|-)|(?P<group>[()])|(?P<operator>[&;|]+)"""
)


def _operators(command: str, *, include_nested: bool = False):
    depth = 0
    for match in SHELL_OPERATORS.finditer(command):
        if match["group"] == "(":
            depth += 1
        elif match["group"] == ")":
            depth = max(0, depth - 1)
        elif match["operator"] and (include_nested or depth == 0):
            yield match


def _steps(command: str, operators: set[str]) -> list[str]:
    parts = []
    start = 0
    for match in _operators(command):
        if match["operator"] in operators:
            parts.append(command[start:match.start()])
            start = match.end()
    return [*parts, command[start:]]


def lint_steps(top: Path, cfg: dict, base: str) -> list[str]:
    """Keep standalone lint invocations and the directory changes that lead to them."""
    command = repo.grouped(top, group_command(cfg)).replace("{base}", base)
    if "\n" in command.strip() or any(match["operator"] != "&&" for match in _operators(command)):
        return []
    steps = []
    directories = []
    for part in _steps(command, {"&&"}):
        try:
            words = shlex.split(part)
        except ValueError:
            return []
        if words[:1] == ["cd"]:
            if len(words) != 2:
                return []
            directories.append(part.strip())
            top = top / words[1]
            continue
        if words[:2] == ["node", "scripts/test.mjs"] and (top / "package.json").is_file():
            package = json.loads((top / "package.json").read_text("utf-8"))
            manager = package.get("packageManager", "").partition("@")[0]
            if manager not in ("pnpm", "yarn", "npm") or not package.get("scripts", {}).get("lint"):
                continue
            part = f"corepack {manager} run lint"
            words = part.split()
        if words[:1] == ["corepack"]:
            words = words[1:]
        package_run = words[:1] in (["npm"], ["pnpm"], ["yarn"], ["bun"])
        if package_run or words[:1] in (["npx"], ["uv"], ["poetry"]):
            options = (("--directory", "-C", "--project", "--python", "-p", "--with", "--group", "--package")
                       if words[0] in ("uv", "poetry") else
                       NPM_VALUE_OPTIONS + ("--cwd", "--dir", "-C", "--filter", "-F"))
            index = _runner_index(words, 1, options)
            if index < len(words) and words[index] in ("run", "run-script", "exec"):
                index = _runner_index(words, index + 1, options)
            words = words[index:]
        if package_run and words[:1] == ["lint"]:
            scripts = _scripts(top)
            if any(re.search(r"\b(?:test|pytest|vitest|jest|playwright|cypress)\b", scripts.get(name, ""))
                   for name in ("prelint", "lint", "postlint")):
                continue
        if words and re.fullmatch(r"(?:node|python(?:3(?:\.\d+)?)?)(?:\.exe)?", Path(words[0]).name):
            words = words[2:] if words[1:2] == ["-m"] else words[1:]
        if words and (Path(words[0]).stem in {"lint", "eslint", "oxlint", "flake8", "pylint"}
                      or words[:2] == ["ruff", "check"]):
            steps.append(" && ".join([*directories, part.strip()]))
    return steps


def _browser_step(part: str, scripts: dict[str, str]) -> bool:
    """Is this step one Playwright or Cypress run, direct or as the only command of a package script?

    A step or script that chains commands (&& ; | &), or a script that has a pre or post script
    (npm runs those with it), does more than the browser run, so it is not one."""
    if next(_operators(part, include_nested=True), None):
        return False
    try:
        words = shlex.split(part)
        if words[:1] == ["corepack"]:
            words = words[1:]
        if words[:1] in (["npm"], ["pnpm"], ["yarn"], ["bun"]):
            script = words[2] if len(words) > 2 and words[1] in ("run", "run-script") else (
                words[1] if len(words) > 1 else "")
            body = scripts.get(script)
            if body is not None:
                if next(_operators(body, include_nested=True), None) or f"pre{script}" in scripts or f"post{script}" in scripts:
                    return False
                words = shlex.split(body)
    except ValueError:
        return False
    if {"vitest", "jest"}.intersection(words):
        return False
    rest = iter(enumerate(words))
    for index, word in rest:
        if word.startswith("-"):  # a launcher option; an option's value is not a program
            if word in NPM_VALUE_OPTIONS:
                next(rest, None)
            continue
        name = word.replace("\\", "/").rsplit("/", 1)[-1]
        if name in BROWSER_RUNNERS and words[index + 1:index + 2] == [BROWSER_RUNNERS[name]]:
            return True
        if name not in LAUNCHERS and "=" not in name:
            return False  # another program, such as a lint step or a script runner
    return False


def test_parts(top: Path, command: str, *, classify_browser: bool = True,
               follow_directories: bool = False) -> list[tuple[str, str, str]]:
    """Classify the same runner and setup parts for advice and Python-only execution."""
    scripts = _scripts(top)
    parts = []
    if command == NODE_TEST:
        command = command.partition("(")[2][:-1]
    # ponytail: recognize straight && pipelines and Forge's Node wrapper; adapt other shell flows in the agent.
    for part in _steps(command, {"&&"}):
        part = part.strip()
        if next(_operators(part, include_nested=True), None) or part.startswith("("):
            parts.append(("", part, ""))
            continue
        try:
            words = shlex.split(part)
        except ValueError:
            return []
        if follow_directories and words[:1] == ["cd"] and len(words) == 2:
            top = top / words[1]
            if not top.is_dir():
                return []
            scripts = _scripts(top)
        names = [word.replace("\\", "/").rsplit("/", 1)[-1] for word in words]
        runner_words = words
        passthrough = ""
        if words and words[0] in ("npm", "pnpm", "yarn", "bun"):
            script = words[2] if len(words) > 2 and words[1] in ("run", "run-script") else (
                words[1] if len(words) > 1 else "")
            if script in scripts:
                runner_words = shlex.split(scripts[script])
                passthrough = " --" if words[0] == "npm" and "--" not in words else ""
        if words[:2] == ["npm", "exec"]:
            index = _npm_runner_index(words)
            runner_words = words[index:index + 1]
        runner_names = [word.replace("\\", "/").rsplit("/", 1)[-1] for word in runner_words]
        node = bool(words and words[0] in ("npm", "pnpm", "yarn", "bun", "npx"))
        kind = next((name for name in ("vitest", "jest") if name in runner_names),
                    "node-check" if node else "")
        if "pytest" in names:
            kind = "python"
        elif words and words[0] in ("npm", "pnpm", "yarn", "bun") and len(words) > 1 and words[1] in ("ci", "install"):
            kind = "node-install"
        elif classify_browser and kind not in ("vitest", "jest") and _browser_step(part, scripts):
            kind = "browser"
        parts.append((kind, part, passthrough))
    return parts


def round_js_commands(top: Path, setup: list[str], kind: str, part: str,
                      passthrough: str, base: str) -> tuple[str, str] | None:
    """Build a list-only invocation without running the standalone setup steps."""
    cwd = top
    context = []
    for step in setup:
        words = shlex.split(step)
        if words[:1] == ["cd"]:
            if len(words) != 2 or not (cwd / words[1]).is_dir():
                return None
            cwd = (cwd / words[1]).resolve()
        if words[:1] in (["cd"], ["export"], ["set"]):
            context.append(step)
    words = shlex.split(part)
    script_index = 2 if words[1:2] in (["run"], ["run-script"]) else 1
    manager = words[0]
    scripts = _scripts(cwd)
    if (manager in {"npm", "pnpm", "yarn", "bun"} and len(words) > script_index
            and (script := words[script_index]) in scripts):
        body = scripts[script]
        if next(_operators(body, include_nested=True), None) or "pre" + script in scripts or "post" + script in scripts:
            return None
        launcher = ["npm", "exec", "--yes=false", "--"] if manager == "npm" else [manager, "exec"]
        words = launcher + shlex.split(body) + [word for word in words[script_index + 1:] if word != "--"]
    elif words[:2] == ["npm", "exec"] and "--" not in words:
        index = _npm_runner_index(words)
        words.insert(index, "--")
        quote = subprocess.list2cmdline if os.name == "nt" else shlex.join
        part = quote(words)
    runner = next((index for index, word in enumerate(words)
                   if word.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".cmd") == kind), None)
    if runner is None:
        return None
    if runner and words[0] not in LAUNCHERS:
        return None
    args = words[runner + 1:]
    if any(word.split("=", 1)[0] in {"--onlyChanged", "-o", "--lastCommit", "--findRelatedTests",
                                   "--watch", "--watchAll", "--related", "--listTests", "--json"} for word in args):
        return None
    flag = "--changed" if kind == "vitest" else "--changedSince"
    selectors = [(word.split("=", 1)[0], word.partition("=")[2] or next(iter(args[i + 1:]), ""))
                 for i, word in enumerate(args) if word.split("=", 1)[0] in {"--changed", "--changedSince"}]
    if selectors and selectors != [(flag, base)]:
        return None
    quote = subprocess.list2cmdline if os.name == "nt" else shlex.join
    changed = ([] if selectors else [flag, base]) + ([] if "--passWithNoTests" in args else ["--passWithNoTests"])
    discovery = words[:]
    if kind == "vitest":
        if discovery[runner + 1:runner + 2] == ["run"]:
            discovery.pop(runner + 1)
        discovery.insert(runner + 1, "list")
        discover_args = ["--filesOnly", "--json"]
        if "--run" not in args:
            changed.append("--run")
    else:
        discover_args = ["--listTests", "--json"]
        if "--ci" not in args:
            changed.append("--ci")
    if discovery[:1] == ["npx"] and "--no-install" not in discovery[:runner]:
        discovery.insert(1, "--no-install")
    elif discovery[:2] == ["npm", "exec"] and "--yes=false" not in discovery[:runner]:
        discovery.insert(2, "--yes=false")
    return " && ".join([*context, quote(discovery + changed + discover_args)]), (
        part + passthrough + " " + quote(changed))


def _combined_script(top: Path, command: str) -> str:
    """The first package script in the command whose body chains steps, or empty."""
    if command == NODE_TEST:  # Forge's generated wrapper: look inside it
        command = command.partition("(")[2][:-1]
    try:
        scripts = _scripts(top)
        operators = {"&&", "||", ";", "|"}
        for part in _steps(command, operators):
            words = shlex.split(part)
            if words[:1] == ["corepack"]:
                words = words[1:]
            if not words or words[0] not in ("npm", "pnpm", "yarn", "bun"):
                continue
            # `npm ci` and `npm install` are not package scripts, even when a script has that name.
            if len(words) < 2 or words[1] in ("ci", "install"):
                continue
            name = words[2] if words[1] in ("run", "run-script") and len(words) > 2 else words[1]
            # An operator inside quotes, such as a test name "a|b", is part of one step.
            if any(match["operator"] in operators for match in _operators(scripts.get(name, ""), include_nested=True)):
                return name
    except (OSError, ValueError, AttributeError):
        pass  # no readable package scripts: skip this advice instead of crashing sync or setup
    return ""


def combined_note(top: Path, cfg: dict[str, Any]) -> None:
    """One line for a combined test script with no fast_test; Forge suggests no command for it."""
    if not cfg["fast_test"] and (script := _combined_script(top, cfg["test"])):
        print(f'The test setting runs the combined script "{script}", so Forge cannot limit its tests '
              "to the change. Write a fast_test for this repo as the Forge guide says, then ask the owner.",
              flush=True)


def suggest(top: Path, cfg: dict[str, Any]) -> None:
    if cfg["fast_test"] or _combined_script(top, cfg["test"]):  # combined_note names that case
        return
    python = any((top / marker).is_file() for marker in
                 ("pyproject.toml", "pytest.ini", "setup.py", "requirements.txt"))
    parts, kinds = [], set()
    for kind, part, passthrough in test_parts(top, cfg["test"]):
        if kind == "python":
            python = True
            if "python" in kinds:
                continue
            kinds.add("python")
            part = "forge test --pytest {base}"
        else:
            if kind in ("vitest", "jest"):
                if kind in kinds:
                    continue
                kinds.add(kind)
                words = shlex.split(part)
                if words[:2] == ["npm", "exec"] and "--" not in words:
                    index = _npm_runner_index(words)
                    if index < len(words):
                        tokens = list(re.finditer(r'''(?:[^\s"']+|"[^"]*"|'[^']*')+''', part))
                        start = tokens[index].start()
                        part = part[:start] + "-- " + part[start:]
                changed = "--changed" if kind == "vitest" else "--changedSince"
                part += f"{passthrough} {changed} {{base}} --passWithNoTests"
        parts.append(part)
    if not kinds and not python:
        return
    if kinds <= {"python"}:
        command = "forge test --pytest {base}"
    else:
        if python and "python" not in kinds:
            parts.insert(0, "forge test --pytest {base}")
        command = " && ".join(parts)
        if cfg["test"] == NODE_TEST:
            command = cfg["test"].partition("(")[0] + "(" + command + ")"
    print("Suggested quick tests in forge.toml (keep the full test command for CI):", flush=True)
    print(f"fast_test = {json.dumps(command)}", flush=True)


def _module_symbol_info(source: str):
    """Extract top-level imports, symbol definitions and identifier references for helper tracking."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    lines = source.splitlines(keepends=True)
    syms: dict[str, str] = {}
    sym_refs: dict[str, set[str]] = {}
    other_segs: list[str] = []
    other_refs: set[str] = set()
    for node in tree.body:
        seg = "".join(lines[node.lineno - 1:node.end_lineno])
        used = ({n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                | {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)})
        names = (
            [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            else [t.id for t in node.targets if isinstance(t, ast.Name)] if isinstance(node, ast.Assign)
            else [node.target.id] if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
            else []
        )
        if names:
            for name in names:
                syms[name] = syms.get(name, "") + seg
                sym_refs.setdefault(name, set()).update(used)
        else:
            other_segs.append(seg)
            other_refs.update(used)
    imports = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((alias.name.rsplit(".", 1)[-1], None,
                                alias.asname or alias.name.split(".", 1)[0]))
        elif isinstance(node, ast.ImportFrom):
            stem = node.module.rsplit(".", 1)[-1] if node.module else ""
            for alias in node.names:
                if stem:
                    imports.append((stem, None if alias.name == "*" else alias.name,
                                    alias.asname or alias.name))
                else:
                    imports.append((alias.name, None, alias.asname or alias.name))
    return imports, syms, sym_refs, "".join(other_segs), other_refs


def _expand_local_symbols(seed: set[str], sym_refs: dict[str, set[str]]) -> set[str]:
    expanded = set(seed)
    while True:
        added = {name for name, used in sym_refs.items() if name not in expanded and (used & expanded)}
        if not added:
            return expanded
        expanded |= added


def guide_readers(files: list[str], tests: list[Path], changed: list[str], root=None) -> set[Path]:
    """Select tests referencing changed Forge Markdown guide templates directly or via imported helpers."""
    tokens = set()
    for name in changed:
        if not docskip.is_forge_guide_template(name):
            continue
        filename = Path(name).name
        tokens.add(filename)
        if filename == "skill.md":
            tokens.update(("SKILL.md", "client_guide", "guide_with_references"))
        elif filename.endswith("-reference.md"):
            tokens.add("guide_with_references")
    if not tokens:
        return set()
    test_dirs = {path.parent for path in tests}
    sources = list(dict.fromkeys(tests + [
        Path(name) for name in files
        if name.endswith(".py") and Path(name).is_file()
        and (Path(name).name == "conftest.py"
             or Path(name).parent in test_dirs
             or any(folder != Path(".") and Path(name).is_relative_to(folder)
                    and "fixtures" not in Path(name).parts
                    for folder in test_dirs))
    ]))
    texts = {path: path.read_text("utf-8-sig") for path in sources}
    parsed: dict[Path, Any] = {}

    def info_of(path: Path):
        if path not in parsed:
            parsed[path] = _module_symbol_info(texts[path])
        return parsed[path]

    tainted: dict[Path, set[str] | None] = {}
    for path, src in texts.items():
        if not any(token in src for token in tokens):
            continue
        info = info_of(path)
        if info is None:
            tainted[path] = None
        else:
            _, syms, sym_refs, other, _ = info
            if any(token in other for token in tokens):
                tainted[path] = None
            else:
                direct = {name for name, seg in syms.items() if any(token in seg for token in tokens)}
                tainted[path] = _expand_local_symbols(direct, sym_refs)

    while True:
        changed_any = False
        by_stem: dict[str, list[tuple[Path, set[str] | None]]] = {}
        for path, syms in tainted.items():
            by_stem.setdefault(path.stem, []).append((path, syms))
        fixtures = [path.parent for path in tainted if path.name == "conftest.py"]
        stems = tuple(by_stem)
        for path in sources:
            if any(path.is_relative_to(folder) for folder in fixtures):
                if path not in tainted:
                    tainted[path] = None
                    changed_any = True
                continue
            if not any(stem in texts[path] for stem in stems):
                continue
            info = info_of(path)
            if info is None:
                if path not in tainted:
                    tainted[path] = None
                    changed_any = True
                continue
            imports, _, sym_refs, _, other_refs = info
            imported_tainted = set()
            whole = False
            for stem, name, local in imports:
                for src_path, src_syms in by_stem.get(stem, ()):
                    folder = root(src_path) if root else None
                    if folder is not None and not path.is_relative_to(folder):
                        continue
                    if src_syms is None or name is None or name in src_syms:
                        if name is None and local == "*":
                            whole = True
                        else:
                            imported_tainted.add(local)
            if not whole and not imported_tainted:
                continue
            if whole or (other_refs & imported_tainted):
                if path not in tainted or tainted[path] is not None:
                    tainted[path] = None
                    changed_any = True
            else:
                new_syms = _expand_local_symbols(imported_tainted, sym_refs)
                prev = tainted.get(path)
                if path not in tainted:
                    tainted[path] = new_syms
                    changed_any = True
                elif prev is not None and not new_syms.issubset(prev):
                    prev.update(new_syms)
                    changed_any = True
        if not changed_any:
            break
    return set(tainted)
