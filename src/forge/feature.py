"""Copy a named feature from the installed starter, then wire its API into the app."""
from __future__ import annotations

import re
from pathlib import Path
from typing import NoReturn

from forge import companion, repo

COMMANDS = [{"words": "task feature", "help": "Build a feature from the starter.",
             "args": [(["plural"], {}), (["--one"], {"required": True}),
                      (["--field"], {"action": "append", "required": True})],
             "run": "build", "changes_state": True, "position": 105,
             "listing": "| `forge task feature <plural> --one <singular> --field '<name>:<kind>'` | Builds a feature from the starter |"}]

RESERVED = {"id", "organisationId", "createdAtUtc", "updatedAtUtc", "createdByAccountId",
            "modifiedByAccountId", "deletedAtUtc", "deletedByAccountId", "createdByEmail",
            "modifiedByEmail", "deletedByEmail", "organisation", "createdByAccount",
            "modifiedByAccount", "deletedByAccount", "search", "deleted", "limit",
            "sortBy", "sortOrder", "after", "before"}
KEYWORDS = set("break case catch class const continue debugger default delete do else enum export extends false finally for function if import in instanceof new null return super switch this throw true try typeof var void while with yield let static await implements interface package private protected public".split())


def _refuse(message: str, next_step: str = "correct the feature line and run it again.") -> NoReturn:
    raise repo.Refused(message, next_step)


def _fields(values: list[str], root: Path, kinds: dict) -> list[dict]:
    fields = []
    columns = set()
    for value in values:
        match = re.fullmatch(r"([a-z][A-Za-z0-9]*)(\?)?:([a-z-]+)(?:\(([^()]*)\))?", value)
        if not match:
            _refuse(f"The field {value!r} needs a camelCase name and a kind.")
        name, optional, kind, detail = match.groups()
        column = name + "Id" if kind == "link" else name
        if column in RESERVED or name in RESERVED:
            _refuse(f"The field name {name!r} is reserved for the feature.")
        if column in columns:
            _refuse(f"The field name {column!r} occurs twice.")
        if kind not in kinds or kind == "table":
            _refuse(f"The field {name!r} has an unknown kind {kind!r}.")
        if (kind in ("status", "link")) != (detail is not None):
            _refuse(f"The field {name!r} needs {kind}(...) only for a status list or link.")
        options = detail.split("|") if kind == "status" else []
        if kind == "status" and (not all(re.fullmatch(r"[a-z][a-z0-9-]*", option) for option in options)
                                 or len(set(options)) != len(options)):
            _refuse(f"The status field {name!r} needs distinct lower-case options separated by |.")
        if kind == "link":
            if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", detail):
                _refuse(f"The link field {name!r} needs a feature name.")
            contract = root / f"libs/{detail}/contracts/src/index.ts"
            token = detail.replace("-", "_").upper() + "_API"
            contract_text = contract.read_text(encoding="utf-8") if contract.is_file() else ""
            entry = root / f"apps/api/app/{detail.replace('-', '_')}/__init__.py"
            public_python = contract.is_file() and entry.is_file() and "Service" in entry.read_text(encoding="utf-8")
            if not (public_python if (root / "apps/api/app/main.py").is_file() else
                    token in contract_text and re.search(r"\bget\s*\(", contract_text)):
                _refuse(f"The linked feature {detail!r} is missing its public API.",
                        "build the linked feature first, then run this line again.")
        columns.add(column)
        fields.append({"name": name, "column": column, "kind": kind, "optional": bool(optional),
                       "options": options, "target": detail if kind == "link" else None})
    if not any(field["kind"] == "text" and not field["optional"] for field in fields):
        _refuse("A feature needs a text field that is required for its name.",
                "add --field 'name:text' and run the line again.")
    return fields


def build(args) -> int:
    root = repo.root()
    plural, one = args.plural, args.one
    for name in (plural, one):
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name):
            _refuse("Feature names need lower-case words separated by hyphens.")
    if one in KEYWORDS:
        _refuse(f"The singular name {one!r} is a reserved TypeScript word.", "choose another singular name.")
    if (root / "libs" / plural).exists():
        _refuse(f"The feature folder libs/{plural} already exists.", "choose a new feature name.")
    return companion.load("starters").build(args, root)
