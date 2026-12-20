"""Check Forge runtime imports for layer order, cycles, and unexpected root files."""

import argparse
import ast
import io
import subprocess
import tarfile
from collections import defaultdict, deque
from pathlib import Path, PurePosixPath


PACKAGE = PurePosixPath("src/forge")
LAYERS = {"state": 0, "git": 1, "adapters": 2, "workflows": 3}
ALLOWED_ROOT_FILES = frozenset({
    "__init__.py",
    "cli.py",
    "box.py",
    "github.py",
    "repo.py",
    "review_process.py",
    "runner_claim.py",
    "runner_events.py",
    "slack_platform.py",
    "work_queue.py",
})


def import_statements(node, in_function=False):
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        yield node, in_function
    in_function = in_function or isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    for child in ast.iter_child_nodes(node):
        yield from import_statements(child, in_function)


def targets(statement, modules):
    if isinstance(statement, ast.Import):
        return {alias.name for alias in statement.names} & modules
    if statement.level > 1:
        return set()
    name = statement.module or ""
    if statement.level == 1:
        name = f"forge.{name}" if name else "forge"
    if name == "forge":
        submodules = {f"forge.{alias.name}" for alias in statement.names} & modules
        if any(f"forge.{alias.name}" not in submodules for alias in statement.names):
            submodules.add("forge")
        return submodules
    return {name} & modules


def reachable(start, edges):
    seen = {start}
    pending = [start]
    while pending:
        neighbors = edges[pending.pop()] - seen
        seen.update(neighbors)
        pending.extend(neighbors)
    return seen


def cycle_groups(edges):
    remaining = set(edges)
    while remaining:
        start = min(remaining)
        group = {name for name in reachable(start, edges) if start in reachable(name, edges)}
        remaining.difference_update(group)
        if len(group) > 1:
            yield sorted(group)


def report(revision):
    archive = subprocess.check_output(["git", "archive", revision, f":(glob){PACKAGE}/*.py"])
    trees = {}
    with tarfile.open(fileobj=io.BytesIO(archive)) as snapshot:
        for member in snapshot:
            path = PurePosixPath(member.name)
            if member.isfile() and path.parent == PACKAGE and path.suffix == ".py":
                name = "forge" if path.stem == "__init__" else f"forge.{path.stem}"
                with snapshot.extractfile(member) as source:
                    trees[name] = ast.parse(source.read(), filename=str(path))

    edges = {name: set() for name in trees}
    local_count = 0
    for name, tree in trees.items():
        for statement, in_function in import_statements(tree):
            local_count += in_function
            edges[name].update(targets(statement, edges.keys()) - {name})

    pair_count = sum(
        source < target and source in edges[target]
        for source, imports in edges.items()
        for target in imports
    )
    print(f"Revision: {revision}")
    print(f"Top-level Python files: {len(trees)}")
    print(f"Mutual import pairs: {pair_count}")
    print(f"Function-local import statements: {local_count}")
    print("Cycle groups:")
    groups = list(cycle_groups(edges))
    for group in groups:
        print(f"- ({len(group)}) {', '.join(group)}")
    print("Cycle edges:")
    for group in groups:
        members = set(group)
        for source in group:
            for target in sorted(edges[source] & members):
                print(f"- {source} -> {target}")


