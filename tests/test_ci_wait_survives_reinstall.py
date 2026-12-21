"""Active CI waits complete without a mid-flight lazy import of forge.citime."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from test_ci_time_report import _at, _check, _graphql, _pull
from test_close import env, run  # noqa: F401  # pytest registers env fixture
from test_fix_agent_runs_wait_in_line import _until
from test_lanes_agents import finish, start

STORY = "FIX-SRC-FORGE-CHECKS-PY-PERFORMS-A-LAZY-IMPO"
ROOT = Path(__file__).resolve().parents[1]

# Remove citime.py from the isolated package immediately after forge.checks loads,
# before close() or checks.wait() starts, modeling a reinstall before the first CI poll.
DROP_CITIME_AFTER_CHECKS = """\
import importlib, importlib.machinery, pathlib, shutil
_pkg = pathlib.Path({pkg})
class _DropCitimeAfterChecks:
    def find_spec(self, fullname, path, target=None):
        if fullname != "forge.checks":
            return None
        sys.meta_path.remove(self)
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is None or spec.loader is None:
            return spec
        orig = spec.loader.exec_module
        def exec_module(module):
            orig(module)
            (_pkg / "forge" / "citime.py").unlink()
            for pyc in (_pkg / "forge").glob("**/citime*.pyc"):
                pyc.unlink()
            shutil.rmtree(_pkg / "forge" / "__pycache__", ignore_errors=True)
            importlib.invalidate_caches()
        spec.loader.exec_module = exec_module
        return spec
sys.meta_path.insert(0, _DropCitimeAfterChecks())
"""


@pytest.mark.platform
def test_1_ci_wait_completes_without_lazy_citime_import(env, tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_CHECKS_WAIT", "60")
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.1")
    item, where = env.start_fix()
    env.checks([run("tests", None, "in_progress"), run("forge-pr-check")])
    _graphql(env, [_pull(7, [_check("tests", _at(), _at(2))])])

    pkg = tmp_path / "pkg"
    shutil.copytree(ROOT / "src" / "forge", pkg / "forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    packaged_audit = pkg / "forge" / "templates" / "skills" / "test-audit" / "SKILL.md"
    packaged_audit.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / ".codex" / "skills" / "test-audit" / "SKILL.md", packaged_audit)
    shim = (env.repo.bin / "forge").read_text(encoding="utf-8")
    target = f"sys.path.insert(0, {str(ROOT / 'src')!r})"
    assert target in shim
    pkg_literal = json.dumps(pkg.as_posix())
    launcher = tmp_path / "forge-installed"
    launcher.write_text(
        shim.replace(
            target,
            f"sys.path.insert(0, {pkg_literal})\n" + DROP_CITIME_AFTER_CHECKS.format(pkg=pkg_literal),
            1,
        ),
        encoding="utf-8",
    )

    closing, output = start(where, tmp_path / "close", env.repo, "close", item, launcher=launcher)
    try:
        _until(lambda: closing.poll() is not None or "Waiting:" in output.read_text("utf-8"),
               "the active CI check wait")
        assert closing.poll() is None, output.read_text("utf-8")
        assert not (pkg / "forge" / "citime.py").exists()
        assert not list((pkg / "forge").glob("**/citime*.pyc"))

        env.checks([run("tests"), run("forge-pr-check")])
        code = closing.wait(timeout=60)
        text = output.read_text("utf-8")
        assert code == 0, text
        assert "Ready:" in text, text
        assert "CI: 2 min" in text, text
    finally:
        env.checks([run("tests"), run("forge-pr-check")])
        finish(env.repo, [closing])
