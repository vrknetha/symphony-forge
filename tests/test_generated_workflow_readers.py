"""Pull request checks select readers of the generated workflow set."""
import json
import re
import sys
from pathlib import Path

import pytest

from test_board_dependency_timelines import _client
from test_close import env  # noqa: F401
from test_pytest_picker_uses_two_selection_rules import _commit

STORY = "FIX-PULL-REQUEST-CHECKS-CAN-SKIP-TESTS-THAT"


@pytest.mark.parametrize(("selection", "changed"), [
    ("related", ".github/workflows/forge.yml"),
    ("small", ".github/workflows/forge-review.yml"),
    ("small", "src/forge/prcheck.py"),
])
def test_1_workflow_changes_run_readers_of_both_generated_workflows(
        env, tmp_path, monkeypatch, selection, changed):
    _client(env.repo, env.gh, tmp_path, "new")
    repo = env.repo
    repo.git("switch", "-qc", "fix/workflow-change")
    repo.write(".factory/fixes/workflow-change.json", json.dumps({
        "kind": "fix", "branch": "fix/workflow-change", "status": "started",
        "why": "Change a workflow", "done_when": "Workflow readers run"}))
    settings = (repo.path / "forge.toml").read_text("utf-8")
    command = f'"{Path(sys.executable).as_posix()}" -m pytest tests -q'
    settings = re.sub(r"^(?:fast_test|always_test|test_select) = .*\n", "", settings, flags=re.M)
    settings = re.sub(r"^test = .*", lambda _: "test = " + json.dumps(command), settings, flags=re.M)
    repo.write("forge.toml", f'test_select = "{selection}"\n' + settings)
    readers = {
        "forge": "paths = [Path(__file__).parents[1] / '.github/workflows/forge.yml']",
        "forge_review": "paths = [Path(__file__).parents[1] / '.github/workflows/forge-review.yml']",
        "parent_glob": (
            "sibling = Path(__file__).parents[1] / '.github' / 'workflows' / 'forge-next.yml'\n"
            "    paths = list(sibling.parent.glob('*.y*ml'))"
        ),
        "cwd_glob": "paths = list(Path('.github/workflows').glob('*.yml'))",
        "dynamic_name": (
            "name = '-'.join(('forge', 'review'))\n"
            "    paths = [Path(f'.github/workflows/{name}.yml')]"
        ),
    }
    for name, read in readers.items():
        repo.write(f"tests/test_{name}.py",
                   "from pathlib import Path\n"
                   "def test_workflows_are_present():\n"
                   f"    {read}\n"
                   "    assert paths and all(path.read_text(encoding='utf-8') for path in paths)\n"
                   f"    Path({json.dumps((tmp_path / name).as_posix())}).touch()\n")
    repo.write("tests/test_unrelated.py", "def test_unrelated():\n    assert False\n")
    if changed.endswith(".py"):
        repo.write(changed, "# Workflow generator\n")
    _commit(repo, "Set up workflow readers")
    repo.git("update-ref", "refs/remotes/origin/main", repo.git("rev-parse", "HEAD"))
    path = repo.path / changed
    repo.write(changed, path.read_text("utf-8") + "\n# Change workflow\n")
    _commit(repo, "Change workflow")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    result = repo.forge("test", "--change")
    assert result.returncode == 0, result.stdout + result.stderr
    missing = [name for name in readers if not (tmp_path / name).is_file()]
    assert not missing, (missing, result.stdout, result.stderr)