def _module_name(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    if parts == ["__init__"]:
        return "forge"
    if parts[-1] == "__init__":
        parts.pop()
    return "forge." + ".".join(parts)


def _layer_of(module: str) -> int | None:
    parts = module.split(".")
    if len(parts) >= 2 and parts[1] in LAYERS:
        return LAYERS[parts[1]]
    return None


def _resolve_import_from(source: str, path: Path, node: ast.ImportFrom) -> str:
    module = node.module or ""
    if node.level >= 1:
        base_parts = source.split(".") if path.name == "__init__.py" else source.split(".")[:-1]
        if node.level > 1:
            drop = node.level - 1
            base_parts = base_parts[:-drop] if drop <= len(base_parts) else []
        module = ".".join(base_parts + ([module] if module else []))
    return module


def _literal_dict_assign(tree: ast.AST, name: str):
    for node in tree.body if isinstance(tree, ast.Module) else ():
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == name:
                    try:
                        return ast.literal_eval(node.value)
                    except (ValueError, TypeError):
                        return None
    return None


def _resolve_short_owner(short: str, modules: set[str]) -> str | None:
    for prefix in ("forge.workflows", "forge.adapters", "forge.git", "forge.state", "forge"):
        candidate = f"{prefix}.{short}"
        if candidate in modules:
            return candidate
    return None


def _collect_forwards(files: dict[str, Path], trees: dict[str, ast.AST]):
    """Collect module forwards (sys.modules[__name__] = target) and name re-exports."""
    module_forwards: dict[str, str] = {}
    name_owners: dict[str, dict[str, str]] = defaultdict(dict)
    for name, tree in trees.items():
        if _layer_of(name) is not None or name == "forge":
            continue
        path = files[name]
        imported_vars: dict[str, tuple[str, str | None]] = {}
        for stmt, _ in import_statements(tree):
            if isinstance(stmt, ast.ImportFrom):
                base = _resolve_import_from(name, path, stmt)
                for alias in stmt.names:
                    bound = alias.asname or alias.name
                    if alias.name == "*":
                        continue
                    candidate = f"{base}.{alias.name}" if base else alias.name
                    if candidate in files:
                        imported_vars[bound] = (candidate, None)
                        name_owners[name][bound] = candidate
                    elif base in files:
                        imported_vars[bound] = (base, alias.name)
                        name_owners[name][bound] = base
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    if alias.name in files:
                        imported_vars[bound] = (alias.name, None)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                is_sys_modules_self = (
                    isinstance(target, ast.Subscript)
                    and isinstance(target.value, ast.Attribute)
                    and isinstance(target.value.value, ast.Name)
                    and target.value.value.id == "sys"
                    and target.value.attr == "modules"
                    and isinstance(target.slice, ast.Name)
                    and target.slice.id == "__name__"
                )
                if is_sys_modules_self and isinstance(node.value, ast.Name):
                    resolved = imported_vars.get(node.value.id)
                    if resolved and resolved[0] in files:
                        module_forwards[name] = resolved[0]
    return module_forwards, name_owners


def _canonical(module: str, module_forwards: dict[str, str]) -> str:
    seen = set()
    current = module
    while current in module_forwards and current not in seen:
        seen.add(current)
        current = module_forwards[current]
    return current


def _dotted_name(node: ast.AST) -> str | None:
    parts: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    parts.append(current.id)
    return ".".join(reversed(parts))


def _call_arg(call: ast.Call, pos: int, kw: str) -> ast.AST | None:
    if len(call.args) > pos:
        return call.args[pos]
    for keyword in call.keywords:
        if keyword.arg == kw:
            return keyword.value
    return None


def _resolve_relative_module(name: str, package: str) -> str:
    if not name.startswith("."):
        return name
    if not package:
        return ""
    level = len(name) - len(name.lstrip("."))
    suffix = name[level:]
    base_parts = package.split(".")
    drop = level - 1
    if drop > len(base_parts):
        return ""
    if drop:
        base_parts = base_parts[:-drop]
    return ".".join(base_parts + ([suffix] if suffix else []))


def _collect_literal_dynamic_imports(source: str, path: Path, tree: ast.AST, files: dict[str, Path]):
    """Find literal importlib.import_module(...) and runpy.run_path(...) targets."""
    importlib_aliases = {"importlib"}
    import_module_aliases = {"import_module"}
    runpy_aliases = {"runpy"}
    run_path_aliases: set[str] = set()
    for stmt, _ in import_statements(tree):
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name == "importlib":
                    importlib_aliases.add(alias.asname or "importlib")
                elif alias.name == "runpy":
                    runpy_aliases.add(alias.asname or "runpy")
        elif isinstance(stmt, ast.ImportFrom) and stmt.level == 0:
            if stmt.module == "importlib":
                for alias in stmt.names:
                    if alias.name == "import_module":
                        import_module_aliases.add(alias.asname or "import_module")
            elif stmt.module == "runpy":
                for alias in stmt.names:
                    if alias.name == "run_path":
                        run_path_aliases.add(alias.asname or "run_path")

    default_package = source if path.name == "__init__.py" else source.rsplit(".", 1)[0]
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_import_module = (
            (isinstance(func, ast.Attribute) and func.attr == "import_module"
             and _dotted_name(func.value) in importlib_aliases)
            or (isinstance(func, ast.Name) and func.id in import_module_aliases)
        )
        if is_import_module:
            arg = _call_arg(node, 0, "name")
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                raw_target = arg.value
                if raw_target.startswith("."):
                    pkg_arg = _call_arg(node, 1, "package")
                    package = None
                    if isinstance(pkg_arg, ast.Name) and pkg_arg.id == "__package__":
                        package = default_package
                    elif isinstance(pkg_arg, ast.Constant) and isinstance(pkg_arg.value, str):
                        package = pkg_arg.value
                    target = _resolve_relative_module(raw_target, package) if package else ""
                else:
                    target = raw_target
                if target in files:
                    found.append((node.lineno, target, f"import_module({raw_target!r})"))
        is_run_path = (
            (isinstance(func, ast.Attribute) and func.attr == "run_path"
             and _dotted_name(func.value) in runpy_aliases)
            or (isinstance(func, ast.Name) and func.id in run_path_aliases)
        )
        if is_run_path:
            arg = _call_arg(node, 0, "path_name")
            parts = _path_literals(arg) if arg is not None else None
            if parts and parts[-1].endswith(".py"):
                target = "forge." + ".".join([*parts[:-1], parts[-1][:-3]])
                if target in files:
                    found.append((node.lineno, target, f"runpy.run_path({'/'.join(parts)!r})"))
    return found


def _path_literals(node: ast.AST) -> list[str] | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str" and node.args:
        return _path_literals(node.args[0])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        left = _path_literals(node.left)
        right = _path_literals(node.right)
        if left is not None and right is not None:
            return left + right
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "with_name":
        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            return [node.args[0].value]
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    return None


def _collect_table_edges(files: dict[str, Path], trees: dict[str, ast.AST]):
    """Resolve CLI ROUTES/GROUP_OWNERS, settings PROVIDERS, companion MODULES, and ship_owners."""
    extra: list[tuple[str, int, str, str]] = []
    modules = set(files)

    # CLI ROUTES and GROUP_OWNERS
    cli_tree = trees.get("forge.cli")
    if cli_tree is not None:
        for table in ("ROUTES", "GROUP_OWNERS"):
            mapping = _literal_dict_assign(cli_tree, table)
            if isinstance(mapping, dict):
                for key, short in sorted(mapping.items()):
                    if isinstance(short, str):
                        owner = _resolve_short_owner(short, modules)
                        if owner:
                            extra.append(("forge.cli", 0, owner, f"cli.{table}[{key!r}]"))

    # Provider table dispatch (state.settings.PROVIDERS -> box)
    settings_tree = trees.get("forge.state.settings")
    if settings_tree is not None:
        providers = _literal_dict_assign(settings_tree, "PROVIDERS")
        if isinstance(providers, dict):
            caller = "forge.box" if "forge.box" in modules else "forge.adapters.box"
            if caller in modules:
                for name, entry in sorted(providers.items()):
                    if isinstance(entry, tuple) and len(entry) == 2 and isinstance(entry[1], str):
                        owner = _resolve_short_owner(entry[1], modules)
                        if owner:
                            extra.append((caller, 0, owner, f"PROVIDERS[{name!r}]"))

    # Companion loader owner map
    comp_tree = trees.get("forge.workflows.companion")
    if comp_tree is not None:
        comp_modules = _literal_dict_assign(comp_tree, "MODULES")
        owner_map = {}
        for node in ast.walk(comp_tree):
            if isinstance(node, ast.Dict):
                try:
                    value = ast.literal_eval(node)
                except (ValueError, TypeError):
                    continue
                if isinstance(value, dict) and {"starters", "ui", "aws"} <= value.keys():
                    owner_map = value
                    break
        if isinstance(comp_modules, dict):
            for name, entry in sorted(comp_modules.items()):
                short = owner_map.get(name, entry[0] if isinstance(entry, tuple) else "")
                if isinstance(short, str) and short:
                    target = f"forge.{short}" if f"forge.{short}" in modules else _resolve_short_owner(short, modules)
                    if target:
                        extra.append(("forge.workflows.companion", 0, target, f"companion.MODULES[{name!r}]"))

    # Built-in ship discovery (top-level ships() in workflows/ or root shims)
    if "forge.workflows.sync" in modules:
        seen_short: set[str] = set()
        candidates = sorted(
            (name for name in modules if name.startswith("forge.workflows.") and name.count(".") == 2),
        ) + sorted(
            (name for name in modules if name.startswith("forge.") and name.count(".") == 1 and name != "forge"),
        )
        for mod in candidates:
            short = mod.rsplit(".", 1)[-1]
            if short in seen_short:
                continue
            tree = trees[mod]
            if any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "ships"
                   for node in tree.body):
                seen_short.add(short)
                extra.append(("forge.workflows.sync", 0, mod, f"ship_owners({short!r})"))

    return extra


