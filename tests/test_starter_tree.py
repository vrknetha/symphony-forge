"""The starter template keeps its app shape and runs at its real boundary."""
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

STORY = "FORGE-STARTER-1"

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "src" / "forge" / "templates" / "starter"
PIN = re.compile(r"[0-9]+(?:\.[0-9]+)*\Z")
LIVE = os.environ.get("FORGE_STARTER_LIVE") == "1"
API_SECURITY_TESTS = (
    "production forgot-password does not log a reset link",
    "the API container runs as a user that is not root",
)
API_ZOD_CASES = (
    "rejects a bad list query with the same field errors as a bad body",
    "documents the list query and request bodies from the shared zod schemas",
)
BROWSER_FLOWS = (
    "the built app serves its page",
    "the motion rules hold and reduced motion stops pulses, slides and zooms",
    "a pressed shared control shrinks, by mouse and by keyboard",
)
# TypeScript 7 is the app's compiler; TypeScript 6 stays under the name `typescript` for Nx and Vite.
TS_ALIASES = {
    "typescript": "npm:@typescript/typescript6@6.0.2",
    "@typescript/native": "npm:typescript@7.0.2",
}
PINNED_PACKAGES = {
    **TS_ALIASES,
    "@nestjs/core": "11.2.7",
    "@nx/oxlint": "24.0.7",
    "@playwright/test": "1.64.0",
    "@prisma/client": "7.10.1",
    "@tanstack/react-query": "5.90.5",
    "nx": "24.0.7",
    "prisma": "7.10.1",
    "react": "19.2.0",
    "react-dom": "19.2.0",
    "react-router-dom": "7.9.4",
    "shadcn": "4.21.4",
    "tailwindcss": "4.1.16",
    "vite": "7.1.12",
    "vitest": "3.2.4",
}
NEUTRAL_THEME = {
    "background": ("oklch(1 0 0)", "oklch(0.145 0 0)"),
    "foreground": ("oklch(0.145 0 0)", "oklch(0.985 0 0)"),
    "card": ("oklch(1 0 0)", "oklch(0.205 0 0)"),
    "card-foreground": ("oklch(0.145 0 0)", "oklch(0.985 0 0)"),
    "popover": ("oklch(1 0 0)", "oklch(0.205 0 0)"),
    "popover-foreground": ("oklch(0.145 0 0)", "oklch(0.985 0 0)"),
    "primary": ("oklch(0.205 0 0)", "oklch(0.922 0 0)"),
    "primary-foreground": ("oklch(0.985 0 0)", "oklch(0.205 0 0)"),
    "secondary": ("oklch(0.97 0 0)", "oklch(0.269 0 0)"),
    "secondary-foreground": ("oklch(0.205 0 0)", "oklch(0.985 0 0)"),
    "muted": ("oklch(0.97 0 0)", "oklch(0.269 0 0)"),
    "muted-foreground": ("oklch(0.556 0 0)", "oklch(0.708 0 0)"),
    "accent": ("oklch(0.97 0 0)", "oklch(0.269 0 0)"),
    "accent-foreground": ("oklch(0.205 0 0)", "oklch(0.985 0 0)"),
    "destructive": ("oklch(0.577 0.245 27.325)", "oklch(0.704 0.191 22.216)"),
    "border": ("oklch(0.922 0 0)", "oklch(1 0 0 / 10%)"),
    "input": ("oklch(0.922 0 0)", "oklch(1 0 0 / 15%)"),
    "ring": ("oklch(0.708 0 0)", "oklch(0.556 0 0)"),
    "chart-1": ("oklch(0.646 0.222 41.116)", "oklch(0.488 0.243 264.376)"),
    "chart-2": ("oklch(0.6 0.118 184.704)", "oklch(0.696 0.17 162.48)"),
    "chart-3": ("oklch(0.398 0.07 227.392)", "oklch(0.769 0.188 70.08)"),
    "chart-4": ("oklch(0.828 0.189 84.429)", "oklch(0.627 0.265 303.9)"),
    "chart-5": ("oklch(0.769 0.188 70.08)", "oklch(0.645 0.246 16.439)"),
    "sidebar": ("oklch(0.985 0 0)", "oklch(0.205 0 0)"),
    "sidebar-foreground": ("oklch(0.145 0 0)", "oklch(0.985 0 0)"),
    "sidebar-primary": ("oklch(0.205 0 0)", "oklch(0.488 0.243 264.376)"),
    "sidebar-primary-foreground": ("oklch(0.985 0 0)", "oklch(0.985 0 0)"),
    "sidebar-accent": ("oklch(0.97 0 0)", "oklch(0.269 0 0)"),
    "sidebar-accent-foreground": ("oklch(0.205 0 0)", "oklch(0.985 0 0)"),
    "sidebar-border": ("oklch(0.922 0 0)", "oklch(1 0 0 / 10%)"),
    "sidebar-ring": ("oklch(0.708 0 0)", "oklch(0.556 0 0)"),
}


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _pnpm_root_importer(lock_text):
    lines = lock_text.splitlines()
    importer = {}
    group = package = None
    current = None
    in_root = False
    for line in lines:
        if line == "importers:":
            in_root = True
            continue
        if not in_root:
            continue
        if line == "  .:":
            continue
        if line and line.startswith("  ") and not line.startswith("    "):
            break
        if line and not line.startswith(" "):
            break
        if re.fullmatch(r"    [A-Za-z][A-Za-z0-9_-]*:", line):
            if current is not None:
                importer[group][package] = current
            group = line.strip()[:-1]
            importer[group] = {}
            package = current = None
        elif re.fullmatch(r"      .+:", line):
            if current is not None:
                importer[group][package] = current
            package = line.strip()[:-1].strip("'\"")
            current = {}
        elif line.startswith("        specifier: ") or line.startswith("        version: "):
            key, value = line.strip().split(": ", 1)
            current[key] = value.strip("'\"")
    if current is not None:
        importer[group][package] = current
    return importer


