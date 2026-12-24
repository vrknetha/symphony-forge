"""Ship client app skills, check shadcn/ui additions and validate services lists."""
from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any

from forge import ui_checks
from forge.workflows import repo_runtime as repo

REFUSALS = {
    "design": ("This change fails the design checks: {problems}.",
               "fix them, or add the waiver comment shown under a problem with the reason, "
               "then forge close {item}"),
    "contract": ("These new migrations can break the previous release: {problems}.",
                 "add a Contract: comment in each migration explaining why the live release "
                 "no longer reads the table or column, then forge close {item}"),
    "services": ("services.toml {problem}.",
                 "fix services.toml to match the Dockerfiles, then forge close {item}"),
    "shadcn": ("This app uses shadcn/ui only, and this change adds {problems}.",
               "use the shadcn/ui component (npx shadcn@4.21.4 add <name>) and remove the copy "
               "or the library, then forge close {item}"),
}
# Component libraries, not the primitives and utilities used by shadcn/ui itself.
LIBRARIES = frozenset({
    "@mui/material", "@mui/joy", "@chakra-ui/react", "antd", "@mantine/core",
    "@nextui-org/react", "@heroui/react", "react-bootstrap", "bootstrap",
    "semantic-ui-react", "primereact", "rsuite", "grommet", "evergreen-ui",
    "baseui", "theme-ui", "rebass", "@fluentui/react", "@fluentui/react-components",
    "@blueprintjs/core", "@headlessui/react", "daisyui", "flowbite-react",
})


def check(top: Path, cfg: dict[str, Any], base: str, files: list[str], head: str = "HEAD") -> None:
    """Refuse added UI libraries and design problems in changed client files."""
    if cfg.get("repo") != "client":
        return
    paths = repo.git("ls-tree", "-r", "--name-only", "-z", head, cwd=top).split("\0")
    tracked = set(paths) - {""}
    shadcn = any(PurePosixPath(path).name == "components.json" for path in paths)

    def libraries(ref: str) -> set[str]:
        found = set()
        for path in repo.git("ls-tree", "-r", "--name-only", "-z", ref, cwd=top).split("\0"):
            if PurePosixPath(path).name == "package.json":
                package = json.loads(repo.git("show", f"{ref}:{path}", cwd=top))
                for group in ("dependencies", "devDependencies"):
                    found.update(LIBRARIES.intersection(package.get(group, {})))
        return found

    problems = sorted(libraries(head) - libraries(base)) if shadcn else []
    if problems:
        repo.refuse(REFUSALS["shadcn"], problems="; ".join(problems),
                    item=repo.current_branch(top).partition("/")[2])
    present = [file for file in files if file in tracked]
    problems = ui_checks.problems(top, present) + ui_checks.theme(top, present)
    if problems:
        repo.refuse(REFUSALS["design"], problems="\n" + "\n".join(problems),
                    item=repo.current_branch(top).partition("/")[2])


def services(top: Path, cfg: dict[str, Any], head: str = "HEAD") -> None:
    """Check the committed list against this branch's committed Dockerfiles."""
    if cfg.get("repo") != "client":
        return
    paths = set(repo.git("ls-tree", "-r", "--name-only", "-z", head, cwd=top).split("\0")) - {""}
    if "services.toml" not in paths:
        return
    item = repo.current_branch(top).partition("/")[2]
    try:
        listed = tomllib.loads(repo.git("show", f"{head}:services.toml", cwd=top)).get("service", [])
    except tomllib.TOMLDecodeError as error:
        repo.refuse(REFUSALS["services"], problem=f"is not valid TOML: {error}", item=item)
    if not isinstance(listed, list):
        listed = []
    problems = []
    main = 0
    # ponytail: no port, health, command or subdomain checks; add one when a deploy shows the need.
    for service in listed:
        dockerfile = service.get("dockerfile") if isinstance(service, dict) else None
        if not isinstance(dockerfile, str):
            problems.append("has a service with no dockerfile")
        elif dockerfile not in paths:
            problems.append(f"names {dockerfile}, which this branch does not have")
        main += isinstance(service, dict) and service.get("expose") == "main"
    if main != 1:
        problems.append(f'has {main} services with expose = "main"; it needs exactly one')
    if problems:
        repo.refuse(REFUSALS["services"], problem="; ".join(problems), item=item)


def migrations(top: Path, cfg: dict[str, Any], base: str) -> None:
    """Hold destructive additions until their migration states the contract decision."""
    if cfg.get("repo") != "client" or repo.is_prototype(top, cfg, refs=(base, "HEAD")):
        return
    destructive_sql = re.compile(
        r"\bDROP\s+TABLE\b|\bALTER\s+TABLE\b.*?\b(?:DROP\s+COLUMN\b|"
        r"RENAME\s+(?:COLUMN\b|TO\b)|ALTER\s+(?:COLUMN\s+)?\S+\s+(?:SET\s+DATA\s+)?TYPE\b)",
        re.I | re.S)
    problems = []
    for path in repo.git("diff", "--name-only", "-z", "--no-renames", "--diff-filter=A",
                         base, "HEAD", cwd=top).split("\0"):
        file = PurePosixPath(path)
        sql = file.match("prisma/migrations/*/migration.sql")
        python = (file.suffix == ".py" and file.parent.name == "versions"
                  and file.parent.parent.name == "migrations")
        if not (sql or python):
            continue
        text = repo.git("show", f"HEAD:{path}", cwd=top)
        comment = "--" if sql else "#"
        if re.search(rf"^\s*{comment}\s*Contract:[^\S\n]*\S", text, re.M):
            continue
        statements = []
        if sql:
            uncommented = re.sub(r"--[^\n]*|/\*.*?\*/", "", text, flags=re.S)
            statements = [statement.strip() for statement in uncommented.split(";")
                          if destructive_sql.search(statement)]
        else:
            for function in ast.parse(text).body:
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)) or function.name != "upgrade":
                    continue
                for node in ast.walk(function):
                    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                            and isinstance(node.func.value, ast.Name) and node.func.value.id == "op"):
                        continue
                    source = ast.get_source_segment(text, node) or ""
                    method = node.func.attr
                    if (method in {"drop_column", "drop_table", "rename_table"}
                            or (method == "alter_column" and any(
                                keyword.arg in {"type_", "new_column_name"} for keyword in node.keywords))
                            or (method == "execute" and destructive_sql.search(source))):
                        statements.append(source)
        problems.extend(f"{path}: {' '.join(statement.split())}" for statement in statements)
    if problems:
        repo.refuse(REFUSALS["contract"], problems="; ".join(problems),
                    item=repo.current_branch(top).partition("/")[2])


def ships(top: Path, cfg: dict[str, Any]) -> dict[str, str]:
    from forge.workflows import resources

    skill = resources._synced_text(".codex/skills/app-baseline/SKILL.md",
                                   "skills/app-baseline/SKILL.md")
    database = (resources.TEMPLATES / "skills/database/SKILL.md").read_text(encoding="utf-8")
    agents = (resources.TEMPLATES / "skills/agents/SKILL.md").read_text(encoding="utf-8")
    playwright = (resources.TEMPLATES / "skills/playwright-tests/SKILL.md").read_text(encoding="utf-8")
    return {f"{host}/skills/{name}/SKILL.md": text
            for host in (".claude", ".codex")
            for name, text in (("app-baseline", skill), ("database", database), ("agents", agents),
                               ("playwright-tests", playwright))}