def _shortest_cycle_paths(edges: dict[str, set[str]], group: list[str], limit: int = 5) -> list[list[str]]:
    members = set(group)
    paths: list[list[str]] = []
    seen_cycles: set[tuple[str, ...]] = set()
    for start in group:
        for nxt in sorted(edges[start] & members):
            # BFS from nxt back to start inside the SCC
            queue = deque([(nxt, [start, nxt])])
            visited = {nxt}
            while queue:
                node, path = queue.popleft()
                if node == start:
                    cycle = path
                    key = tuple(min(cycle[i:-1] + cycle[:i] for i in range(len(cycle) - 1)))
                    if key not in seen_cycles:
                        seen_cycles.add(key)
                        paths.append(cycle)
                    break
                for neighbor in sorted(edges[node] & members):
                    if neighbor == start or neighbor not in visited:
                        visited.add(neighbor)
                        queue.append((neighbor, path + [neighbor]))
            if len(paths) >= limit:
                return paths
    return paths


MODULE_DUNDERS = frozenset({
    "__name__", "__doc__", "__package__", "__loader__", "__spec__",
    "__path__", "__file__", "__cached__", "__builtins__", "__dict__",
    "__class__", "__annotations__", "__all__",
})


def _extract_target_names(target: ast.AST) -> set[str]:
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        return {n for elt in target.elts for n in _extract_target_names(elt)}
    if isinstance(target, ast.Starred):
        return _extract_target_names(target.value)
    return set()


