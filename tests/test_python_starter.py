"""The Python starter starts through Forge and keeps the API and web app aligned.

Python dependency contracts: src/forge/templates/starter-python/apps/api/pyproject.toml
and src/forge/templates/starter-python/apps/api/uv.lock.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

from installed_release import uv_no_index_config
from test_setup import _fresh_client
from test_defaults_formats import PYTHON_CSV_API_CASES
from test_defaults_organisations import PYTHON_ORGANISATION_API_CASES
from test_starter_tree import (
    BROWSER_FLOWS,
    PYTHON_REACT_PATHS,
    TS_ALIASES,
    _assert_first_commit_has,
    _files_under,
    _pnpm_root_importer,
    _require_cases,
    live_python_run,
)

STORY = "FORGE-FASTAPI-1"

ROOT = Path(__file__).resolve().parents[1]
REACT_STARTER = ROOT / "src/forge/templates/starter"
PYTHON_STARTER = ROOT / "src/forge/templates/starter-python"
REACT_PATHS = PYTHON_REACT_PATHS
LIVE = os.environ.get("FORGE_STARTER_LIVE") == "1"
API_SECURITY_TESTS = (
    "production_forgot_password_does_not_log_a_reset_link",
    "the_api_container_runs_as_a_user_that_is_not_root",
)
PYTHON_PACKAGES = {
    "fastapi", "pydantic", "sqlalchemy", "alembic", "uvicorn", "psycopg",
    "pytest", "httpx", "import-linter", "ruff", "mypy", "mcp",
}
PYTHON_GUIDANCE = (
    "forge init --starter python",
    "In an app made from the Python starter, whose tests run import-linter, copy these fixed rules "
    "into ## Fixed rules instead, and ask nothing about them:",
    "One app split into modules: a FastAPI API on uv, with SQLAlchemy and Alembic on Postgres, and a "
    "React web app on pnpm.",
    "Each module owns its tables, in its own models file.",
    "A module uses another module only through its public service, never through its tables.",
    "The tests run import-linter, so an import of another module's internal files fails them.",
)


def _assert_python_guidance(client: Path):
    for host in (".claude", ".codex"):
        guide = (client / host / "skills/forge/plan-reference.md").read_text(encoding="utf-8")
        joined = " ".join(guide.split())
        for text in PYTHON_GUIDANCE:
            assert text in joined, (host, text)


def _assert_python_tree(client: Path):
    overrides = {source.relative_to(PYTHON_STARTER) for source in _files_under(PYTHON_STARTER)}
    for rel in sorted(overrides):
        _assert_first_commit_has(client, PYTHON_STARTER / rel, rel)
    for rel in REACT_PATHS:
        _assert_first_commit_has(client, REACT_STARTER / rel, rel, excluded=overrides)
    _assert_first_commit_has(
        client, ROOT / "src/forge/templates/skeleton/.dockerignore", Path(".dockerignore")
    )

    assert not (client / "apps/api/src").exists()
    for module in ("auth", "projects", "organisations", "history"):
        assert not (client / "libs" / module / "server").exists()
    assert not (client / "prisma.config.ts").exists()
    assert not (client / "nx.json").exists()

    api = client / "apps/api"
    pyproject = tomllib.loads((api / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["tool"]["mypy"] == {
        "strict": True,
        "plugins": ["pydantic.mypy"],
        "files": ["app", "tests"],
    }
    requirements = list(pyproject["project"].get("dependencies", []))
    for group in pyproject.get("dependency-groups", {}).values():
        requirements.extend(group)
    for group in pyproject["project"].get("optional-dependencies", {}).values():
        requirements.extend(group)
    declared = {}

    for entry in requirements:
        match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?==([0-9]+(?:\.[0-9]+)*)$", entry)
        assert match, f"Python dependency is not pinned to one exact version: {entry}"
        declared[match.group(1).lower().replace("_", "-")] = match.group(2)
    assert set(declared) == PYTHON_PACKAGES
    lock = tomllib.loads((api / "uv.lock").read_text(encoding="utf-8"))
    locked = {package["name"].lower().replace("_", "-"): package["version"]
              for package in lock["package"]}
    for name, version in declared.items():
        assert locked.get(name) == version, (name, locked.get(name), version)

    package = json.loads((client / "package.json").read_text(encoding="utf-8"))
    react_package = json.loads((REACT_STARTER / "package.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"pnpm@[0-9]+(?:\.[0-9]+)*", package["packageManager"])
    all_dependencies = {}
    react_dependencies = {}
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        versions = package.get(group, {})
        assert "prettier" not in versions, group
        all_dependencies.update(versions)
        react_dependencies.update(react_package.get(group, {}))
        for name, version in versions.items():
            assert re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version) or version == TS_ALIASES.get(name), (name, version)
    assert {name: all_dependencies.get(name) for name in TS_ALIASES} == TS_ALIASES
    for name, version in all_dependencies.items():
        if name in react_dependencies:
            assert version == react_dependencies[name], (name, version)
    assert all_dependencies["openapi-typescript"] == "7.13.0"
    assert not any(name.startswith(("@nestjs/", "@prisma/", "@nx/")) or name in ("prisma", "nx")
                   for name in all_dependencies)
    lock_text = (client / "pnpm-lock.yaml").read_text(encoding="utf-8")
    assert "prettier@" not in lock_text
    workspace_text = (client / "pnpm-workspace.yaml").read_text(encoding="utf-8")
    workspace_patterns = re.findall(r"^  - (.+)$", workspace_text, re.MULTILINE)
    expected_importers = {"."}
    for pattern in workspace_patterns:
        expected_importers.update(
            package.parent.relative_to(client).as_posix()
            for package in client.glob(f"{pattern}/package.json")
        )
    importers_text = lock_text.partition("\nimporters:\n")[2].partition("\npackages:\n")[0]
    lock_importers = set(re.findall(r"^  (\S[^:\n]*):(?: \{\})?$", importers_text, re.MULTILINE))
    assert lock_importers == expected_importers, (
        f"pnpm lock importers do not match workspace packages: "
        f"stale={sorted(lock_importers - expected_importers)}, "
        f"missing={sorted(expected_importers - lock_importers)}"
    )
    lock_importer = _pnpm_root_importer(lock_text)
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        assert set(lock_importer.get(group, {})) == set(package.get(group, {})), group
        for name, version in package.get(group, {}).items():
            locked = lock_importer[group][name]
            assert locked["specifier"] == version, (group, name)
            version = version.removeprefix("npm:")
            assert locked["version"] == version or locked["version"].startswith(version + "("), (group, name)

    assert (api / ".python-version").read_text(encoding="utf-8").strip() == "3.14"
    for module in ("auth", "projects", "organisations", "history"):
        assert (api / "app" / module / "models.py").is_file()
    assert (api / "migrations/versions/0001_initial.py").is_file()
    scripts = package["scripts"]
    assert "ruff check" in scripts["lint"] and "ruff format --check" in scripts["lint"]
    assert "mypy" in scripts["typecheck"]
    assert "api-types" in scripts["test"] and "test:imports" in scripts["test"]
    assert scripts["test"].index("api-types") < scripts["test"].index("typecheck")

    dockerfile = (client / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.index("USER app") < dockerfile.index("uv sync --frozen --no-dev")
    for line in (
        "FROM node:24",
        "RUN corepack pnpm install --frozen-lockfile",
        "RUN corepack pnpm run build",
        "python:3.14-slim-bookworm",
        "ghcr.io/astral-sh/uv:0.13.0",
        "uv sync --frozen --no-dev",
        "EXPOSE 3000",
        "alembic upgrade head",
    ):
        assert line in dockerfile, line
    docker_command = next(line.removeprefix("CMD ") for line in dockerfile.splitlines()
                          if line.startswith("CMD "))
    command = json.loads(docker_command)
    assert "exec uv run --no-sync uvicorn app.main:app --host 0.0.0.0" in command[-1]
    assert '--port "${PORT:-3000}"' in command[-1]
    assert "--no-access-log" in command[-1]
    assert "exit 1" in command[-1]
    assert "**/.venv" in (ROOT / "src/forge/templates/skeleton/.dockerignore").read_text("utf-8")
    assert "**/__pycache__" in (ROOT / "src/forge/templates/skeleton/.dockerignore").read_text("utf-8")

    assert (client / "scripts/test.mjs").is_file()
    assert not (client / "scripts/test-build.mjs").exists()
    compose = (client / "compose.test.yml").read_text(encoding="utf-8")
    assert "urllib.request.urlopen" in compose

    readme = (client / "README.md").read_text(encoding="utf-8")
    assert "node scripts/test.mjs" in readme
    assert "How it works" in readme
    assert "## When something breaks" in readme
    for step in ("error id", "Roll back", "Restore a snapshot", "leaked secret", "agent key"):
        assert step in readme, step
    for term in ("app.auth", "app.projects", "import-linter", "OpenAPI", "API types"):
        assert term in readme
    _assert_python_guidance(client)


@pytest.fixture(scope="module")
def live_python_starter(tmp_path_factory):
    return live_python_run(tmp_path_factory)


@pytest.mark.platform
@pytest.mark.timeout(1800)
@pytest.mark.parametrize(
    "case",
    [pytest.param("new", id="new"), pytest.param("wheel", id="wheel")],
)
def test_1_a_python_backend_app_starts_from_the_fastapi_starter(
    repo, gh, tmp_path, request, case,
):
    # Audit: init must create the Python app as its first commit, packaged installs must carry
    # every starter file. Regressions include a missing init option or omitted wheel data.
    # Existing starter tests cover the React default and its own sync text, not Python selection.
    # The real Forge command and installed wheel are the boundaries.
    # New apps must now omit Prettier, install as app, include recovery steps, and keep only
    # workspace packages in the pnpm lock so a frozen install does not name missing packages.
    # These generated-file contracts catch stale starter copies; the live uid case
    # separately catches a root runtime user. Neither needs a production seam.
    if case == "wheel":
        built = subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(tmp_path / "dist")],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        assert built.returncode == 0, built.stdout + built.stderr
        dist = tmp_path / "dist"
        for companion in ("starters", "ui"):  # init also installs the UI skills
            subprocess.run(["uv", "build", "--wheel", "--out-dir", str(dist)],
                           cwd=ROOT / "companions" / companion, check=True, timeout=120)
        [core] = dist.glob("symphony_forge-[0-9]*.whl")
        [starters] = dist.glob("symphony_forge_starters-*.whl")
        with zipfile.ZipFile(core) as wheel:
            assert not any(name.startswith(("forge/templates/starter/", "forge/templates/starter-python/",
                                            "forge/templates/feature/", "forge/feature_build.py"))
                           for name in wheel.namelist())
        files = [
            Path(path.decode("utf-8"))
            for path in subprocess.run(
                ["git", "ls-files", "-z", "src/forge/templates/starter-python"],
                cwd=ROOT, capture_output=True, check=True,
            ).stdout.split(b"\0")
            if path
        ]
        assert files, "the Python starter tree is empty"
        with zipfile.ZipFile(starters) as wheel:
            for tracked in files:
                source = ROOT / tracked
                relative = tracked.relative_to(Path("src/forge/templates/starter-python")).as_posix()
                packaged = f"symphony_forge_starters/templates/starter-python/{relative}"
                assert wheel.read(packaged) == source.read_bytes(), packaged

        # The installed command copies templates from the companion into the app.
        # ZIP checks cannot detect init decoding those generated files as template text.
        # Run the installed entry point with only GitHub stubbed, without a production seam.
        environment = tmp_path / "installed"
        subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True,
                       capture_output=True, timeout=120)
        scripts = environment / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        installed = subprocess.run(
            [str(python), "-m", "pip", "install", "--no-deps", "--no-index",
             str(core)],
            capture_output=True, text=True, encoding="utf-8", timeout=120,
        )
        assert installed.returncode == 0, installed.stdout + installed.stderr
        client, remote = tmp_path / "wheel-client", tmp_path / "wheel-client.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
        repo.git("remote", "add", "origin", str(remote), cwd=client)
        gh.respond("api", stdout="{}")
        gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
                   stdout='{"message":"Branch not protected","status":"404"}')
        env = {**os.environ, "PATH": str(scripts) + os.pathsep + os.environ["PATH"],
               "XDG_DATA_HOME": str(tmp_path / "data"), "UV_CONFIG_FILE": uv_no_index_config(tmp_path),
               "UV_FIND_LINKS": str(dist)}
        command = scripts / ("forge.exe" if os.name == "nt" else "forge")
        initialized = subprocess.run(
            [str(command), "init", "--actions", "yes", "--starter", "python"], cwd=client, env=env,
            capture_output=True, text=True, encoding="utf-8", timeout=240,
        )
        assert initialized.returncode == 0, initialized.stdout + initialized.stderr
        _assert_python_tree(client)
        committed = repo.git("ls-files", cwd=client).splitlines()
        assert not any("__pycache__" in Path(path).parts
                       or Path(path).suffix in {".pyc", ".pyo"} for path in committed)
        return

    client, initialized = _fresh_client(repo, gh, tmp_path, "--starter", "python")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    _assert_python_tree(client)
    assert tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))["test"] == (
        "node scripts/test.mjs"
    )
    if LIVE:
        live = request.getfixturevalue("live_python_starter")
        _require_cases(
            live["api"],
            API_SECURITY_TESTS + PYTHON_ORGANISATION_API_CASES + PYTHON_CSV_API_CASES,
        )
        _require_cases(live["browser"], BROWSER_FLOWS)


@pytest.mark.platform
@pytest.mark.timeout(1800)
@pytest.mark.parametrize("case", ["clean", "reach into a module", "reach into organisations"])
def test_2_an_import_of_another_modules_internals_fails_the_tests(case, request):
    # Audit: the import-linter contract protects the public-service module boundary at its CLI.
    # A removed or misconfigured contract lets a real cross-module import pass. Existing tests
    # cover Nx boundaries in the React starter; no Python contract exists yet. No production seam
    # is needed because the test runs the app's `lint-imports` command in the composed tree.
    pyproject = tomllib.loads((PYTHON_STARTER / "apps/api/pyproject.toml").read_text("utf-8"))
    config = pyproject["tool"]["importlinter"]
    assert config["root_package"] == "app"
    contracts = {contract["name"]: contract for contract in config["contracts"]}
    guidance = (
        "A module uses another module only through its public service in its __init__.py, "
        "never through its internal files."
    )
    for module in ("core", "auth", "projects", "organisations", "history"):
        contract = contracts[f"{module} internals"]
        assert contract["protected_modules"] == [f"app.{module}.*"]
        assert contract["allowed_importers"] == [f"app.{module}"]
        assert contract["broken_contract_guidance"] == guidance
    scripts = json.loads((PYTHON_STARTER / "package.json").read_text("utf-8"))["scripts"]
    assert "test:imports" in scripts["test"]

    if not LIVE:
        return
    folder = request.getfixturevalue("live_python_starter")["folder"]
    injected = folder / "apps/api/app/projects/reach_in.py"
    module = "organisations" if case == "reach into organisations" else "auth"
    service = "OrganisationsService" if module == "organisations" else "AuthService"
    if case != "clean":
        injected.write_text(
            f"from app.{module}.service import {service}\n\nREACHED_SERVICE = {service}\n",
            encoding="utf-8",
        )
    try:
        result = subprocess.run(
            ["uv", "--directory", "apps/api", "run", "lint-imports"],
            cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=180,
        )
        if case == "clean":
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            output = result.stdout + result.stderr
            assert result.returncode != 0, output
            assert f"{module} internals" in output
            assert "only through its public service" in output
    finally:
        if injected.exists():
            injected.unlink()
