"""Find literal SQL table references and line waivers in server source."""
from __future__ import annotations

import re
from collections.abc import Iterator

# Match whole source strings so comment markers inside them cannot waive a line.
_STRING = r"""(?P<quote>'''|\"\"\"|['"\x60])(?P<body>(?:\\.|(?!(?P=quote))[^\\])*)(?P=quote)"""
_PYTHON = re.compile(r"(?P<comment>#[^\n]*)|" + _STRING, re.S)
_TYPESCRIPT = re.compile(r"(?P<comment>//[^\n]*|/\*.*?\*/)|" + _STRING, re.S)
_RAW = re.compile(
    r"(?:\$(?:query|execute)Raw(?:Unsafe)?(?:<[^;]+?>)?|\bsql|\b(?:text|execute|exec_driver_sql|scalar))"
    r"\s*(?:\(\s*)?[rf]{0,2}$", re.I,
)
_IDENTIFIER = r'(?:"(?:[^"]|"")*"|[a-zA-Z_][\w$]*)'
_TABLE = re.compile(
    rf"\b(?:from|join|update|insert\s+into|delete\s+from)\s+(?:only\s+)?"
    rf"(?:(?P<schema>{_IDENTIFIER})\s*\.\s*)?(?P<table>{_IDENTIFIER})", re.I,
)
_CTE = re.compile(rf"(?:\bwith\s+(?:recursive\s+)?|,\s*)({_IDENTIFIER})\s+as\s*\(", re.I)
_SQL = re.compile(
    r"(?P<comment>--[^\n]*|/\*.*?\*/)|'(?:''|[^'])*'|\$\{[^}]*\}|"
    r'"(?:[^"]|"")*"', re.S,
)


def _waiver(token: re.Match[str]) -> bool:
    comment = token[0]
    body = comment[1:] if comment.startswith("#") else comment[2:]
    if comment.startswith("/*"):
        if not re.match(r"[ \t]*(?:\n|$)", token.string[token.end():]):
            return False
        body = body[:-2]
    return bool(re.fullmatch(r"[ \t]*forge-db-ignore:[ \t]*\S[^\n]*", body))


def _name(value: str) -> str:
    return value[1:-1].replace('""', '"') if value.startswith('"') else value.lower()


def _tables(sql: str, start: int, waived: set[int] | None) -> Iterator[tuple[int, str, str]]:
    def mask(token: re.Match[str]) -> str:
        value = token[0]
        if value.startswith('"'):
            return value
        if waived is not None and token["comment"] and _waiver(token):
            waived.add(start + sql.count("\n", 0, token.start()))
        # Preserve line numbers and keep values from joining adjacent keywords.
        return re.sub(r"[^\n]", " " if token["comment"] else "?", value)

    clean = _SQL.sub(mask, sql)
    for statement in clean.split(";"):
        aliases = {_name(match[1]) for match in _CTE.finditer(statement)}
        for match in _TABLE.finditer(statement):
            schema = _name(match["schema"] or "")
            table = _name(match["table"])
            if not schema and table in aliases:
                continue
            line = start + statement.count("\n", 0, match.start("table"))
            yield line, schema, table
        start += statement.count("\n")


def references(path: str, source: str) -> tuple[list[tuple[int, str, str]], set[int]]:
    waived: set[int] = set()
    if path.endswith(".sql"):
        return list(_tables(source, 1, waived)), waived
    tokens = _PYTHON if path.endswith(".py") else _TYPESCRIPT
    tables = []
    previous = 0
    for token in tokens.finditer(source):
        if token["comment"]:
            if _waiver(token):
                waived.add(1 + source.count("\n", 0, token.start()))
        elif _RAW.search(source, previous, token.start()):
            sql = token["body"].replace(r'\"', '"').replace(r"\'", "'")
            start = 1 + source.count("\n", 0, token.start())
            tables.extend(_tables(sql, start, waived if "\n" in sql else None))
        previous = token.end()
    return tables, waived