def _arg_names(args: ast.arguments) -> list[str]:
    names = [a.arg for a in args.posonlyargs + args.args + args.kwonlyargs]
    if args.vararg:
        names.append(args.vararg.arg)
    if args.kwarg:
        names.append(args.kwarg.arg)
    return names


def _pattern_names(pattern: ast.AST) -> set[str]:
    if hasattr(ast, "MatchAs") and isinstance(pattern, ast.MatchAs):
        names = {pattern.name} if pattern.name else set()
        return names | (_pattern_names(pattern.pattern) if pattern.pattern else set())
    if hasattr(ast, "MatchStar") and isinstance(pattern, ast.MatchStar) and pattern.name:
        return {pattern.name}
    if hasattr(ast, "MatchMapping") and isinstance(pattern, ast.MatchMapping):
        names = {pattern.rest} if pattern.rest else set()
        return names | {n for p in pattern.patterns for n in _pattern_names(p)}
    return {n for child in ast.iter_child_nodes(pattern) for n in _pattern_names(child)}


def _stmt_blocks(stmt: ast.stmt) -> list[tuple[list[ast.stmt], set[str]]]:
    """Return nested statement blocks and names bound by each block header."""
    if isinstance(stmt, (ast.If, ast.While, ast.For, ast.AsyncFor)):
        return [(stmt.body, set()), (stmt.orelse, set())]
    if isinstance(stmt, (ast.With, ast.AsyncWith)):
        return [(stmt.body, set())]
    if isinstance(stmt, ast.Try) or (hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)):
        blocks: list[tuple[list[ast.stmt], set[str]]] = [(stmt.body, set())]
        for h in stmt.handlers:
            blocks.append((h.body, {h.name} if h.name else set()))
        blocks.extend([(stmt.orelse, set()), (stmt.finalbody, set())])
        return blocks
    if hasattr(ast, "Match") and isinstance(stmt, ast.Match):
        return [(c.body, _pattern_names(c.pattern)) for c in stmt.cases]
    return []


def _literal_strings(node: ast.AST) -> set[str] | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"frozenset", "set", "tuple", "list"}:
        return _literal_strings(node.args[0]) if len(node.args) == 1 and not node.keywords else None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
        return {e.value for e in node.elts}
    return None


def _is_raise_attr_error(stmt: ast.stmt) -> bool:
    if not isinstance(stmt, ast.Raise) or stmt.exc is None:
        return False
    exc = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
    return isinstance(exc, ast.Name) and exc.id == "AttributeError"


def _getattr_delegate(stmt: ast.stmt, name_var: str, mod_aliases: dict[str, str]) -> str | None:
    if not isinstance(stmt, ast.Return) or not isinstance(stmt.value, ast.Call):
        return None
    call = stmt.value
    if (isinstance(call.func, ast.Name) and call.func.id == "getattr"
            and len(call.args) == 2 and not call.keywords
            and isinstance(call.args[1], ast.Name) and call.args[1].id == name_var):
        target = _dotted_name(call.args[0])
        return mod_aliases.get(target) if target else None
    return None


def _name_literals(test: ast.AST, name_var: str, const_sets: dict[str, set[str]]) -> set[str] | None:
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        names: set[str] = set()
        for value in test.values:
            part = _name_literals(value, name_var, const_sets)
            if part is None:
                return None
            names.update(part)
        return names
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.left, ast.Name) and test.left.id == name_var:
        op, comp = test.ops[0], test.comparators[0]
        if isinstance(op, ast.Eq) and isinstance(comp, ast.Constant) and isinstance(comp.value, str):
            return {comp.value}
        if isinstance(op, ast.In):
            vals = _literal_strings(comp)
            if vals is not None:
                return vals
            if isinstance(comp, ast.Name) and comp.id in const_sets:
                return set(const_sets[comp.id])
    return None


