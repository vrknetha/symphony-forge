"""Template paths and substitutions shared by the feature generators."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

TEMPLATES = Path(__file__).parents[1] / "templates"
STARTER = TEMPLATES / "starter"
STARTER_PYTHON = TEMPLATES / "starter-python"


def _marker(name: str = r"[\w-]+") -> re.Pattern[str]:
    return re.compile(
        rf"(?P<indent>^[ \t]*)(?P<comment>//|#) forge:feature:(?P<name>{name}):start\n"
        r".*?^[ \t]*(?P=comment) forge:feature:(?P=name):end\n?",
        re.M | re.S,
    )


MARKER = _marker()


def _replace(text: str, name: str, body: str, *, source: str = "projects starter") -> str:
    matches = list(_marker(re.escape(name)).finditer(text))
    if len(matches) != 1:
        raise ValueError(f"The {source} needs one {name} feature marker.")
    match = matches[0]
    indent = match.group("indent")
    body = "\n".join(indent + line if line else "" for line in body.rstrip("\n").splitlines())
    return text[:match.start()] + body + "\n" + text[match.end():]


def _feature_mcp(text: str, include: bool) -> str:
    """Keep tools and retry keys only when the app has their shared core helpers."""
    matches = [match for match in MARKER.finditer(text) if match.group("name") in {"mcp", "mcp-cases", "retry-key"}]
    for match in reversed(matches):
        lines = match.group(0).splitlines(keepends=True)
        replacement = "".join(lines[1:-1]) if include else ""
        text = text[:match.start()] + replacement + text[match.end():]
    return text


def _words(value: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value).replace("-", " ")


def _snake(value: str) -> str:
    return _words(value).replace(" ", "_").lower()


def _label(value: str) -> str:
    return _words(value).title()


def _column(field: dict[str, Any]) -> str:
    return field.get("column", field["name"] + "Id" if field["kind"] == "link" else field["name"])


def _sample_values(
    kind_name: str, options: list[str], kind: dict[str, Any]
) -> tuple[Any, Any]:
    if kind_name != "status":
        return kind["sample"], kind["changed"]
    sample = kind["sample"] if kind["sample"] in options else options[0]
    changed = kind["changed"]
    if changed not in options or changed == sample:
        changed = next((option for option in options if option != sample), sample)
    return sample, changed


def _pascal(value: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in _snake(value).split("_"))


def _python_words(value: str) -> str:
    return _snake(value).replace("_", " ").capitalize()


def _literal(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _replace_mark(text: str, name: str, body: str) -> str:
    return _replace(text, name, body, source="Python projects starter")


def _remove_marks(text: str) -> str:
    return re.sub(r"^[ \t]*# forge:feature:[\w-]+:(?:start|end)\n", "", text, flags=re.M)


def _python_rename(text: str, one: str, plural: str) -> str:
    module, singular = _snake(plural), _snake(one)
    names = {
        "PROJECT_CSV_COLUMNS": module.upper() + "_CSV_COLUMNS",
        "PROJECTS": module.upper(),
        "PROJECT": singular.upper(),
        "Projects": _pascal(plural),
        "Project": _pascal(one),
        "projects": module,
        "project": singular,
    }
    text = re.sub(
        r"PROJECT_CSV_COLUMNS|PROJECTS?|Projects?|projects?", lambda match: names[match[0]], text
    )
    text = text.replace(f'"/api/v1/{module}', f'"/api/v1/{plural}')
    text = text.replace(f'"{module}.csv"', f'"{plural}.csv"')
    text = text.replace(
        f'"List your organisation’s {module}."',
        f'"List your organisation’s {_python_words(plural).lower()}."',
    )
    return text


def _pydantic_type(field: dict[str, Any], definitions: dict[str, Any]) -> str:
    if field["kind"] == "status":
        return "Literal[" + ", ".join(_literal(value) for value in field["options"]) + "]"
    return definitions[field["kind"]]["pydantic"]


def _field_attr(field: dict[str, Any]) -> str:
    return _snake(field["column"])
