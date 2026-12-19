"""Close catches worker guide edits before review or publication."""
import ast
import shutil
import sys

import pytest

from conftest import ROOT, FORGE_SHIM
from test_close import env  # noqa: F401
from test_ci_waits_for_busy_runners import _client

STORY = "sync-before-close"


@pytest.mark.parametrize("history", ["source", "pre-move-source", "new"])
def test_1_close_stops_stale_branch_guides(env, history):
    # Audit: a worker forgets sync after a template edit. Sync delivery and merge
    # coverage do not close worker template edits. Real commands need no new seam.
    repo = env.repo
    if history == "new":
        # Init or a text fixture from the earlier release supplies the client.
        # With no Forge source in the client, close must use the installed package.
        _client(env, history, "ubuntu-latest")
        expected = (repo.path / ".codex/skills/forge/SKILL.md").read_text("utf-8")
        item, where = env.start_fix()
        env.commit(where, ".codex/skills/forge/SKILL.md", "An earlier guide.\n")
    else:
        item, where, expected = _source(env, pre_move=history == "pre-move-source")

    closed = env.close(item)  # The coordinator stays in the main checkout.

    assert closed.returncode == 1, closed.stdout + closed.stderr
    sync_cmd = "uv run --frozen forge sync" if history != "new" else "forge sync"
    assert closed.stderr.endswith(
        f"Next: in {where.as_posix()}, run {sync_cmd}, then commit the generated guides and run close again.\n")
    assert not env.review_calls()
    assert not env.gh_calls("pr", "checks")
    synced = repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".claude", ".codex"):
        assert (where / host / "skills/forge/SKILL.md").read_text("utf-8") == expected


@pytest.mark.parametrize("history", ["new"])
def test_2_close_keeps_unrelated_work_moving_with_inherited_guides(env, history):
    # Audit: inherited drift must not block unrelated work. The positive cases
    # above change guides or their source on the branch; this case changes neither.
    # Real close owns the decision, with the existing client setup and no new seam.
    _client(env, history, "ubuntu-latest")
    guide = ".codex/skills/forge/SKILL.md"
    env.commit(env.repo.path, guide, "An inherited guide.\n")
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix()

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    assert len(env.review_calls()) == 1
    assert (where / guide).read_text("utf-8") == "An inherited guide.\n"


def _shim_declarations(shim_text: str) -> str:
    tree = ast.parse(shim_text)
    lines = shim_text.splitlines(keepends=True)
    kept = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in ("COMMANDS", "GROUP_HELP")
            for target in node.targets
        ):
            kept.append("".join(lines[node.lineno - 1:node.end_lineno]).rstrip("\n"))
    return "\n\n".join(kept)


def _format_import_from(module: str, names: list[ast.alias], indent: str) -> str:
    parts = [f"{alias.name} as {alias.asname}" if alias.asname else alias.name for alias in names]
    single = f"{indent}from {module} import {', '.join(parts)}"
    if len(parts) == 1 or len(single) <= 100:
        return single
    body = ",\n".join(f"{indent}    {part}" for part in parts)
    return f"{indent}from {module} import (\n{body},\n{indent})"


def _rewrite_workflow_imports(text: str, moved: set[str], *, was_moved: bool) -> str:
    tree = ast.parse(text)
    lines = text.splitlines(keepends=True)
    edits: list[tuple[int, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.end_lineno is None:
            continue
        indent = lines[node.lineno - 1][:node.col_offset]
        replacement = None
        if node.level == 0 and node.module == "forge.workflows":
            to_root = [alias for alias in node.names if alias.name in moved]
            stay = [alias for alias in node.names if alias.name not in moved]
            if to_root:
                stmts = [_format_import_from("forge", to_root, indent)]
                if stay:
                    stmts.append(_format_import_from("forge.workflows", stay, indent))
                replacement = "\n".join(stmts)
        elif node.level == 0 and node.module and node.module.startswith("forge.workflows."):
            sub = node.module.removeprefix("forge.workflows.").split(".", 1)[0]
            if sub in moved:
                replacement = _format_import_from(
                    "forge." + node.module.removeprefix("forge.workflows."), node.names, indent)
        elif was_moved and node.level == 1 and node.module is None:
            to_root = [alias for alias in node.names if alias.name in moved]
            stay = [alias for alias in node.names if alias.name not in moved]
            if stay:
                stmts = [_format_import_from("forge", to_root, indent)] if to_root else []
                stmts.append(_format_import_from("forge.workflows", stay, indent))
                replacement = "\n".join(stmts)
        elif was_moved and node.level == 1 and node.module:
            sub = node.module.split(".", 1)[0]
            target = "forge" if sub in moved else "forge.workflows"
            replacement = _format_import_from(f"{target}.{node.module}", node.names, indent)
        if replacement is not None:
            edits.append((node.lineno - 1, node.end_lineno, replacement + "\n"))
    if not edits:
        return text
    for start, end, repl in sorted(edits, reverse=True):
        lines[start:end] = [repl]
    return "".join(lines)


def _make_pre_move_source(repo):
    """Simulate a source checkout created before shimmed modules moved to workflows/."""
    src = repo.path / "src/forge"
    workflows = src / "workflows"
    moved: set[str] = set()
    for path in sorted(workflows.glob("*.py")):
        if path.name == "__init__.py":
            continue
        shim = src / path.name
        if not shim.is_file():
            continue
        shim_text = shim.read_text(encoding="utf-8")
        if f'"""Compatibility path for forge.workflows.{path.stem}."""' not in shim_text:
            continue
        moved.add(path.stem)
        restored = path.read_text(encoding="utf-8")
        declarations = _shim_declarations(shim_text)
        if declarations:
            restored = restored.rstrip("\n") + "\n\n" + declarations + "\n"
        shim.write_text(restored, encoding="utf-8")
        path.unlink()

    templates = src / "templates"
    for path in sorted(src.rglob("*.py")):
        if path.is_relative_to(templates):
            continue
        text = path.read_text(encoding="utf-8")
        was_moved = path.parent == src and path.stem in moved
        updated = _rewrite_workflow_imports(text, moved, was_moved=was_moved)
        if updated != text:
            path.write_text(updated, encoding="utf-8")


def _source(env, *, pre_move=False):
    repo = env.repo
    repo.git("checkout", "-q", "-b", "fix/setup-guides")
    shutil.copytree(ROOT / "src/forge", repo.path / "src/forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    if pre_move:
        _make_pre_move_source(repo)
    repo.write("forge.toml", (repo.path / "forge.toml").read_text("utf-8") + 'repo = "forge-source"\n')
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    hooks = env.tmp / "fixture-hooks"
    hooks.mkdir()
    repo.git("config", "core.hooksPath", hooks.as_posix())
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Keep generated guides")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/setup-guides")
    repo.git("push", "-q", "origin", "main")
    rel = "src/forge/templates/skill.md"
    template = (repo.path / rel).read_text("utf-8")
    expected = template + "\nWorker guide instruction.\n"
    # The synced guide is the template plus the release's open known issues.
    guide = (repo.path / ".codex/skills/forge/SKILL.md").read_text("utf-8")
    item, where = env.start_fix({rel: expected, ".codex/skills/forge/SKILL.md": "An earlier guide.\n"})
    if not pre_move:
        (repo.bin / "forge").write_text(
            FORGE_SHIM.format(python=sys.executable, src=str(where / "src")), encoding="utf-8")
    return item, where, guide