def _analyze_getattr(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    const_sets: dict[str, set[str]],
    mod_aliases: dict[str, str],
) -> tuple[bool, set[str], list[str]]:
    """Return (is_open_dynamic, literal_names, delegate_modules) for a __getattr__ function."""
    all_args = func.args.posonlyargs + func.args.args
    if not all_args:
        return True, set(), []
    name_arg = all_args[-1].arg
    literals: set[str] = set()
    delegates: list[str] = []
    body = list(func.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    for stmt in body:
        if isinstance(stmt, ast.If):
            matched = _name_literals(stmt.test, name_arg, const_sets)
            if matched is None:
                return True, set(), []
            literals.update(matched)
            if stmt.orelse:
                if len(stmt.orelse) == 1 and _is_raise_attr_error(stmt.orelse[0]):
                    continue
                delegate = _getattr_delegate(stmt.orelse[0], name_arg, mod_aliases) if len(stmt.orelse) == 1 else None
                if delegate:
                    delegates.append(delegate)
                    continue
                return True, set(), []
        elif not _is_raise_attr_error(stmt):
            delegate = _getattr_delegate(stmt, name_arg, mod_aliases)
            if not delegate:
                return True, set(), []
            delegates.append(delegate)
    return False, literals, delegates


def _is_sys_modules_class_assign(target: ast.AST) -> bool:
    return (
        isinstance(target, ast.Attribute) and target.attr == "__class__"
        and isinstance(target.value, ast.Subscript)
        and isinstance(target.value.value, ast.Attribute)
        and isinstance(target.value.value.value, ast.Name)
        and target.value.value.value.id == "sys"
        and target.value.value.attr == "modules"
        and isinstance(target.value.slice, ast.Name)
        and target.value.slice.id == "__name__"
    )


def _build_module_exports(
    files: dict[str, Path],
    trees: dict[str, ast.AST],
    module_forwards: dict[str, str],
) -> dict[str, set[str] | None]:
    """Build exported symbol sets per module. None means genuinely open dynamic __getattr__."""
    submodules: dict[str, set[str]] = defaultdict(set)
    for mod in files:
        if "." in mod:
            parent, child = mod.rsplit(".", 1)
            submodules[parent].add(child)

    direct_exports: dict[str, set[str]] = {}
    delegates: dict[str, list[str]] = {}
    open_dynamic: set[str] = set()
    star_imports: dict[str, list[str]] = defaultdict(list)

    for mod, tree in trees.items():
        path = files[mod]
        body = tree.body if isinstance(tree, ast.Module) else []
        names: set[str] = set(MODULE_DUNDERS) | submodules.get(mod, set())
        mod_aliases: dict[str, str] = {}
        funcs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        classes: dict[str, ast.ClassDef] = {}
        const_sets: dict[str, set[str]] = {}
        class_overrides: list[str] = []
        is_open = False

        def walk_body(nodes: list[ast.stmt]):
            nonlocal is_open
            for stmt in nodes:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    names.add(stmt.name)
                    funcs[stmt.name] = stmt
                elif isinstance(stmt, ast.ClassDef):
                    names.add(stmt.name)
                    classes[stmt.name] = stmt
                elif isinstance(stmt, ast.Assign):
                    vals = _literal_strings(stmt.value)
                    for target in stmt.targets:
                        names.update(_extract_target_names(target))
                        if vals is not None and isinstance(target, ast.Name):
                            const_sets[target.id] = vals
                        if _is_sys_modules_class_assign(target) and isinstance(stmt.value, ast.Name):
                            class_overrides.append(stmt.value.id)
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    names.add(stmt.target.id)
                    if stmt.value is not None and (vals := _literal_strings(stmt.value)) is not None:
                        const_sets[stmt.target.id] = vals
                elif isinstance(stmt, ast.Import):
                    for alias in stmt.names:
                        names.add(alias.asname or alias.name.split(".")[0])
                        if alias.name in files:
                            mod_aliases[alias.asname or alias.name] = alias.name
                elif isinstance(stmt, ast.ImportFrom):
                    base = _resolve_import_from(mod, path, stmt)
                    for alias in stmt.names:
                        if alias.name == "*":
                            if base in files:
                                star_imports[mod].append(base)
                            else:
                                is_open = True
                            continue
                        bound = alias.asname or alias.name
                        names.add(bound)
                        candidate = f"{base}.{alias.name}" if base else alias.name
                        if candidate in files:
                            mod_aliases[bound] = candidate
                else:
                    for block, extra in _stmt_blocks(stmt):
                        names.update(extra)
                        walk_body(block)

        walk_body(body)
        mod_delegates: list[str] = []
        hook_funcs = ([funcs["__getattr__"]] if "__getattr__" in funcs else [])
        for cls_name in class_overrides:
            cls_def = classes.get(cls_name)
            if cls_def is not None:
                cls_getattr = next(
                    (n for n in cls_def.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "__getattr__"),
                    None,
                )
                if cls_getattr is not None:
                    hook_funcs.append(cls_getattr)
        for fn in hook_funcs:
            fn_open, fn_lits, fn_delegates = _analyze_getattr(fn, const_sets, mod_aliases)
            if fn_open:
                is_open = True
            else:
                names.update(fn_lits)
                mod_delegates.extend(fn_delegates)

        if is_open:
            open_dynamic.add(mod)
        direct_exports[mod] = names
        delegates[mod] = mod_delegates

    cache: dict[str, set[str] | None] = {}

    def resolve(mod: str, visiting: set[str]) -> set[str] | None:
        canon = _canonical(mod, module_forwards)
        if canon in cache:
            return cache[canon]
        if canon in visiting:
            return direct_exports.get(canon, set())
        if canon in open_dynamic:
            cache[canon] = None
            return None
        visiting.add(canon)
        result = set(direct_exports.get(canon, ()))
        for target in [*delegates.get(canon, ()), *star_imports.get(canon, ())]:
            extra = resolve(target, visiting)
            if extra is None:
                visiting.discard(canon)
                cache[canon] = None
                return None
            result.update(extra)
        visiting.discard(canon)
        cache[canon] = result
        return result

    return {mod: resolve(mod, set()) for mod in files}


def _collect_scope_bindings(
    stmts: list[ast.stmt],
    source: str,
    path: Path,
    files: dict[str, Path],
) -> tuple[dict[str, set[str]], set[str]]:
    """Collect module alias bindings and non-module shadowed names in one scope."""
    aliases: dict[str, set[str]] = defaultdict(set)
    non_module: set[str] = set()

    def walk(nodes: list[ast.stmt]):
        for stmt in nodes:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.asname:
                        (aliases[alias.asname].add(alias.name) if alias.name in files else non_module.add(alias.asname))
                    elif alias.name in files:
                        aliases[alias.name].add(alias.name)
                    else:
                        non_module.add(alias.name.split(".")[0])
            elif isinstance(stmt, ast.ImportFrom):
                base = _resolve_import_from(source, path, stmt)
                for alias in stmt.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name
                    candidate = f"{base}.{alias.name}" if base else alias.name
                    (aliases[bound].add(candidate) if candidate in files else non_module.add(bound))
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                non_module.add(stmt.name)
            elif isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    non_module.update(_extract_target_names(target))
            elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)) and isinstance(stmt.target, ast.Name):
                non_module.add(stmt.target.id)
            else:
                if isinstance(stmt, (ast.For, ast.AsyncFor)):
                    non_module.update(_extract_target_names(stmt.target))
                elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                    for item in stmt.items:
                        if item.optional_vars is not None:
                            non_module.update(_extract_target_names(item.optional_vars))
                for block, extra in _stmt_blocks(stmt):
                    non_module.update(extra)
                    walk(block)

    def walk_walrus(node: ast.AST):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            non_module.add(node.target.id)
        for child in ast.iter_child_nodes(node):
            walk_walrus(child)

    walk(stmts)
    for stmt in stmts:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            walk_walrus(stmt)
    return aliases, non_module


