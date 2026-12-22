"""The remaining commands keep their CLI contract when their owners declare them."""
import ast
from pathlib import Path

import pytest

from test_split_commands import commands_keep_their_help_and_register_a_new_owner

STORY = "FORGE-SPLIT-1"
SOURCE = Path(__file__).resolve().parents[1] / "src" / "forge"

OWNERS = {
    "ask": {"ask"},
    "approval": {"hook approval", "story approve"},
    "close": {"close"},
    "deny": {"hook deny"},
    "githooks": {"hook pre-commit", "hook pre-push"},
    "merge": {"merge"},
    "native": {"handback"},
    "payback": {"spec payback"},
    "planrun": {"read"},
    "prcheck": {"hook pr-check"},
    "records": {"spec save", "spec confirm", "spec measure", "decision new",
                "decision accept", "roadmap add", "roadmap retire"},
    "story": {"story new", "story done"},
    "task": {"assign", "task start", "fix start", "fix drop", "fix allow-large", "fix amend"},
    "withdraw": {"task withdraw"},
    "worker": {"work"},
}


def _assignments(module):
    moved = SOURCE / "workflows" / f"{module}.py"
    path = moved if moved.is_file() else SOURCE / f"{module}.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {target.id: node.value for node in tree.body if isinstance(node, ast.Assign)
            for target in node.targets if isinstance(target, ast.Name)}


@pytest.mark.platform
def test_2_remaining_commands_are_owned_and_keep_their_help(repo, tmp_path, monkeypatch):
    assert "TABLE" not in _assignments("cli")
    for module, words in OWNERS.items():
        declarations = _assignments(module)["COMMANDS"]
        actual = {next(value.value for key, value in zip(item.keys, item.values)
                       if key.value == "words") for item in declarations.elts}
        assert actual == words
        for command in words:
            result = repo.forge(*command.split(), "--help")
            assert result.returncode == 0, (command, result.stderr)
            assert result.stdout.startswith(f"usage: forge {command} ")
    # The old command had its own help and handler. It now gets the normal parser error.
    retired = repo.forge("migrate")
    assert retired.returncode != 0
    assert "invalid choice: 'migrate'" in retired.stderr
    # The existing golden help and new-module checks remain the criterion's CLI proof.
    commands_keep_their_help_and_register_a_new_owner(repo, tmp_path, monkeypatch)
