"""Task dependencies and file ownership in story plans."""
import re
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from forge import repo


def check(tasks: list[dict[str, Any]]) -> None:
    from forge.task import _overlap

    by_id = {task["id"]: task for task in tasks}

    def waits(task: str, other: str) -> bool:
        return any(after == other or (after in by_id and waits(after, other))
                   for after in by_id[task]["after"])

    for index, first in enumerate(tasks):
        for second in tasks[index + 1:]:
            if waits(first["id"], second["id"]) or waits(second["id"], first["id"]):
                continue
            for left in first["scope"]:
                for right in second["scope"]:
                    if _overlap(left, right):
                        repo.refuse((
                            f"Tasks {first['id']} and {second['id']} can change the same file "
                            f"({left}, {right}).",
                            "name separate files in Scope, add an After link, "
                            "or put the shared file in a first task that both wait for."))


def say(text: str, top: Path) -> None:
    """Print one advice line per file that three or more parts of this plan list by its exact path.
    It reads only this plan's own Scope cells and never fails or refuses: other stories are not
    looked at, and a problem anywhere means no note."""
    try:
        from forge.story import parse
        from forge.task import COORDINATOR_GUIDES
        tasks = parse(text)["tasks"]  # no checkout given, so After entries of other stories are not resolved
        scopes = {task["id"]: list(dict.fromkeys(re.split(r"[`\s]", entry)[0] for entry in task["scope"]))
                  for task in tasks}  # the cut drops a trailing "(note)"
        every = {path for paths in scopes.values() for path in paths}
        owners: dict[str, list[str]] = {}
        for task, paths in scopes.items():
            for path in paths:
                if path in COORDINATOR_GUIDES:
                    continue
                # A file by its exact path. A folder is a "/" ending, an existing directory, or a path
                # that another entry lists files under (the overlap check's prefix rule). Test paths never count.
                if (not re.search(r"[*?[]|/$", path) and not {"tests", "test", "__tests__", "spec"} & set(path.split("/"))
                        and not (top / path).is_dir() and not any(other.startswith(path + "/") for other in every)):
                    owners.setdefault(path, []).append(task)
        lines = [f"Shared file: {len(ids)} parts of this plan list {path} in their Scope ({', '.join(ids)}). "
                 "Forge builds them one after another. If a script can make this file and nobody needs it stored in the repo, "
                 "make it at build time and take it out of every Scope. If the repo keeps it on purpose, "
                 "put its change in one first part that the other parts wait for."
                 for path, ids in owners.items() if len(ids) >= 3]
    except Exception:  # ponytail: this is advice, so whatever goes wrong means no note
        return
    for line in lines:
        print(line)


def after_ids(part: str, cell: str, key: str | None) -> list[str]:
    from forge.task import cell_list

    deps = cell_list(cell)
    if any(not re.fullmatch(r"[A-Z0-9][A-Z0-9-]*(?:/[A-Z0-9][A-Z0-9-]*)?", dep) for dep in deps):
        raise ValueError(f"Tasks row {part}: the After cell {cell!r} must list part IDs or use 'none'")
    # A reference to this story's own part also counts when checking for cycles.
    return [dep.split("/", 1)[1] if key and dep.startswith(f"{key}/") else dep for dep in deps]


def story_parts(key: str, text: str) -> list[str]:
    from forge.story import parse

    return [row["id"] for row in parse(text, key=key)["tasks"]] if text else []


def after_parts(top: Path, key: str, row: dict[str, str], local: Collection[str] | None = None,
                history: dict[str, Any] | None = None) -> list[str]:
    """Resolve whole stories for queue readers that work from raw plan rows."""
    from forge import story, task

    after = task.cell_list(row.get("After", ""))
    if local is None and any("/" not in dep for dep in after):
        local = task.rows(task.sections(story._plan(top, key, history=history)))
    parts = []
    for dep in after:
        if "/" in dep or dep in (local or ()):
            parts.append(dep)
            continue
        try:
            names = story_parts(dep, story._plan(top, dep, history=history))
        except (ValueError, OSError, repo.Refused):
            names = []
        # Keep the unresolved dependency in the queue until the plan can be read.
        parts.extend([f"{dep}/{name}" for name in names] or [dep])
    return parts


def validate_after(tasks: dict[str, dict[str, Any]], load: Callable[[str], str] | None,
                   warn: Callable[[str], None] | None) -> None:
    plans: dict[str, list[str]] = {}
    for part, task in tasks.items():
        resolved = []
        for dep in task["after"]:
            key, slash, name = dep.partition("/")
            if dep in tasks or load is None:
                resolved.append(dep)
                continue
            try:
                if key not in plans:
                    plans[key] = story_parts(key, load(key))
                names = plans[key]
            except (ValueError, OSError, repo.Refused) as exc:
                problem = f"Tasks row {part}: Forge could not read After dependency {dep} in plans/{key}.md ({exc})"
                if warn is None:
                    raise ValueError(problem) from exc
                warn(problem)
                resolved.append(dep)
                continue
            if slash and name not in names:
                raise ValueError(f"Tasks row {part}: After {dep} is not a task in the plan of {key}")
            if not names:
                raise ValueError(f"Tasks row {part}: After {dep} is not a task in this table")
            resolved.extend([dep] if slash else [f"{key}/{name}" for name in names])
        task["after"] = resolved
    _no_cycle(tasks)


def _no_cycle(tasks: dict[str, dict[str, Any]]) -> None:
    checked: set[str] = set()

    def visit(task: str, path: list[str]) -> None:
        if task in path:
            loop = " -> ".join(path[path.index(task):] + [task])
            raise ValueError(f"Tasks row {task}: its After list makes a cycle ({loop})")
        if task not in checked:
            for after in tasks[task]["after"]:
                # ponytail: a cycle across stories isn't caught; its tasks just wait in forge next
                if after in tasks:
                    visit(after, path + [task])
            checked.add(task)

    for task in tasks:
        visit(task, [])