def _check_symbol_refs(
    files: dict[str, Path],
    trees: dict[str, ast.AST],
    module_forwards: dict[str, str],
) -> list[tuple[Path, int, str, str]]:
    """Check from-imports and scoped module attribute reads against module exports."""
    exports = _build_module_exports(files, trees, module_forwards)
    missing: list[tuple[Path, int, str, str]] = []
    seen: set[tuple[Path, int, str, str]] = set()

    def record(path: Path, line: int, source: str, ref: str):
        key = (path, line, source, ref)
        if key not in seen:
            seen.add(key)
            missing.append(key)

    def check_expr(node: ast.AST, source: str, path: Path, scope: dict[str, str | None]):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return
        if isinstance(node, ast.Lambda):
            inner = dict(scope)
            for name in _arg_names(node.args):
                inner[name] = None
            check_expr(node.body, source, path, inner)
            return
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            inner = dict(scope)
            for gen in node.generators:
                check_expr(gen.iter, source, path, inner)
                for name in _extract_target_names(gen.target):
                    inner[name] = None
                for if_clause in gen.ifs:
                    check_expr(if_clause, source, path, inner)
            for sub in ((node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)):
                check_expr(sub, source, path, inner)
            return
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            receiver = _dotted_name(node.value)
            if receiver is not None and (target_mod := scope.get(receiver)) is not None:
                mod_exports = exports.get(target_mod)
                if mod_exports is not None and node.attr not in mod_exports:
                    record(path, node.lineno, source, f"{receiver}.{node.attr} (missing on {target_mod})")
                return
        for child in ast.iter_child_nodes(node):
            check_expr(child, source, path, scope)

    def check_stmts(
        stmts: list[ast.stmt],
        source: str,
        path: Path,
        parent_scope: dict[str, str | None],
        is_class_body: bool = False,
        new_scope: bool = True,
    ):
        if new_scope:
            aliases, non_module = _collect_scope_bindings(stmts, source, path, files)
            scope = dict(parent_scope)
            for name in non_module:
                scope[name] = None
            for name, mods in aliases.items():
                scope[name] = next(iter(mods)) if name not in non_module and len(mods) == 1 else None
        else:
            scope = parent_scope

        header_scope = parent_scope if is_class_body else scope
        for stmt in stmts:
            if isinstance(stmt, ast.ImportFrom):
                base = _resolve_import_from(source, path, stmt)
                base_exports = exports.get(base) if base in files else None
                if base_exports is not None:
                    for alias in stmt.names:
                        if alias.name != "*" and f"{base}.{alias.name}" not in files and alias.name not in base_exports:
                            record(path, stmt.lineno, source, f"from {base} import {alias.name}")
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for expr in [*stmt.decorator_list, *stmt.args.defaults, *(d for d in stmt.args.kw_defaults if d is not None)]:
                    check_expr(expr, source, path, header_scope)
                fn_scope = dict(header_scope)
                for name in _arg_names(stmt.args):
                    fn_scope[name] = None
                check_stmts(stmt.body, source, path, fn_scope)
            elif isinstance(stmt, ast.ClassDef):
                for expr in [*stmt.decorator_list, *stmt.bases, *(kw.value for kw in stmt.keywords)]:
                    check_expr(expr, source, path, header_scope)
                check_stmts(stmt.body, source, path, header_scope, is_class_body=True)
            else:
                blocks = _stmt_blocks(stmt)
                if blocks:
                    if isinstance(stmt, (ast.If, ast.While)):
                        check_expr(stmt.test, source, path, scope)
                    elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                        check_expr(stmt.iter, source, path, scope)
                    elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                        for item in stmt.items:
                            check_expr(item.context_expr, source, path, scope)
                    elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
                        check_expr(stmt.subject, source, path, scope)
                        for case in stmt.cases:
                            if case.guard is not None:
                                check_expr(case.guard, source, path, scope)
                    for block, _ in blocks:
                        check_stmts(block, source, path, scope, is_class_body=is_class_body, new_scope=False)
                else:
                    for child in ast.iter_child_nodes(stmt):
                        check_expr(child, source, path, scope)

    for source, tree in trees.items():
        if isinstance(tree, ast.Module):
            check_stmts(tree.body, source, files[source], {})
    return missing


