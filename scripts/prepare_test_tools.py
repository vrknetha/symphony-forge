"""Prepare the package and browser caches used by Forge's contributor tests."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
STARTERS = (ROOT / "src/forge/templates/starter", ROOT / "src/forge/templates/starter-python")
SETUP = "python3 scripts/prepare_test_tools.py"
READY = "ready.json"
CLAUDE_SDK_MODULE = "adapters/claude_sdk"


def sdk_pin(module):
    source = (ROOT / "src/forge" / f"{module}.py").read_text("utf-8")
    return re.search(r'^SDK_PIN = "([^"]+)"$', source, re.M)[1]


def npm_exec_packages():
    tests = ROOT / "tests"
    pins = (
        ("test_mod_native.py", "@anthropic-ai/claude-code", "claude"),
        ("test_shipped_scripts_lint.py", "eslint", "eslint"),
        ("test_close_keeps_full_tests_in_ci.py", "jest", "jest"),
    )
    for file, name, command in pins:
        source = (tests / file).read_text("utf-8")
        package = re.search(r"--package=(" + re.escape(name) + r"@[\d.]+)", source)[1]
        yield package, command


def python_test_pins():
    tests = ROOT / "tests"
    picker = (tests / "test_pytest_picker_supports_older_clients.py").read_text("utf-8")
    versions = re.search(r'@pytest.mark.parametrize\("version", (\[[^\n]+\])\)', picker)[1]
    browsers = set()
    for file in [*tests.glob("test_board*.py"), tests / "test_failed_full_run_row_opens_run.py"]:
        source = file.read_text("utf-8")
        browsers.update(re.findall(r"\b(?:axe-playwright-python|playwright)==[\d.]+", source))
    split = (tests / "test_groups_pytest.py").read_text("utf-8")
    reruns = (tests / "test_parallel_worker_crash_keeps_failed_names.py").read_text("utf-8")
    xdist = re.search(r"pytest-xdist==[\d.]+", reruns)[0]
    rerunfailures = re.search(r"pytest-rerunfailures==[\d.]+", reruns)[0]
    return json.loads(versions), sorted(browsers), re.search(r"pytest-split==[\d.]+", split)[0], xdist, rerunfailures


def npm_packages():
    pins = json.loads((STARTERS[0] / "package.json").read_text("utf-8"))["devDependencies"]
    return {name: f"{name}@{pins[name]}" for name in
            ("@playwright/test", "@axe-core/playwright", "@typescript/native", "vitest")}


def fingerprint():
    paths = [Path(__file__), ROOT / "pyproject.toml", ROOT / "uv.lock"]
    for starter in STARTERS:
        for pattern in ("package.json", "apps/*/package.json", "libs/**/package.json",
                        "pnpm-lock.yaml", "pnpm-workspace.yaml", ".npmrc", "apps/api/uv.lock",
                        "apps/api/pyproject.toml"):
            paths.extend(starter.glob(pattern))
    pins = [sys.platform, platform.machine(), sdk_pin("codex"), sdk_pin(CLAUDE_SDK_MODULE),
            *(package for package, _ in npm_exec_packages())]
    key = hashlib.sha256(json.dumps([pins, python_test_pins()]).encode())
    for file in sorted(set(paths)):
        key.update(file.relative_to(ROOT).as_posix().encode() + b"\0" + file.read_bytes())
    return key.hexdigest()


def cache_environment(directory):
    return {
        "UV_CACHE_DIR": str(directory / "uv"),
        "UV_PYTHON_INSTALL_DIR": str(directory / "python"),
        "npm_config_cache": str(directory / "npm"),
        "COREPACK_HOME": str(directory / "corepack"),
        "npm_config_store_dir": str(directory / "pnpm-store"),
        "PLAYWRIGHT_BROWSERS_PATH": str(directory / "browsers"),
    }


def prepared_environment(directory):
    if not directory.is_dir():
        raise ValueError("the directory is missing")
    try:
        ready = json.loads((directory / READY).read_text("utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError("preparation is incomplete") from error
    if not isinstance(ready, dict) or not isinstance(ready.get("inputs"), str):
        raise ValueError("preparation is incomplete")
    if ready.get("inputs") != fingerprint():
        raise ValueError("the prepared inputs are stale")
    env = cache_environment(directory)
    path = ready.get("browser")
    if not isinstance(path, str):
        raise ValueError("preparation is incomplete")
    browser = (directory / path).resolve()
    if not browser.is_relative_to(directory / "browsers"):
        raise ValueError("preparation is incomplete")
    downloads = ("uv/wheels-v*/*", "python/cpython-3.11*", "python/cpython-3.14*",
                 "npm/_cacache/content-v*/*", "corepack/v*/pnpm/*", "pnpm-store/v*/files/*")
    if not browser.is_file() or not all(any(directory.glob(pattern)) for pattern in downloads):
        raise ValueError("preparation is incomplete")
    return {**env, "UV_OFFLINE": "1", "npm_config_offline": "true",
            "COREPACK_ENABLE_NETWORK": "0", "CHROME_BIN": str(browser),
            "PLAYWRIGHT_CHROME_EXECUTABLE_PATH": str(browser)}


def codex_dependencies(python):
    site = Path(subprocess.check_output(
        [python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip())
    metadata = next(site.glob("openai_codex-*.dist-info")) / "METADATA"
    needs = [line.split(":", 1)[1].strip() for line in metadata.read_text("utf-8").splitlines()
             if line.startswith("Requires-Dist:") and "openai-codex-cli-bin" not in line]
    return needs


def prepare(directory):
    commands = {name: shutil.which(name) for name in ("git", "uv", "node", "npm", "corepack", "go")}
    if missing := [name for name, path in commands.items() if not path]:
        raise ValueError(f"Install these required tools and put them on PATH: {', '.join(missing)}.")
    uv_version = subprocess.check_output([commands["uv"], "--version"], text=True).split()[1]
    if tuple(map(int, uv_version.split(".")[:2])) < (0, 9):
        raise ValueError("Install uv 0.9 or later for offline mode and Python 3.14.")
    try:
        prepared_environment(directory)
    except ValueError:
        pass
    else:
        print(f"Test tools are already prepared in {directory}.")
        return
    caches = cache_environment(directory)
    npm_overrides = {"npm_config_cache", "npm_config_offline", "npm_config_store_dir"}
    env = {name: value for name, value in os.environ.items() if name.lower() not in npm_overrides}
    env.update(caches, UV_OFFLINE="0", npm_config_offline="false", COREPACK_ENABLE_NETWORK="1",
               COREPACK_ENABLE_DOWNLOAD_PROMPT="0")
    env.pop("VIRTUAL_ENV", None)
    env.pop("UV_FROZEN", None)
    for path in caches.values():
        Path(path).mkdir(parents=True, exist_ok=True)
    marker = directory / READY
    marker.unlink(missing_ok=True)

    def run(name, *args, cwd=ROOT, capture=False):
        result = subprocess.run([commands[name], *args], cwd=cwd, env=env, check=True,
                                capture_output=capture, text=True)
        return result.stdout.strip() if capture else None

    with TemporaryDirectory(prefix="prepare-", dir=directory) as folder:
        scratch = Path(folder)
        venv = scratch / "venv"
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        env["UV_PROJECT_ENVIRONMENT"] = str(venv)
        run("uv", "python", "install", "--no-bin", "3.11", "3.14")
        run("uv", "sync", "--frozen", "--python", "3.11")
        pytest_version = run("uv", "run", "--no-sync", "python", "-c", "import pytest; print(pytest.__version__)",
                             capture=True)
        # Plain sync in the fresh-clone test can pick the newest managed Python.
        env["UV_PROJECT_ENVIRONMENT"] = str(scratch / "clone-venv")
        run("uv", "sync", "--frozen", "--python", "3.14")
        env["UV_PROJECT_ENVIRONMENT"] = str(venv)
        env.update(UV_TOOL_DIR=str(scratch / "tool"), UV_TOOL_BIN_DIR=str(scratch / "bin"))
        run("uv", "tool", "install", "--python", "3.11", ROOT)
        # The release-pin test installs from Git without a Python or dependency lock.
        run("uv", "tool", "install", "--reinstall", "--python", "3.14", ROOT)
        # The client lock resolver needs metadata for every platform, including Windows.
        client = scratch / "pytest-groups"
        client.mkdir()
        (client / "pyproject.toml").write_text(
            '[project]\nname = "groups-client"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n\n'
            '[dependency-groups]\ndev = ["pytest", "pytest-split"]\n', encoding="utf-8")
        run("uv", "lock", cwd=client)
        env["UV_PROJECT_ENVIRONMENT"] = str(client / ".venv")
        for version in ("3.11", "3.14"):
            run("uv", "sync", "--frozen", "--python", version, cwd=client)
        env["UV_PROJECT_ENVIRONMENT"] = str(venv)
        run("uv", "pip", "install", "--python", python, "hatchling", "pillow")
        pytest_versions, browsers, pytest_split, xdist, rerunfailures = python_test_pins()
        run("uv", "pip", "install", "--python", python, pytest_split)
        run("uv", "run", "--no-project", "--python", "3.11", "--with", f"pytest=={pytest_version}",
            "--with", xdist, "--with", rerunfailures, "python", "-c", "pass", cwd=scratch)
        for version in pytest_versions:
            run("uv", "run", "--no-project", "--python", "3.11", "--with", f"pytest=={version}",
                "python", "-c", "pass", cwd=scratch)
        playwright, = [pin for pin in browsers if pin.startswith("playwright==")]
        axe_versions = [("--with", pin) for pin in browsers if pin.startswith("axe-")]
        for axe in [(), *axe_versions]:
            run("uv", "run", "--no-project", "--python", "3.11", "--with", playwright,
                *axe, "python", "-c", "pass", cwd=scratch)
        run("uv", "pip", "install", "--python", python, "--no-deps", f"openai-codex=={sdk_pin('codex')}")
        needs = codex_dependencies(python)
        run("uv", "pip", "install", "--python", python, *needs)
        run("uv", "pip", "install", "--python", python, f"claude-agent-sdk=={sdk_pin(CLAUDE_SDK_MODULE)}")
        for starter in STARTERS:
            copy = scratch / starter.name
            shutil.copytree(starter, copy, ignore=shutil.ignore_patterns("node_modules", ".venv"))
            run("corepack", "pnpm", "fetch", "--frozen-lockfile", "--ignore-scripts", cwd=copy)
            api = copy / "apps/api"
            if (api / "uv.lock").is_file():
                env["UV_PROJECT_ENVIRONMENT"] = str(scratch / "api-venv")
                run("uv", "sync", "--frozen", "--python", "3.14", cwd=api)

        packages = npm_packages()
        # Resolve the same combinations as the test installs.
        for name, wanted in (
            ("render", [packages[key] for key in packages if key != "vitest"]),
            ("plan-note", [packages["@playwright/test"], packages["vitest"]]),
        ):
            install = scratch / name
            install.mkdir()
            (install / "package.json").write_text('{"private":true}', "utf-8")
            run("npm", "install", "--no-audit", "--no-fund", *wanted, cwd=install)
        for package, command in (*npm_exec_packages(), (packages["vitest"], "vitest")):
            run("npm", "exec", "--yes", f"--package={package}", "--", command, "--version", cwd=scratch)
        render = scratch / "render"
        run("node", "node_modules/@playwright/test/cli.js", "install", "chromium", cwd=render)
        browser = Path(run("node", "-p", "require('playwright').chromium.executablePath()",
                           cwd=render, capture=True))
        if not browser.is_file():
            raise ValueError(f"Chromium is missing after installation: {browser}")
        record = {"inputs": fingerprint(), "browser": browser.relative_to(directory).as_posix()}
        staged = scratch / READY
        staged.write_text(json.dumps(record) + "\n", "utf-8")
        staged.replace(marker)
    print(f"Prepared test tools in {directory}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    directory = parser.parse_args().directory.resolve()
    if directory.is_relative_to(ROOT):
        parser.error("choose a directory outside the checkout")
    try:
        prepare(directory)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Could not prepare test tools: {error}\nRun {SETUP} \"{directory}\" with network access.\n")


if __name__ == "__main__":
    main()
