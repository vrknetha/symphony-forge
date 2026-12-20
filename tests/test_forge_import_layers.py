"""Command-level tests for the Forge import layer and cycle check."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import ROOT

STORY = "FORGE-LAYERS-1-CHECK"
SCRIPT = ROOT / "scripts" / "check_forge_imports.py"


def _write_pkg(root: Path, files: dict[str, str]) -> Path:
    pkg = root / "src" / "forge"
    for rel, text in files.items():
        path = pkg / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return pkg


def _run_check(pkg: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--check", "--root", str(pkg)],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_1_legal_lower_layer_edge_passes(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "state/core.py": "VALUE = 1\n",
        "git/__init__.py": "",
        "git/transport.py": "from forge.state.core import VALUE\n",
        "adapters/__init__.py": "",
        "adapters/host.py": "from forge.git import transport\n",
        "workflows/__init__.py": "",
        "workflows/flow.py": "def run():\n    from forge.adapters import host as h\n    return h\n",
        "templates/starter/app.py": "def broken(:\n",
    })
    result = _run_check(pkg)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Runtime Python files: 9 (8 in layers, 0 simple forwards)" in result.stdout
    assert "OK: zero import cycles" in result.stdout


def test_2_nested_upward_import_fails(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "state/core.py": "def helper(flag):\n    if flag:\n        from ..workflows import flow as f\n        return f\n",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/flow.py": "VALUE = 1\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "state/core.py:3" in result.stdout
    assert "forge.workflows.flow" in result.stdout
    assert "state -> workflows" in result.stdout


@pytest.mark.platform
def test_3_three_module_cycle_fails_with_path(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/a.py": "from forge.workflows import b\n",
        "workflows/b.py": "def step():\n    from . import c\n",
        "workflows/c.py": "from forge.workflows import a\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Cycle groups: 1" in result.stdout
    assert "forge.workflows.a -> forge.workflows.b -> forge.workflows.c -> forge.workflows.a" in result.stdout


@pytest.mark.platform
def test_4_violation_through_old_import_path_fails(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "state/core.py": "def run():\n    from forge import old_flow\n    return old_flow\n",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/flow.py": "VALUE = 1\n",
        "old_flow.py": "import sys\nfrom forge.workflows import flow\nsys.modules[__name__] = flow\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "state/core.py:2" in result.stdout
    assert "forge.workflows.flow" in result.stdout
    assert "state -> workflows" in result.stdout


def test_5_unexpected_root_implementation_fails(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "stray.py": "def compute():\n    return 42\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Unexpected root implementations: 1" in result.stdout
    assert "stray.py" in result.stdout


def test_6_old_and_canonical_imports_share_live_objects():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    code = (
        "import forge.repo as old_repo, forge.git.settings as settings, "
        "forge.state.settings as state_settings, forge.git.transport as transport, "
        "forge.board as old_board, forge.workflows.board as canon_board, "
        "forge.codex as old_codex, forge.workflows.codex as canon_codex, "
        "forge.function_map as old_map, forge.state as canon_state; "
        "assert old_board is canon_board; "
        "assert old_codex is canon_codex; "
        "assert old_map is canon_state; "
        "assert old_repo.config is settings.config; "
        "assert old_repo.git is transport.git; "
        "assert old_repo.KEYS is state_settings.KEYS; "
        "print('identity ok')"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "identity ok"


def test_7_real_tree_has_no_import_violations():
    result = _run_check(ROOT / "src" / "forge")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Canonical mutual import pairs: 0" in result.stdout
    assert "Upward layer violations: 0" in result.stdout
    assert "Cycle groups: 0" in result.stdout
    assert "Unexpected root implementations: 0" in result.stdout
    assert "Missing symbol references: 0" in result.stdout
    assert "OK: zero import cycles" in result.stdout


def test_8_qualified_access_through_compatibility_wrapper_fails(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "state/values.py": "VALUE = 1\n",
        "state/core.py": "import forge.repo\n\ndef run():\n    return forge.repo.git()\n",
        "git/__init__.py": "",
        "git/transport.py": "def git():\n    return 1\n",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "repo.py": (
            "from forge.state.values import VALUE\n"
            "from forge.git.transport import git\n"
        ),
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "state/core.py:4" in result.stdout
    assert "forge.git.transport" in result.stdout
    assert "state -> git" in result.stdout


def test_9_aliased_and_relative_dynamic_imports_fail(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "state/core.py": (
            "def load_alias():\n"
            "    from importlib import import_module as load\n"
            "    return load('forge.workflows.flow')\n"
            "\n"
            "def load_relative():\n"
            "    import importlib\n"
            "    return importlib.import_module('..workflows.other', __package__)\n"
            "\n"
            "def load_module_alias():\n"
            "    import importlib as il\n"
            "    return il.import_module('..git.helper', package=__package__)\n"
        ),
        "git/__init__.py": "",
        "git/helper.py": "VALUE = 1\n",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/flow.py": "VALUE = 1\n",
        "workflows/other.py": "VALUE = 2\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Upward layer violations: 3" in result.stdout
    assert "state/core.py:3" in result.stdout
    assert "forge.workflows.flow" in result.stdout
    assert "state/core.py:7" in result.stdout
    assert "forge.workflows.other" in result.stdout
    assert "state/core.py:11" in result.stdout
    assert "forge.git.helper" in result.stdout
    assert "state -> git" in result.stdout


@pytest.mark.platform
def test_10_bootstrap_cli_cycle_fails_with_path(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "cli.py": 'ROUTES = {"flow": "flow"}\n',
        "state/__init__.py": "",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/flow.py": "def run():\n    from forge import cli\n    return cli\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Cycle groups: 1" in result.stdout
    assert "forge.cli -> forge.workflows.flow -> forge.cli" in result.stdout


@pytest.mark.platform
def test_11_compatibility_wrapper_cycle_fails_with_path(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "repo.py": (
            "from forge.git.transport import git\n"
            "def run():\n"
            "    from forge.workflows import flow\n"
            "    return flow\n"
        ),
        "state/__init__.py": "",
        "git/__init__.py": "",
        "git/transport.py": "def git():\n    return 1\n",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/flow.py": "from forge.repo import git\n",
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Cycle groups: 1" in result.stdout
    assert "forge.repo -> forge.workflows.flow -> forge.repo" in result.stdout


def test_12_missing_or_empty_package_root_fails(tmp_path):
    missing = _run_check(tmp_path / "does-not-exist")
    assert missing.returncode != 0
    assert "OK: zero import cycles" not in missing.stdout
    assert "does not exist" in missing.stdout

    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    empty = _run_check(empty_dir)
    assert empty.returncode != 0
    assert "OK: zero import cycles" not in empty.stdout
    assert "no runtime Python files" in empty.stdout


def test_13_missing_from_import_fails(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "state/a.py": "def present():\n    return 1\n",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/caller.py": (
            "from forge.state.a import missing_fn\n"
            "from forge.state.deleted import load\n"
            "import forge.state.gone\n"
        ),
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Missing symbol references: 3" in result.stdout
    assert "workflows/caller.py:1" in result.stdout
    assert "forge.workflows.caller" in result.stdout
    assert "missing_fn" in result.stdout
    assert "workflows/caller.py:2" in result.stdout
    assert "forge.state.deleted" in result.stdout
    assert "workflows/caller.py:3" in result.stdout
    assert "forge.state.gone" in result.stdout


def test_14_missing_module_attribute_fails(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "git/__init__.py": "",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/resources.py": "LIMITED = True\n",
        "workflows/autoreview.py": "RULES = ()\n",
        "workflows/reexports.py": "from forge.workflows import resources\n",
        "old_resources.py": "import sys\nfrom forge.workflows import resources\nsys.modules[__name__] = resources\n",
        "workflows/caller.py": (
            "from forge.workflows import resources as sync\n"
            "from forge import old_resources\n"
            "from forge.workflows import reexports\n"
            "from forge.workflows.reexports import resources as re_sync\n"
            "\n"
            "FLAG = sync.FULL_ACCESS\n"
            "OTHER = old_resources.NO_SUCH_FLAG\n"
            "RE_FLAG = re_sync.FULL_ACCESS\n"
            "CHAIN_FLAG = reexports.resources.FULL_ACCESS\n"
            "LAMBDA_DEF = lambda x=sync.MISSING_DEFAULT: x\n"
            "\n"
            "def typed(x: sync.MISSING_ARG) -> sync.MISSING_RET:\n"
            "    try:\n"
            "        from forge.workflows import autoreview\n"
            "        return autoreview.STANDARDS\n"
            "    except sync.MISSING_ERR:\n"
            "        return None\n"
            "\n"
            "def rebound():\n"
            "    from forge.workflows import resources\n"
            "    resources = resources.load_missing()\n"
            "    return resources.not_a_module_attr\n"
        ),
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Missing symbol references: 10" in result.stdout
    for line, token in (
        (6, "FULL_ACCESS"),
        (7, "NO_SUCH_FLAG"),
        (8, "re_sync.FULL_ACCESS"),
        (9, "reexports.resources.FULL_ACCESS"),
        (10, "MISSING_DEFAULT"),
        (12, "MISSING_ARG"),
        (12, "MISSING_RET"),
        (15, "STANDARDS"),
        (16, "MISSING_ERR"),
        (21, "load_missing"),
    ):
        assert f"workflows/caller.py:{line}" in result.stdout, result.stdout
        assert token in result.stdout, result.stdout
    assert "not_a_module_attr" not in result.stdout


@pytest.mark.platform
def test_15_dynamic_hooks_and_shadowing_precision(tmp_path):
    pkg = _write_pkg(tmp_path, {
        "__init__.py": "",
        "state/__init__.py": "",
        "git/__init__.py": "",
        "git/github.py": "API = 'ok'\n",
        "adapters/__init__.py": "",
        "workflows/__init__.py": "",
        "workflows/resources.py": "VALUE = 1\n",
        "workflows/reexports.py": (
            "from typing import TYPE_CHECKING\n"
            "from forge.workflows.resources import VALUE\n"
            "ANNOTATED_ONLY: int\n"
            "if TYPE_CHECKING:\n"
            "    from forge.workflows.resources import VALUE as TYPE_ONLY\n"
        ),
        "workflows/repo_runtime.py": (
            "_DYNAMIC = frozenset({'_command_cache'})\n"
            "def __getattr__(name):\n"
            "    if name == 'resume_pin':\n"
            "        return 1\n"
            "    elif name in _DYNAMIC:\n"
            "        return {}\n"
            "    else:\n"
            "        raise AttributeError(name)\n"
        ),
        "workflows/machine.py": (
            "import sys, types\n"
            "PRESENT = 1\n"
            "class _MachineModule(types.ModuleType):\n"
            "    def __setattr__(self, name, value):\n"
            "        super().__setattr__(name, value)\n"
            "sys.modules[__name__].__class__ = _MachineModule\n"
        ),
        "github.py": (
            "import sys\n"
            "from types import ModuleType\n"
            "from forge.git import github as _canonical\n"
            "class _GithubCompat(ModuleType):\n"
            "    def __getattr__(self, name):\n"
            "        return getattr(_canonical, name)\n"
            "sys.modules[__name__].__class__ = _GithubCompat\n"
        ),
        "workflows/caller.py": (
            "from forge import github\n"
            "from forge.workflows import machine, reexports, repo_runtime as repo, resources as sync\n"
            "from forge import workflows\n"
            "\n"
            "OK_DYN = repo.resume_pin\n"
            "OK_SET = repo._command_cache\n"
            "OK_CANON = github.API\n"
            "OK_REEXPORT = reexports.VALUE\n"
            "OK_SUBMOD = workflows.resources\n"
            "BAD_REPO = repo.confg\n"
            "BAD_MACHINE = machine.MISSING\n"
            "BAD_GITHUB = github.MISSING_API\n"
            "BAD_ANN = reexports.ANNOTATED_ONLY\n"
            "BAD_TYPE = reexports.TYPE_ONLY\n"
            "\n"
            "def shadowed():\n"
            "    sync = object()\n"
            "    return sync.FULL_ACCESS\n"
        ),
    })
    result = _run_check(pkg)
    assert result.returncode != 0
    assert "Missing symbol references: 5" in result.stdout
    for line, token in (
        (10, "confg"),
        (11, "MISSING"),
        (12, "MISSING_API"),
        (13, "ANNOTATED_ONLY"),
        (14, "TYPE_ONLY"),
    ):
        assert f"workflows/caller.py:{line}" in result.stdout, result.stdout
        assert token in result.stdout, result.stdout
    assert "FULL_ACCESS" not in result.stdout
    assert "resume_pin" not in result.stdout
    assert "_command_cache" not in result.stdout
    assert "reexports.VALUE" not in result.stdout
    assert "workflows.resources" not in result.stdout