def _check_tree(root: Path):
    files: dict[str, Path] = {}
    trees: dict[str, ast.AST] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if rel.parts[0] == "templates" or "__pycache__" in rel.parts:
            continue
        name = _module_name(root, path)
        files[name] = path
        trees[name] = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    module_forwards, name_owners = _collect_forwards(files, trees)
    raw_edges: dict[str, set[str]] = {name: set() for name in files}
    canonical_edges: dict[str, set[str]] = {
        _canonical(name, module_forwards): set() for name in files
    }
    violations: list[tuple[Path, int, str, str, str, str]] = []

    def record_edge(source: str, line: int, raw_target: str, canonical_target: str, label: str):
        if raw_target in files and raw_target != source:
            raw_edges[source].add(raw_target)
        src_canon = _canonical(source, module_forwards)
        raw_canon = _canonical(raw_target, module_forwards) if raw_target in files else None
        dst_canon = _canonical(canonical_target, module_forwards)
        if raw_canon is not None and src_canon != raw_canon:
            canonical_edges[src_canon].add(raw_canon)
        if src_canon != dst_canon and dst_canon in canonical_edges:
            canonical_edges[src_canon].add(dst_canon)
        src_layer = _layer_of(src_canon)
        dst_layer = _layer_of(dst_canon)
        if src_layer is not None and dst_layer is not None and dst_layer > src_layer:
            violations.append((files[source], line, source, label, dst_canon,
                               f"{src_canon.split('.')[1]} -> {dst_canon.split('.')[1]}"))

    for source, tree in trees.items():
        path = files[source]
        wrapper_aliases: dict[str, str] = {}
        for stmt, _ in import_statements(tree):
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.name in files:
                        record_edge(source, stmt.lineno, alias.name, alias.name, f"import {alias.name}")
                        if alias.name in name_owners:
                            wrapper_aliases[alias.asname or alias.name] = alias.name
            else:
                base = _resolve_import_from(source, path, stmt)
                for alias in stmt.names:
                    if alias.name == "*":
                        if base in files:
                            record_edge(source, stmt.lineno, base, base, f"from {base} import *")
                        continue
                    candidate = f"{base}.{alias.name}" if base else alias.name
                    if candidate in files:
                        record_edge(source, stmt.lineno, candidate, candidate, f"from {base} import {alias.name}")
                        if candidate in name_owners:
                            wrapper_aliases[alias.asname or alias.name] = candidate
                    elif base in files:
                        resolved_owner = name_owners.get(base, {}).get(alias.name, base)
                        record_edge(source, stmt.lineno, base, resolved_owner,
                                    f"from {base} import {alias.name}")
        if wrapper_aliases:
            seen_attrs: set[tuple[str, str, str]] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute):
                    receiver = _dotted_name(node.value)
                    if receiver in wrapper_aliases:
                        wrapper = wrapper_aliases[receiver]
                        owner = name_owners.get(wrapper, {}).get(node.attr)
                        if owner:
                            key = (wrapper, node.attr, owner)
                            if key not in seen_attrs:
                                seen_attrs.add(key)
                                record_edge(source, node.lineno, wrapper, owner,
                                            f"{receiver}.{node.attr} via {wrapper}")
        for line, target, label in _collect_literal_dynamic_imports(source, path, tree, files):
            record_edge(source, line, target, target, label)

    for source, line, target, label in _collect_table_edges(files, trees):
        record_edge(source, line, target, target, label)

    # Check forwarding edges from root shims
    for shim, target in sorted(module_forwards.items()):
        if target in files and target != shim:
            raw_edges[shim].add(target)

    # Unexpected implementations at package root
    unexpected_root: list[Path] = []
    for path in sorted(root.glob("*.py")):
        name = _module_name(root, path)
        if path.name not in ALLOWED_ROOT_FILES and name not in module_forwards:
            unexpected_root.append(path)

    # Mutual pairs and SCC cycle groups on the complete canonical runtime graph
    # (including forge, forge.cli, and mixed compatibility wrappers; simple forwards collapsed)
    layer_modules = sorted(m for m in files if _layer_of(m) is not None)
    all_modules = sorted(canonical_edges)
    pair_count = sum(
        a < b and a in canonical_edges[b]
        for a in all_modules
        for b in canonical_edges[a]
    )
    groups = list(cycle_groups({m: canonical_edges[m] for m in all_modules}))

    missing_symbols = _check_symbol_refs(files, trees, module_forwards)

    return {
        "files": len(files),
        "layer_files": len(layer_modules),
        "forwards": len(module_forwards),
        "pairs": pair_count,
        "violations": violations,
        "cycles": [(group, _shortest_cycle_paths(canonical_edges, group)) for group in groups],
        "unexpected_root": unexpected_root,
        "missing_symbols": missing_symbols,
    }


