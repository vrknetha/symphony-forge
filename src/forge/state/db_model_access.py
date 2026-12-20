"""Resolve static model queries to the same table names used by raw SQL."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import PurePosixPath

from forge.state import db_sql

Tables = dict[str, tuple[str, str]]
Reference = tuple[int, str, str]


def package(path: str) -> str:
    return ".".join(PurePosixPath(path).with_suffix("").parts[2:]).removesuffix(".__init__")


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return _dotted(node.value) + "." + node.attr
    return node.id if isinstance(node, ast.Name) else ""


_STATEMENTS = {"select", "insert", "update", "delete", "join", "outerjoin", "exists"}
_SESSION = {"get", "get_one", "query", "add", "add_all", "merge", "delete", "refresh",
            "execute", "scalar", "scalars", "stream", "stream_scalars",
            "bulk_insert_mappings", "bulk_update_mappings", "bulk_save_objects"}


def parse_python(source: str) -> ast.Module | None:
    """Read the starter's newer Python syntax without shifting query or waiver lines."""
    while True:
        try:
            return ast.parse(source)
        except SyntaxError as error:
            if not error.lineno:
                return None
            lines = source.split("\n")
            index = error.lineno - 1
            line = lines[index]
            # Python 3.14 allows multiple exception types without parentheses.
            fixed = re.sub(r"^(\s*except\s+)([\w.]+(?:\s*,\s*[\w.]+)+)\s*:", r"\1(\2):", line)
            # Python 3.12 added type aliases and generic function and class headers.
            fixed = re.sub(r"^(\s*(?:async\s+)?(?:def|class|type)\s+\w+)\[[^]]+\]", r"\1", fixed)
            fixed = re.sub(r"^(\s*)type\s+(\w+\s*=)", r"\1\2", fixed)
            if fixed == line:
                return None
            lines[index] = fixed
            source = "\n".join(lines)


def python(path: str, source: str, models: Tables) -> Iterator[Reference]:
    tree = parse_python(source)
    if tree is None:
        return
    imports = {node.name: package(path) + "." + node.name for node in tree.body
               if isinstance(node, ast.ClassDef)}
    sessions = {"db", "session", "s"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package(path).split(".")[:-node.level]
                base = ".".join(filter(None, [*parent, base]))
            for alias in node.names:
                imports[alias.asname or alias.name] = base + "." + alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                imports[alias.asname or root] = alias.name if alias.asname else root

    def resolve(node: ast.AST) -> str:
        root, dot, tail = _dotted(node).partition(".")
        return imports.get(root, root) + dot + tail

    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def binding(node: ast.Name) -> tuple[ast.AST, str]:
        scope: ast.AST = node
        while not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            scope = parents[scope]
        return scope, node.id

    instances = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation:
            if resolve(node.annotation).split(".")[-1] in {"Session", "AsyncSession"}:
                sessions.add(node.arg)
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Call):
            model = resolve(node.value.func)
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and model in models:
                    instances[binding(target)] = models[model]

    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        func = call.func
        name = resolve(func)
        op = name.split(".")[-1]
        session = (isinstance(func, ast.Attribute) and op in _SESSION
                   and _dotted(func.value).split(".")[-1] in sessions)
        if not session and not (op in _STATEMENTS and (name.startswith("sqlalchemy.") or name == op)):
            continue
        # Include filters, joins and select_from on the same statement.
        args = [*call.args, *call.keywords]
        if session and op != "query":
            args = args[:1]
        while isinstance(parents.get(call), ast.Attribute) and isinstance(parents.get(parents[call]), ast.Call):
            call = parents[parents[call]]
            args.extend([*call.args, *call.keywords])
        for arg in args:
            for ref in ast.walk(arg):
                if not isinstance(ref, (ast.Name, ast.Attribute)):
                    continue
                table = models.get(resolve(ref))
                if session and isinstance(ref, ast.Name):
                    table = table or instances.get(binding(ref))
                if table:
                    yield ref.lineno, *table


_DELEGATE = re.compile(
    r"\b(\w+)\s*\.\s*(\w+)\s*\.\s*"
    r"(?:find(?:First|Unique)(?:OrThrow)?|findMany|count|aggregate|groupBy|upsert|"
    r"(?:create|update)(?:Many(?:AndReturn)?)?|delete(?:Many)?)\s*\("
)
_FIELD = re.compile(r"""[(){}]|['"]?(\w+)['"]?\s*:(?!\s*false\b)""")


def typescript(source: str, models: Tables, relations: dict[str, dict[str, str]]) -> Iterator[Reference]:
    def mask(token: re.Match[str]) -> str:
        if token["typed"] or (token["body"] and token["body"].isidentifier()
                              and source[token.end():].lstrip().startswith(":")):
            return token[0]
        return re.sub(r"[^\n]", " ", token[0])

    code = db_sql.TYPESCRIPT.sub(mask, source)
    clients = {"prisma", "tx", "db", "client", "transaction"}
    clients.update(re.findall(r"\b(\w+)\??\s*:\s*(?:Prisma\.)?(?:PrismaClient|PrismaService|TransactionClient)\b", code))
    clients.update(re.findall(r"\$transaction\s*\(\s*(?:async\s*)?\(?\s*(\w+)", code))
    clients.update(re.findall(r"\b(\w+)\s*=\s*(?:new\s+PrismaClient|(?:this\.)?prisma)\b", code))
    delegates = {name[0].lower() + name[1:]: name for name in models}
    for call in _DELEGATE.finditer(code):
        model = delegates.get(call[2])
        if not model or call[1] not in clients:
            continue
        yield 1 + code.count("\n", 0, call.start(2)), *models[model]
        # Follow relation fields through literal argument objects. Other keys
        # (include, data, where, nested create, etc.) keep the current model.
        stack = [model]
        pending = model
        for token in _FIELD.finditer(code, call.end()):
            if token[0] in ("(", "{"):
                stack.append(pending)
            elif token[0] in (")", "}"):
                stack.pop()
                if not stack:
                    fluent = re.match(r"\s*\.\s*(\w+)\s*\(", code[token.end():])
                    if fluent and (target := relations[model].get(fluent[1])) in models:
                        yield 1 + code.count("\n", 0, token.end() + fluent.start(1)), *models[target]
                    break
                pending = stack[-1]
            else:
                target = relations[stack[-1]].get(token[1])
                pending = target if target in models else stack[-1]
                if target in models:
                    yield 1 + code.count("\n", 0, token.start(1)), *models[target]