def _junit_cases(path: Path):
    assert path.is_file(), f"missing test report: {path}"
    root = ET.parse(path).getroot()
    cases = list(root.iter("testcase"))
    assert cases, f"test report contains no cases: {path}"
    for case in cases:
        assert case.find("failure") is None, ET.tostring(case, encoding="unicode")
        assert case.find("error") is None, ET.tostring(case, encoding="unicode")
        assert case.find("skipped") is None, ET.tostring(case, encoding="unicode")
    return [" ".join(case.attrib.values()).casefold() for case in cases]


def _theme_block(css: str, selector: str):
    match = re.search(rf"{re.escape(selector)}\s*\{{([^}}]+)\}}", css)
    assert match, f"missing {selector} theme tokens"
    return dict(re.findall(r"--([\w-]+):\s*([^;]+);", match.group(1)))


def _stop_process_group(process):
    if process.poll() is not None:
        return process.communicate()
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        return process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return process.communicate()


def _run_live_starter(tmp_path_factory, sources, required_output=(), after=None):
    """Run one starter tree with the isolated Node and Docker setup shared by both starters."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js 24 is required for the starter smoke run")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=30)
    if version.returncode or not version.stdout.strip().startswith("v24."):
        pytest.skip("Node.js 24 is required for the starter smoke run")
    if not shutil.which("corepack"):
        pytest.skip("Corepack is required for the starter smoke run")
    if not shutil.which("docker"):
        pytest.skip("Docker is required for the starter smoke run")
    if sys.platform == "win32":
        pytest.skip("The starter smoke run uses Linux containers")
    context = subprocess.run(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        capture_output=True, text=True, timeout=30,
    )
    if context.returncode:
        pytest.skip("A Docker daemon is required for the starter smoke run")
    tools = subprocess.run(
        ["docker", "info", "--format", "{{json .ClientInfo.Plugins}}"],
        capture_output=True, text=True, timeout=30,
    )
    if tools.returncode:
        pytest.skip("A Docker daemon is required for the starter smoke run")

    host_config = tmp_path_factory.mktemp("starter-host-config")
    # Share downloads with the lint copy, but keep apps and host settings isolated.
    downloads = tmp_path_factory.getbasetemp() / "starter-downloads"
    user_home = host_config / "home"
    user_home.mkdir()
    docker_config = host_config / "docker-config"
    docker_config.mkdir()
    (docker_config / "config.json").write_text("{}", encoding="utf-8")
    # Keep installed CLI tools available without inheriting registry credentials or settings.
    plugins = docker_config / "cli-plugins"
    plugins.mkdir()
    for plugin in json.loads(tools.stdout):
        if plugin.get("Name") in ("compose", "buildx") and isinstance(plugin.get("Path"), str):
            (plugins / f"docker-{plugin['Name']}").symlink_to(Path(plugin["Path"]).resolve())

    env = os.environ.copy()
    for name in tuple(env):
        if name.lower().startswith(("npm_config_", "pnpm_config_", "docker_")):
            env.pop(name)
    env.update({
        "HOME": str(user_home),
        "COREPACK_HOME": str(downloads / "corepack"),
        "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0",
        "npm_config_store_dir": str(downloads / "pnpm-store"),
        "XDG_CONFIG_HOME": str(host_config / "xdg-config"),
        "PLAYWRIGHT_BROWSERS_PATH": str(host_config / "browsers"),
        "DOCKER_CONFIG": str(docker_config),
        "DOCKER_HOST": context.stdout.strip(),
    })
    docker = subprocess.run(["docker", "info"], capture_output=True, text=True,
                            timeout=30, env=env)
    if docker.returncode:
        pytest.skip("A Docker daemon is required for the starter smoke run")

    copy = tmp_path_factory.mktemp("starter-smoke")
    ignore = shutil.ignore_patterns(".git", "node_modules", "dist", ".nx", "reports", "test-results",
                                    "playwright-report", "coverage", "openapi.json", "api-types.ts")
    for source, target in sources:
        destination = copy / target
        if source.is_dir():
            shutil.copytree(source, destination, dirs_exist_ok=True, ignore=ignore)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
    project = "starter-smoke-" + uuid.uuid4().hex[:12]
    env.update({"PWD": str(copy), "FORGE_STARTER_LIVE": "1", "COMPOSE_PROJECT_NAME": project})
    if (copy / "nx.json").is_file():
        package = copy / "package.json"
        manifest = _json(package)
        manifest["scripts"]["test:api"] += " --maxWorkers=2"
        package.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        env["FORGE_TEST_CPUS"] = "2"
    process = None
    started = []  # processes that `after` starts: the finally below stops them with the full run's
    try:
        process = subprocess.Popen(
            ["node", Path("scripts") / "test.mjs"], cwd=copy, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            output, _ = process.communicate(timeout=1800)
        except subprocess.TimeoutExpired:
            output, _ = _stop_process_group(process)
            pytest.fail(f"starter smoke command timed out after 1800 seconds\n{output}")
        assert process.returncode == 0, output
        for message in required_output:
            assert message in output, output
        checker = subprocess.run(["corepack", "pnpm", "exec", "tsc", "--version"], cwd=copy, env=env,
                                 capture_output=True, text=True, timeout=120)
        assert checker.stdout.strip() == "Version 7.0.2", checker.stdout + checker.stderr

        if (copy / "nx.json").is_file():
            api_output = output.split("vitest run --config apps/api/vitest.config.ts --maxWorkers=2", 1)[-1]
            api_output = api_output.split("vitest run --config apps/web/vitest.config.ts", 1)[0]
            duration = re.search(r"^\s*Duration\s+(\S+)", api_output, re.M)
            if duration:
                total = ET.parse(copy / "test-results" / "api.xml").getroot().attrib["time"]
                print(f"Starter API suite: {duration[1]} wall time, {float(total):.2f}s summed file time")
            projects = (
                ("web", copy / "apps/web/project.json", copy / "apps/web/src"),
                ("core-server", copy / "libs/core/server/project.json",
                 copy / "libs/core/server/src"),
                ("shared-util", copy / "libs/shared/util/project.json",
                 copy / "libs/shared/util/src"),
            )
            web_tests = {path for path in projects[0][2].rglob("*")
                         if path.is_file() and path.name.endswith((".test.ts", ".test.tsx"))}
            web_sentinel = None
            if not web_tests:
                web_sentinel = projects[0][2] / "affected-selection.test.ts"
                web_sentinel.write_text(
                    "import { test } from 'vitest';\n"
                    "test('listing sentinel', () => { throw Error('list files only'); });\n",
                    encoding="utf-8",
                )
            try:
                for name, project_file, source in projects:
                    target = _json(project_file)["targets"]["test"]["options"]["command"]
                    command = shlex.split(target)
                    assert command[:2] == ["vitest", "run"], target
                    command[1:2] = ["list", "--filesOnly", "--json"]
                    listed = subprocess.run(
                        ["corepack", "pnpm", "exec", *command], cwd=copy, env=env,
                        capture_output=True, text=True, encoding="utf-8", timeout=120,
                    )
                    assert listed.returncode == 0, listed.stdout + listed.stderr
                    files = json.loads(listed.stdout)
                    assert isinstance(files, list) and all(isinstance(item["file"], str) for item in files), files
                    actual = {
                        (Path(item["file"]) if Path(item["file"]).is_absolute() else copy / item["file"])
                        .resolve().relative_to(copy.resolve()).as_posix()
                        for item in files
                    }
                    expected = {
                        path.relative_to(copy).as_posix() for path in source.rglob("*")
                        if path.is_file() and path.name.endswith((".test.ts", ".test.tsx"))
                    }
                    assert actual == expected, (name, actual, expected)
                    if name != "web":
                        assert actual, f"{name} has no test files"
            finally:
                if web_sentinel is not None:
                    web_sentinel.unlink()

            from test_affected_ts_starter import _starter_change_gate

            for name in (".forge/review-tests.py", ".github/workflows/forge.yml"):
                destination = copy / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / name, destination)
            (copy / "forge.toml").write_text(
                'test = "node scripts/test.mjs"\nfast_test = "node scripts/test.mjs {base}"\n',
                encoding="utf-8",
            )
            for args in (("init", "-q"), ("config", "user.name", "Forge starter test"),
                         ("config", "user.email", "forge-starter@example.test"), ("add", "-A"),
                         ("commit", "-q", "-m", "Starter smoke baseline")):
                _git(copy, env, *args)
            # Web-only checks replace this report, but later smoke tests need the full run.
            formats_report = copy / "test-results" / "formats.xml"
            full_formats_report = formats_report.read_bytes()
            for name, comment in (("apps/web/src/index.css", "/* affected selection live check */"),
                                  ("apps/web/index.html", "<!-- affected selection live check -->")):
                base = _git(copy, env, "rev-parse", "HEAD").strip()
                changed = copy / name
                with changed.open("a", encoding="utf-8") as source:
                    source.write(f"\n{comment}\n")
                _git(copy, env, "add", name)
                _git(copy, env, "commit", "-q", "-m", "Change one web file")
                assert _git(copy, env, "diff", "--name-only", base, "HEAD").splitlines() == [name]
                selected = _starter_change_gate(copy, env, base)
                assert "Affected parts: web" in selected, selected
                for target in ("lint", "typecheck", "test"):
                    assert f"nx run web:{target}\n" in selected, selected
                assert "docker compose -f compose.test.yml up" in selected, selected
                for command in ("playwright", "web:e2e", "apps/api/vitest.config.ts", "test:api"):
                    assert command not in selected, selected
            formats_report.write_bytes(full_formats_report)
        result = {
            "folder": copy,
            "api": _junit_cases(copy / "test-results" / "api.xml"),
            "browser": _junit_cases(copy / "test-results" / "browser.xml"),
        }
        if after:
            after(copy, env, started)
            # after() may add keys through its own closure; it cannot touch the reports read above.
        return result
    finally:
        for running in (process, *started):
            if running is not None and running.poll() is None:
                _stop_process_group(running)
        cleanup = subprocess.run(
            ["docker", "compose", "-f", "compose.test.yml", "down", "--volumes",
             "--remove-orphans"], cwd=copy, env=env, capture_output=True, text=True,
            timeout=180)
        assert cleanup.returncode == 0, cleanup.stdout + cleanup.stderr


def _git(copy, env, *args):
    return subprocess.run(["git", *args], cwd=copy, env=env, check=True,
                          capture_output=True, text=True, timeout=120).stdout


def _break_a_web_type(copy, env, started):
    """Rename an API model: the fast test must make the types and fail the web type check."""
    for args in (("init", "-q"), ("config", "user.name", "Forge starter test"),
                 ("config", "user.email", "forge-starter@example.test"), ("add", "-A"),
                 ("commit", "-q", "-m", "Starter smoke baseline")):
        _git(copy, env, *args)
    base = _git(copy, env, "rev-parse", "HEAD").strip()
    for path in (copy / "apps/api").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "HistoryEntry" in text and ".venv" not in path.parts:
            path.write_text(text.replace("HistoryEntry", "HistoryRow"), encoding="utf-8")
    _git(copy, env, "add", "-A")
    _git(copy, env, "commit", "-q", "-m", "Rename one API model")
    process = subprocess.Popen(["node", Path("scripts") / "test.mjs", base], cwd=copy, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                               start_new_session=True)
    started.append(process)
    try:
        output, _ = process.communicate(timeout=1800)
    except subprocess.TimeoutExpired:
        output, _ = _stop_process_group(process)
        pytest.fail(f"affected API change timed out after 1800 seconds\n{output}")
    assert process.returncode != 0, output
    assert "Affected parts: api, web" in output, output
    assert "libs/history/contracts/src/index.ts" in output and "error TS" in output, output


_LIVE_RUNS = {}
PYTHON_REACT_PATHS = (
    Path("apps/web"),
    Path("libs/shared/util"),
    Path("libs/shared/ui"),
    Path("libs/core/web"),
    Path("tsconfig.base.json"),
    Path(".npmrc"),
)


def _files_under(path: Path):
    if path.is_file():
        return [path]
    return sorted(candidate for candidate in path.rglob("*") if candidate.is_file())


def _assert_first_commit_has(client: Path, source: Path, target: Path, excluded=()):
    files = _files_under(source)
    assert files, f"missing starter files under {source}"
    [first_commit] = subprocess.run(
        ["git", "rev-list", "HEAD"], cwd=client, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    for source_file in files:
        relative = source_file.relative_to(source) if source.is_dir() else Path(source.name)
        destination = target / relative if source.is_dir() else target
        if destination in excluded:
            continue
        copied = subprocess.run(
            ["git", "show", f"{first_commit}:{destination.as_posix()}"],
            cwd=client, capture_output=True, check=True,
        ).stdout
        assert copied == source_file.read_bytes(), destination


def live_run(tmp_path_factory):
    """Run the starter stack once per pytest session; the run cleans up before it returns."""
    # ponytail: functools.cache cannot key on pytest's unhashable tmp_path_factory, so one dict entry.
    if "starter" not in _LIVE_RUNS:
        _LIVE_RUNS["starter"] = _run_live_starter(
            tmp_path_factory,
            ((STARTER, Path(".")),
             (ROOT / "src" / "forge" / "templates" / "skeleton" / ".dockerignore",
              Path(".dockerignore"))),
            ("Cached API build and lint after web build passed", "GET /health returned 200"),
        )
    return _LIVE_RUNS["starter"]


def live_python_run(tmp_path_factory):
    """Run the Python starter once with the shared React web libraries."""
    if "python" not in _LIVE_RUNS:
        if not shutil.which("uv"):
            pytest.skip("uv is required for the Python starter smoke run")
        python_starter = ROOT / "src" / "forge" / "templates" / "starter-python"
        sources = tuple((STARTER / rel, rel) for rel in PYTHON_REACT_PATHS) + (
            (python_starter, Path(".")),
            (ROOT / "src" / "forge" / "templates" / "skeleton" / ".dockerignore",
             Path(".dockerignore")),
        )
        contract = {}

        def regression(copy, env, started):
            contract.update(json.loads(
                (copy / "libs/shared/api-types/openapi.json").read_text(encoding="utf-8")))
            _break_a_web_type(copy, env, started)

        run = _run_live_starter(
            tmp_path_factory, sources, ("GET /health returned 200",), after=regression)
        _LIVE_RUNS["python"] = {**run, "contract": contract}
    return _LIVE_RUNS["python"]


@pytest.fixture(scope="module")
def live_starter(tmp_path_factory):
    return live_run(tmp_path_factory)


def _require_cases(cases, expected):
    for name in expected:
        assert any(name.casefold() in case for case in cases), (
            f"test report did not show a passing case named {name!r}; cases: {cases}")


@pytest.mark.platform
@pytest.mark.timeout(1800)
def test_1_the_starter_is_a_runnable_stack(request):
    required_files = (
        Path(".env.example"), Path("package.json"), Path("pnpm-lock.yaml"),
        Path("pnpm-workspace.yaml"), Path("Dockerfile"), Path("nx.json"),
        Path("compose.test.yml"), Path("scripts") / "test.mjs",
        Path("scripts") / "test-build.mjs", Path("README.md"), Path("services.toml"),
        Path("apps") / "api" / "prisma" / "schema" / "base.prisma",
        Path("apps") / "api" / "prisma" / "schema" / "auth.prisma",
        Path("apps") / "api" / "prisma" / "schema" / "organisations.prisma",
        Path("apps") / "api" / "prisma" / "schema" / "projects.prisma",
        Path("apps") / "api" / "test" / "api.e2e-spec.ts",
        Path("apps") / "api" / "test" / "mcp.e2e-spec.ts",
        Path("apps") / "api" / "test" / "organisations.e2e-spec.ts",
        Path("apps") / "api" / "vitest.config.ts",
        Path("apps") / "web" / "e2e" / "served-app.spec.ts",
        Path("apps") / "web" / "playwright.config.ts",
        Path("apps") / "web" / "vitest.config.ts",
    )
    for rel in required_files:
        assert (STARTER / rel).is_file(), rel
    api_config = (STARTER / "apps" / "api" / "vitest.config.ts").read_text(encoding="utf-8")
    assert not re.search(r"\bfileParallelism\s*:\s*false\b", api_config), api_config
    assert not (STARTER / "package-lock.json").exists(), "the starter still uses npm's lockfile"
    for rel in (Path("apps") / "web", Path("apps") / "api", *(Path("libs") / name for name in
                                                               ("auth", "core", "history", "mcp", "notifications", "organisations", "projects", "shared"))):
        assert (STARTER / rel).is_dir(), rel

    package = _json(STARTER / "package.json")
    # The shipped package must not install the removed formatter in any dependency group.
    for group, entries in package.items():
        if group.lower().endswith("dependencies"):
            assert "prettier" not in entries, group
    assert re.fullmatch(r"pnpm@" + PIN.pattern, package.get("packageManager", "")), package.get("packageManager")
    assert "nx" in package.get("devDependencies", {})
    assert package.get("scripts", {}).get("build")
    assert package.get("scripts", {}).get("start:prod")
    assert package.get("scripts", {}).get("test")
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        for name, version in package.get(group, {}).items():
            assert isinstance(version, str) and (PIN.fullmatch(version) or TS_ALIASES.get(name) == version), (name, version)
    dependencies = package.get("dependencies", {}) | package.get("devDependencies", {})
    for name, version in PINNED_PACKAGES.items():
        assert dependencies.get(name) == version, (name, dependencies.get(name), version)
    lock_text = (STARTER / "pnpm-lock.yaml").read_text(encoding="utf-8")
    assert "prettier@" not in lock_text
    lock_importer = _pnpm_root_importer(lock_text)
    for group in ("dependencies", "devDependencies", "optionalDependencies"):
        manifest_dependencies = package.get(group, {})
        importer_dependencies = lock_importer.get(group, {})
        assert set(importer_dependencies) == set(manifest_dependencies), group
        for name, version in manifest_dependencies.items():
            assert importer_dependencies[name]["specifier"] == version, (name, group)
    for name, version in PINNED_PACKAGES.items():
        locked = next(lock_importer[group][name]["version"] for group in
                      ("dependencies", "devDependencies", "optionalDependencies")
                      if name in lock_importer.get(group, {}))
        version = version.removeprefix("npm:")
        assert locked == version or locked.startswith(version + "("), (name, locked, version)
    for tsconfig in (*STARTER.rglob("tsconfig*.json"), *(ROOT / "src/forge/templates/starter-python").rglob("tsconfig*.json")):
        assert "baseUrl" not in tsconfig.read_text(encoding="utf-8"), tsconfig
    # `tsc` is TypeScript 7 only while no script or Nx target calls the TypeScript 6 binary `tsc6`.
    for root in (STARTER, ROOT / "src/forge/templates/starter-python"):
        for config in (*root.rglob("package.json"), *root.rglob("project.json")):
            assert "tsc6" not in config.read_text(encoding="utf-8"), config
    assert re.search(r"(?m)^\s+['\"]?playwright-core@" +
                     re.escape(dependencies["@playwright/test"]) + r"(?:\(|:|['\"]?:)",
                     lock_text), "playwright-core is not pinned to @playwright/test's version"

    workspace = (STARTER / "pnpm-workspace.yaml").read_text(encoding="utf-8")
    for project in ("apps/*", "libs/*/*"):
        assert project in workspace, project
    # The module library layout and its type/scope tags have one owner in test_libs_layout.

    schemas = {path.name for path in (STARTER / "apps" / "api" / "prisma" / "schema").glob("*.prisma")}
    assert schemas == {"base.prisma", "auth.prisma", "history.prisma", "mcp.prisma", "notifications.prisma",
                       "organisations.prisma", "projects.prisma"}, schemas

    command = f"node {(Path('scripts') / 'test.mjs').as_posix()}"
    assert command in (STARTER / "README.md").read_text(encoding="utf-8")
    recovery = (STARTER / "README.md").read_text(encoding="utf-8").split(
        "## When something breaks\n", 1)[1].split("\n## ", 1)[0]
    for step in ("1. Find the error", "2. Roll back", "3. Restore a snapshot",
                 "4. Change a leaked secret"):
        assert step in recovery, step
    assert "agent key" in recovery
    dockerfile = (STARTER / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.index("USER node") < dockerfile.index("RUN corepack pnpm install")
    assert "COPY --chown=node:node . ." in dockerfile
    assert "RUN corepack enable" in dockerfile
    assert "RUN corepack pnpm install --frozen-lockfile" in dockerfile
    assert dockerfile.index("RUN corepack pnpm install") < dockerfile.index("COPY --chown=node:node . .")
    assert "RUN corepack pnpm run build" in dockerfile
    assert "WORKDIR /app" in dockerfile
    assert "corepack pnpm exec prisma migrate deploy" in dockerfile
    assert "exec corepack pnpm run start:prod" in dockerfile
    skeleton_dockerfile = (ROOT / "src" / "forge" / "templates" / "skeleton" / "Dockerfile").read_text(
        encoding="utf-8")
    assert "RUN npm ci && npm run build" in skeleton_dockerfile
    assert "npx prisma migrate deploy" in skeleton_dockerfile
    assert "exec npm run start:prod" in skeleton_dockerfile

    if LIVE:
        live = request.getfixturevalue("live_starter")
        _require_cases(live["api"], API_SECURITY_TESTS + API_ZOD_CASES)
        _require_cases(live["browser"], BROWSER_FLOWS)


@pytest.mark.platform
def test_2_the_build_only_web_setup_keeps_its_theme_and_shadcn_components():
    # The screen removal changes the shell contract: the starter keeps its theme and shadcn
    # source components for future screens, but ships no routes or app shell. Init-tree coverage
    # owns screen absence, while this check owns the retained component setup.
    web = STARTER / "apps" / "web" / "src"
    shared_ui = STARTER / "libs" / "shared" / "ui"
    ui = shared_ui / "src" / "components" / "ui"
    shadcn = _json(shared_ui / "components.json")
    assert shadcn["tailwind"]["css"] == "../../../apps/web/src/index.css"
    assert shadcn["aliases"] == {
        "components": "@app/shared-ui/components",
        "utils": "@app/shared-ui/lib/utils",
        "ui": "@app/shared-ui/components/ui",
        "lib": "@app/shared-ui/lib",
        "hooks": "@app/shared-ui/hooks",
    }
    frontend = (ROOT / "src/forge/templates/conventions/frontend.md").read_text(
        encoding="utf-8")
    assert "npx shadcn@4.21.4 add <name> --cwd libs/shared/ui" in frontend
    assert 'import { cn } from "../../lib/utils"' in (ui / "button.tsx").read_text(
        encoding="utf-8")
    assert 'import { useIsMobile } from "../../hooks/use-mobile"' in (
        ui / "sidebar.tsx").read_text(encoding="utf-8")

    ui_stems = {path.stem for path in ui.rglob("*.tsx")}
    assert ui_stems, "shadcn/ui source components are missing"
    duplicates = [
        path for path in STARTER.rglob("*.tsx")
        if not path.is_relative_to(ui) and path.stem in ui_stems
    ]
    assert not duplicates, f"shadcn components were copied outside components/ui: {duplicates}"

    css = (web / "index.css").read_text(encoding="utf-8")
    light = _theme_block(css, ":root")
    dark = _theme_block(css, ".dark")
    system_font = _theme_block(css, "@theme inline")
    assert light.get("radius") == "0.625rem"
    assert system_font.get("font-sans") == (
        'ui-sans-serif, system-ui, sans-serif, "Apple Color Emoji", "Segoe UI Emoji", '
        '"Segoe UI Symbol", "Noto Color Emoji"')
    for token, (light_value, dark_value) in NEUTRAL_THEME.items():
        assert light.get(token) == light_value, (token, light.get(token), light_value)
        assert dark.get(token) == dark_value, (token, dark.get(token), dark_value)