def check(root: Path) -> int:
    if not root.exists():
        print(f"Error: package root does not exist: {root.as_posix()}")
        return 1
    if not root.is_dir():
        print(f"Error: package root is not a directory: {root.as_posix()}")
        return 1
    result = _check_tree(root)
    if result["files"] == 0:
        print(f"Error: no runtime Python files found under {root.as_posix()}")
        return 1
    print(f"Runtime Python files: {result['files']} ({result['layer_files']} in layers, {result['forwards']} simple forwards)")
    print(f"Canonical mutual import pairs: {result['pairs']}")
    print(f"Upward layer violations: {len(result['violations'])}")
    print(f"Cycle groups: {len(result['cycles'])}")
    print(f"Unexpected root implementations: {len(result['unexpected_root'])}")
    print(f"Missing symbol references: {len(result['missing_symbols'])}")

    if result["violations"]:
        print("\nUpward layer violations:")
        for path, line, source, label, resolved, layers in result["violations"]:
            rel = path.relative_to(root.parent.parent) if path.is_relative_to(root.parent.parent) else path
            print(f"- {rel.as_posix()}:{line}: {source} ({label}) -> {resolved} [{layers}]")

    if result["cycles"]:
        print("\nCycle groups:")
        for group, paths in result["cycles"]:
            print(f"- ({len(group)}) {', '.join(group)}")
            for cycle in paths:
                print(f"  path: {' -> '.join(cycle)}")

    if result["unexpected_root"]:
        print("\nUnexpected root implementations:")
        for path in result["unexpected_root"]:
            rel = path.relative_to(root.parent.parent) if path.is_relative_to(root.parent.parent) else path
            print(f"- {rel.as_posix()}")

    if result["missing_symbols"]:
        print("\nMissing symbol references:")
        for path, line, source, ref in result["missing_symbols"]:
            rel = path.relative_to(root.parent.parent) if path.is_relative_to(root.parent.parent) else path
            print(f"- {rel.as_posix()}:{line}: {source} ({ref})")

    if result["violations"] or result["cycles"] or result["unexpected_root"] or result["missing_symbols"]:
        return 1
    print("\nOK: zero import cycles, zero upward layer violations, zero missing symbol references, and no unexpected root implementations.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", metavar="REVISION", help="Git revision to report")
    parser.add_argument("--check", action="store_true", help="Check runtime imports against layer order and cycles")
    parser.add_argument("--root", metavar="PATH", type=Path, default=Path(PACKAGE), help="Package root to check")
    args = parser.parse_args()
    if args.report:
        revision = subprocess.check_output(
            ["git", "rev-parse", "--verify", "--end-of-options", f"{args.report}^{{commit}}"], text=True
        ).strip()
        report(revision)
        return
    raise SystemExit(check(args.root.resolve()))


if __name__ == "__main__":
    main()
