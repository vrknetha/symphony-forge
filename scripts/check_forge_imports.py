"""Report static imports among the top-level Forge modules in a Git revision."""

import argparse
import ast
import io
import subprocess
import tarfile
from pathlib import PurePosixPath


PACKAGE = PurePosixPath("src/forge")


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", metavar="REVISION", required=True, help="Git revision to report")
    args = parser.parse_args()
    revision = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", f"{args.report}^{{commit}}"], text=True
    ).strip()
    report(revision)


if __name__ == "__main__":
    main()
