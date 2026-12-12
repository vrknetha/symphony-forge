"""Check committed module queries against the tables declared on the same branch."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from forge import db_model_access, db_sql, repo

_MODULE = re.compile(r"(?:libs/([^/]+)/(?:server|src)|apps/api/(?:app|src)/([^/]+))/")
_SKIP = {"test", "tests", "__tests__", "spec", "generated", "__generated__", "migrations", "migration"}


def _module(path: str) -> str:
    match = _MODULE.match(path)
    if not match:
        return ""
    file = PurePosixPath(path)
    if _SKIP.intersection(file.parts) or re.search(r"^test_|_test\.|(?:^|[.-])(?:spec|test|generated)\.", file.name):
        return ""
    return match[1] or match[2]


def _python_tables(source: str) -> Iterator[tuple[str, str, str]]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return  # Client code can use a newer Python syntax than Forge.
    for model in tree.body:
        if not isinstance(model, ast.ClassDef):
            continue
        fields = {target.id: node.value for node in model.body if isinstance(node, ast.Assign)
                  for target in node.targets if isinstance(target, ast.Name)}
        name = fields.get("__tablename__")
        args = fields.get("__table_args__")
        if not isinstance(name, ast.Constant) or not isinstance(name.value, str):
            continue
        schema = ""
        for options in args.elts if isinstance(args, ast.Tuple) else [args]:
            if isinstance(options, ast.Dict):
                for key, value in zip(options.keys, options.values):
                    if (isinstance(key, ast.Constant) and key.value == "schema"
                            and isinstance(value, ast.Constant) and isinstance(value.value, str)):
                        schema = value.value
        yield model.name, schema, name.value


def _prisma_tables(source: str) -> Iterator[tuple[str, str, str, dict[str, str]]]:
    source = re.sub(r"//[^\n]*", "", source)
    for model in re.finditer(r"\bmodel\s+(\w+)\s*\{", source):
        end = db_sql.balanced_end(source, model.end() - 1, "}")
        if end is None:
            continue
        body = source[model.end():end - 1]
        attrs = dict(re.findall(r'@@(schema|map)\s*\(\s*"([^"]+)"', body))
        fields = dict(re.findall(r"(?m)^\s*(\w+)\s+(\w+)", body))
        yield model[1], attrs.get("schema", ""), attrs.get("map", model[1]), fields


def check(top: Path, head: str, changed_files: list[str]) -> None:
    queries = [p for p in changed_files if p.endswith((".py", ".ts", ".sql")) and _module(p)]
    if not queries:
        return
    paths = repo.git("ls-tree", "-r", "--name-only", "-z", head, cwd=top).split("\0")
    servers = {_module(p) for p in paths if p.startswith(("libs/", "apps/api/src/"))} - {""}
    packages = {_module(p) for p in paths if p.startswith("apps/api/app/")} - {""}
    declarations = [p for p in paths if (p.endswith(".py") and _module(p))
                    or (p.startswith(("apps/api/prisma/", "prisma/", "libs/")) and p.endswith(".prisma")
                        and not _SKIP.intersection(PurePosixPath(p).parts))]
    blobs = repo.blob_texts(top, [f"{head}:{p}" for p in declarations + queries])
    owners: dict[tuple[str, str], set[str]] = {}
    prisma = {}
    relations = {}
    python = {}
    for path in declarations:
        source = blobs.get(f"{head}:{path}", "")
        if path.endswith(".prisma"):
            for model, schema, table, fields in _prisma_tables(source):
                owner = _module(path) or PurePosixPath(path).stem
                if (schema, table) == ("mcp", "IdempotencyKey"):
                    owner = "core"
                elif owner not in servers or owner == "shared":
                    owner = schema if schema in servers else ""
                owners.setdefault((schema, table), set()).add(owner)
                prisma[model] = (schema, table)
                relations[model] = fields
        elif "__tablename__" in source:
            for model, schema, table in _python_tables(source):
                owner = _module(path)
                if owner == "shared":
                    owner = schema if schema in packages else ""
                owners.setdefault((schema, table), set()).add(owner)
                python[db_model_access.package(path) + "." + model] = (schema, table)

    problems = []
    for path in queries:
        source = blobs.get(f"{head}:{path}")
        if not source:
            continue  # Deleted or empty.
        references, waived = db_sql.references(path, source)
        if path.endswith(".ts"):
            references.extend(db_model_access.typescript(source, prisma, relations))
        elif path.endswith(".py"):
            references.extend(db_model_access.python(path, source, python))
        for line, schema, table in sorted(set(references)):
            if line in waived:
                continue
            matches = [key for key in owners if key[1] == table and (not schema or key[0] == schema)]
            if len(matches) != 1 or len(owners[matches[0]]) != 1:
                continue
            key = matches[0]
            owner, = owners[key]
            if owner and owner != _module(path):
                name = ".".join(filter(None, key))
                problems.append(f"{path}:{line} queries {name}. Use the {owner} service.")
    if problems:
        raise repo.Refused("\n".join(problems),
                           "For an exception, add forge-db-ignore: <reason> in a comment at the end of that line.")
