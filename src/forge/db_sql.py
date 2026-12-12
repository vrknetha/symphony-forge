"""Find literal SQL table references and line waivers in server source."""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator

# Match whole source strings so comment markers inside them cannot waive a line.
_STRING = r"""(?P<quote>'''|\"\"\"|['"\x60])(?P<body>(?:\\.|(?!(?P=quote))[^\\])*)(?P=quote)"""
_PYTHON = re.compile(r"(?P<comment>#[^\n]*)|" + _STRING, re.S)
_ADJACENT = re.compile(r"(?:\s|#[^\n]*\n)*[rf]{0,2}" + _STRING, re.S | re.I)
_PRISMA = r"\$(?:query|execute)Raw(?:Unsafe)?"
TYPESCRIPT = re.compile(r"(?P<comment>//[^\n]*|/\*.*?\*/)|(?P<typed>" + _PRISMA + r"\s*<)|" + _STRING, re.S)
_RAW = re.compile(
    rf"(?:{_PRISMA}|\bsql|\b(?:text|execute|exec_driver_sql|scalar))"
    r"\s*(?:\(\s*)?[rf]{0,2}$", re.I,
)
_DELIMITERS = re.compile(r"//[^\n]*|/\*.*?\*/|=>|" + _STRING + r"|[{}<>]", re.S)
_IDENTIFIER = r'(?:"(?:[^"]|"")*"|[a-zA-Z_][\w$]*)'
_TABLE = re.compile(
    rf"\b(?:from|join|using|update|insert\s+into|delete\s+from)\s+(?:only\s+)?"
    rf"(?:(?P<schema>{_IDENTIFIER})\s*\.\s*)?(?P<table>{_IDENTIFIER})", re.I,
)
_CTE = re.compile(
    rf"(?:\bwith\s+(?:recursive\s+)?|,\s*)({_IDENTIFIER})\s*(?:\([^()]*\)\s*)?"
    r"as\s*(?:(?:not\s+)?materialized\s*)?\(", re.I,
)
_SQL = re.compile(
    r"(?P<comment>--[^\n]*|/\*.*?\*/)|'(?:''|[^'])*'|(?P<tag>\$\w*\$).*?(?P=tag)|\$?\{[^}]*\}|"
    r'"(?:[^"]|"")*"', re.S,
)


def balanced_end(source: str, opening: int, closing: str) -> int | None:
    """Skip a Prisma model or TypeScript type, ignoring delimiters in strings and comments."""
    depth = 1
    for token in _DELIMITERS.finditer(source, opening + 1):
        if token[0] == source[opening]:
            depth += 1
        elif token[0] == closing:
            depth -= 1
            if not depth:
                return token.end()
    return None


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


def _tables(sql: str, start: int, waived: set[int] | None, gaps: list[int]) -> Iterator[tuple[int, str, str]]:
    def line_at(offset: int) -> int:
        return start + sql.count("\n", 0, offset) + bisect_right(gaps, offset)

    def mask(token: re.Match[str]) -> str:
        value = token[0]
        if value.startswith('"'):
            return value
        if waived is not None and token["comment"] and _waiver(token):
            waived.add(line_at(token.start()))
        # Preserve line numbers and keep values from joining adjacent keywords.
        return re.sub(r"[^\n]", " " if token["comment"] else "?", value)

    # An escaped newline between Python fragments separates SQL tokens but adds no source line.
    clean = _SQL.sub(mask, sql.replace(r"\n", " \n") if gaps else sql)
    offset = 0
    for statement in clean.split(";"):
        aliases = {_name(match[1]) for match in _CTE.finditer(statement)}
        for match in _TABLE.finditer(statement):
            if re.match(r"\?|\s*\.", statement[match.end():]):
                continue  # A partial identifier next to a runtime expression.
            schema = _name(match["schema"] or "")
            table = _name(match["table"])
            if not schema and table in aliases:
                continue
            line = line_at(offset + match.start("table"))
            yield line, schema, table
        offset += len(statement) + 1


def references(path: str, source: str) -> tuple[list[tuple[int, str, str]], set[int]]:
    waived: set[int] = set()
    if path.endswith(".sql"):
        return list(_tables(source, 1, waived, [])), waived
    tokens = _PYTHON if path.endswith(".py") else TYPESCRIPT
    tables = []
    previous = 0
    typed = False
    while token := tokens.search(source, previous):
        prefix = source[previous:token.start()]
        previous = token.end()
        if tokens is TYPESCRIPT and token["typed"]:
            end = balanced_end(source, previous - 1, ">")
            if end is not None:
                previous = end
                typed = True
            continue
        if token["comment"]:
            if _waiver(token):
                waived.add(1 + source.count("\n", 0, token.start()))
            continue
        raw = _RAW.search(prefix) or (typed and prefix.strip() in ("", "("))
        typed = False
        if not raw:
            continue
        start = 1 + source.count("\n", 0, token.start())
        sql = token["body"].replace(r'\"', '"').replace(r"\'", "'")
        gaps: list[int] = []
        # Look ahead without consuming the comments that carry source waivers.
        while tokens is _PYTHON and (part := _ADJACENT.match(source, token.end())):
            gaps.extend([len(sql)] * source.count("\n", token.end(), part.start("body")))
            sql += part["body"].replace(r'\"', '"').replace(r"\'", "'")
            token = part
        tables.extend(_tables(sql, start, waived if "\n" in sql or gaps else None, gaps))
    return tables, waived
