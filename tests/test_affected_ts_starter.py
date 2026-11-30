"""The generated TypeScript starter selects checks at its command boundary."""
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from conftest import _install
from test_close import GREEN, env  # noqa: F401
from test_setup import _fresh_client
from test_upgrade_command import RELEASE, unsynced_up  # noqa: F401
from guide_text import guide_with_references

STORY = "FORGE-AFFECTED-1"
ROOT = Path(__file__).resolve().parents[1]


def _selection_tools(folder: Path, log: Path) -> None:
    """Stub Corepack's Nx response; the generated selector stays real."""
    folder.mkdir()
    _install(folder, "corepack", f'''#!{sys.executable}
import json, os, pathlib, sys
args = sys.argv[1:]
if args[:5] != ["pnpm", "exec", "nx", "show", "projects"]:
    sys.exit("unexpected Corepack command: " + " ".join(args))
with pathlib.Path({json.dumps(str(log))}).open("a", encoding="utf-8") as calls:
    calls.write(json.dumps(args) + "\\n")
print(os.environ["FORGE_NX_PROJECTS"])
''')


def _run_list(node: str, client: Path, tools: Path, affected, base: str | None):
    env = os.environ | {
        "PATH": str(tools) + os.pathsep + os.environ["PATH"],
        "FORGE_NX_PROJECTS": json.dumps(affected),
        "FORGE_GROUP": "1",
        "FORGE_GROUPS": "1",
    }
    args = [node, "scripts/test.mjs", "--list"]
    if base:
        args.append(base)
    return subprocess.run(
        args, cwd=client, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )


_BROWSER_COMMAND = re.compile(r"\bplaywright\b|test:browser|(?:^|[/\\])test-browser\.mjs\b", re.I)
_PNPM_SCRIPT = re.compile(r"(?:corepack\s+)?pnpm\s+(?:run\s+([^\s&]+)|test\b)")


def _listed_scripts(output: str) -> list[str]:
    return [match.group(1) or "test" for line in output.splitlines()
            if (match := _PNPM_SCRIPT.search(line))]


def _script_test_units(scripts: dict, name: str, seen=frozenset()) -> list[str]:
    if name in seen:
        return []
    command = scripts[name]
    children = [match.group(1) or "test" for segment in command.split("&&")
                if (match := _PNPM_SCRIPT.search(segment))]
    units = [unit for child in children if child in scripts
             for unit in _script_test_units(scripts, child, seen | {name})]
    return units or ([name] if name == "test" or name.startswith("test:") else [])


def _script_reaches_browser(scripts: dict, name: str, seen=frozenset()) -> bool:
    if name in seen:
        return False
    command = scripts[name]
    if _BROWSER_COMMAND.search(command):
        return True
    for segment in command.split("&&"):
        for match in _PNPM_SCRIPT.finditer(segment):
            child = match.group(1) or "test"
            if child in scripts and _script_reaches_browser(scripts, child, seen | {name}):
                return True
    return False


def _assert_browser_selection(client: Path, output: str, expected: bool) -> None:
    scripts = json.loads((client / "package.json").read_text(encoding="utf-8"))["scripts"]
    listed = _listed_scripts(output)
    reaches_browser = bool(_BROWSER_COMMAND.search(output)) or any(
        name in scripts and _script_reaches_browser(scripts, name) for name in listed
    )
    assert reaches_browser is expected, output


def _assert_no_duplicate_test_inputs(client: Path, output: str) -> None:
    """Check listed Nx projects and Vitest paths for repeats or overlapping folders."""
    projects, folders, files = [], [], []
    scripts = json.loads((client / "package.json").read_text(encoding="utf-8"))["scripts"]
    test_units = [unit for name in _listed_scripts(output) if name in scripts
                  for unit in _script_test_units(scripts, name)]
    for line in output.splitlines():
        normalized = line.strip().replace("\\", "/").replace("corepack.cmd ", "corepack ")
        target = re.search(r"nx run ([^:\s]+):test(?:\s|$)", normalized)
        if target:
            projects.append(target.group(1))
            continue
        if "vitest run" in normalized:
            words = normalized.split()
            paths = []
            skip = False
            for word in words[words.index("run") + 1:]:
                if skip:
                    skip = False
                elif word in {"--config", "--exclude", "--changed", "--project"}:
                    skip = True
                elif not word.startswith("-") and (client / word).exists():
                    paths.append(Path(word))
            folders.extend(path for path in paths if (client / path).is_dir())
            files.extend(path for path in paths if (client / path).is_file())
    assert len(projects) == len(set(projects)), (projects, output)
    assert len(test_units) == len(set(test_units)), (test_units, output)
    assert len(folders) == len(set(folders)), (folders, output)
    assert len(files) == len(set(files)), (files, output)
    assert not any(first != second and (first in second.parents or second in first.parents)
                   for index, first in enumerate(folders) for second in folders[index + 1:]), (folders, output)
    assert not any(folder in file.parents for folder in folders for file in files), (folders, files, output)


def _starter_change_gate(client: Path, env: dict, base: str) -> str:
    """Exercise the copied CI wrapper and the starter picker for one committed change."""
    from test_starter_tree import _junit_cases, _stop_process_group

    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    excludes = re.search(r"^\s*DOCS_ONLY_EXCLUDES:\s*'([^']+)'\s*$", workflow, re.M)
    assert excludes, "the copied workflow must provide its docs-only exclusions"
    environment = dict(env)
    environment.update({
        "BASE_SHA": base,
        "HEAD_SHA": subprocess.run(["git", "rev-parse", "HEAD"], cwd=client, check=True,
                                    capture_output=True, text=True, timeout=30).stdout.strip(),
        "DOCS_ONLY_EXCLUDES": excludes.group(1),
        "FORGE_GROUP": "1",
        "FORGE_GROUPS": "1",
        # Avoid GitHub history reads; this test asks the wrapper to select tests.
        "GITHUB_RUN_ATTEMPT": "2",
    })
    output_file = client / ".starter-gate-output"
    environment["GITHUB_OUTPUT"] = str(output_file)
    try:
        wrapped = subprocess.run([sys.executable, ".forge/review-tests.py"], cwd=client,
                                 env=environment, capture_output=True, text=True, timeout=120)
        assert wrapped.returncode == 0, wrapped.stdout + wrapped.stderr
        wrapper_output = output_file.read_text(encoding="utf-8")
        assert "docs-only=true" not in wrapper_output, wrapper_output
        assert wrapped.stdout.strip() == "Run the test suite.", wrapped.stdout
    finally:
        output_file.unlink(missing_ok=True)

    listed = subprocess.run([shutil.which("node") or "node", "scripts/test.mjs", "--list", base],
                            cwd=client, env=environment, capture_output=True, text=True, timeout=120)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    assert "vitest run" in listed.stdout, listed.stdout
    _assert_browser_selection(client, listed.stdout, False)
    _assert_no_duplicate_test_inputs(client, listed.stdout)

    if environment.get("FORGE_STARTER_LIVE") == "1":
        report = client / "test-results/formats.xml"
        report.unlink(missing_ok=True)
        process = subprocess.Popen([shutil.which("node") or "node", "scripts/test.mjs", base],
                                   cwd=client, env=environment, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, start_new_session=True)
        try:
            output, _ = process.communicate(timeout=1800)
        except subprocess.TimeoutExpired:
            output, _ = _stop_process_group(process)
            pytest.fail(f"live changed-starter check timed out after 1800 seconds\n{output}")
        assert process.returncode == 0, output
        _junit_cases(report)
    return listed.stdout


@pytest.mark.platform
def test_5_typescript_starter_selects_its_affected_parts(repo, gh, tmp_path):
    # Contract: init keeps the full nightly command and adds a selectable command, and the
    # generated app lists only the suites for the selected projects. A missing fast_test,
    # stale script, or wrong project target would break a new app's pull request check.
    # Existing tests check init's full test setting and Python selection, but not this TS path.
    # The real Forge init and generated Node command own the boundary; only Corepack/Nx are
    # stubbed as the external selection provider. No production test seam is needed.
    client, initialized = _fresh_client(repo, gh, tmp_path, "--starter")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    settings = tomllib.loads((client / "forge.toml").read_text(encoding="utf-8"))
    assert settings["test"] == "node scripts/test.mjs --group {group}/{groups}"
    assert settings.get("fast_test") == "node scripts/test.mjs {base} --group {group}/{groups}"
    assert (client / "scripts/affected.mjs").is_file()

    phrase = ("New repos leave `fast_test` unset, except a new starter, whose init writes one for "
              "its own script")
    assert phrase in " ".join((ROOT / "docs/guide.md").read_text(encoding="utf-8").split())
    assert phrase in " ".join(guide_with_references(ROOT / "src/forge/templates/skill.md").split())

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to run the generated TypeScript selection command")
    tools = tmp_path / "selection-tools"
    calls = tmp_path / "nx-calls.jsonl"
    _selection_tools(tools, calls)
    base = repo.git("rev-parse", "HEAD", cwd=client)
    # Package-only Nx projects are shipped by the optional assistant module. Their
    # presence must not break selection for another project. No dependency is installed.
    assistant = client / "libs/assistant"
    shutil.copytree(ROOT / "src/forge/templates/skills/agents/assistant-module/typescript/libs/assistant",
                    assistant)
    package_case = _run_list(node, client, tools, ["web"], base)
    shutil.rmtree(assistant)
    # Newly written library tests must enter the selected check even if the library
    # had no tests, and thus no Nx test target, when the app was first created.
    added_test = client / "libs/auth/server/src/affected-added.test.ts"
    added_test.write_text("import { it } from 'vitest'; it('new failure', () => { throw Error('failed'); });\n",
                          encoding="utf-8")
    repo.git("add", added_test.relative_to(client).as_posix(), cwd=client)
    added_case = _run_list(node, client, tools, ["@app/auth-server"], base)
    repo.git("reset", "-q", "HEAD", "--", added_test.relative_to(client).as_posix(), cwd=client)
    added_test.unlink()
    regressions = []
    if package_case.returncode or "Affected parts: web" not in package_case.stdout:
        regressions.append(package_case.stdout + package_case.stderr)
    selected_tests = [line for line in added_case.stdout.splitlines() if "vitest run" in line]
    if added_case.returncode or not any(
            "affected-added.test.ts" in line or "libs/auth/server/src" in line
            for line in selected_tests):
        regressions.append("New library test was not selected:\n" + added_case.stdout + added_case.stderr)
    assert not regressions, "\n".join(regressions)
    changes = (
        ("apps/web/src/index.css", "\n/* affected selection check */\n", ["web"],
         ("Affected parts: web", "run web:lint", "run web:typecheck", "run web:test",
          "docker compose"), ("run api:test", "test:api", "playwright install", "web:e2e",
                              "playwright test")),
        ("apps/api/src/main.ts", "\n// affected selection check\n", ["api"],
         ("Affected parts: api", "run api:test", "apps/api/vitest.config.ts", "docker compose"),
         ("playwright install", "web:e2e", "playwright test")),
        ("libs/shared/util/src/index.ts", "\n// affected selection check\n",
         ["@app/shared-util", "web"],
         ("Affected parts: @app/shared-util, web", "run @app/shared-util:test",
          "run web:test", "libs/shared/util/src", "apps/web/src"),
         ("run api:test", "playwright install", "web:e2e", "playwright test")),
    )
    for relative, added, affected, expected, absent in changes:
        changed = client / relative
        changed.write_text(changed.read_text(encoding="utf-8") + added, encoding="utf-8")
        listed = _run_list(node, client, tools, affected, base)
        repo.git("checkout", "--", Path(relative).as_posix(), cwd=client)
        assert listed.returncode == 0, listed.stdout + listed.stderr
        output = listed.stdout
        for item in expected:
            assert item in output, (item, output)
        for item in absent:
            assert item not in output, (item, output)
        _assert_browser_selection(client, output, False)
        _assert_no_duplicate_test_inputs(client, output)
        if affected == ["@app/shared-util", "web"]:
            assert output.count("vitest run") == 2, output

    readme = client / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8") + "\nSelection fallback check.\n",
                      encoding="utf-8")
    listed = _run_list(node, client, tools, [], base)
    repo.git("checkout", "--", "README.md", cwd=client)
    assert listed.returncode == 0, listed.stdout + listed.stderr
    for item in ("Affected parts: all", "test:api", "test:hooks"):
        assert item in listed.stdout
    for item in ("test:browser", "playwright install", "playwright test"):
        assert item not in listed.stdout
    _assert_browser_selection(client, listed.stdout, False)
    _assert_no_duplicate_test_inputs(client, listed.stdout)
    full = _run_list(node, client, tools, ["api", "web"], None)
    assert full.returncode == 0, full.stdout + full.stderr
    for item in ("Affected parts: all", "test:api", "test:hooks", "test:browser"):
        assert item in full.stdout
    _assert_browser_selection(client, full.stdout, True)
    _assert_no_duplicate_test_inputs(client, full.stdout)

    manifest = client / "package.json"
    original = manifest.read_bytes()
    manifest.write_bytes(original + b"\n")
    package_change = _run_list(node, client, tools, [], base)
    manifest.write_bytes(original)
    assert package_change.returncode == 0, package_change.stdout + package_change.stderr
    for item in ("Affected parts: all", "test:api", "test:hooks"):
        assert item in package_change.stdout, package_change.stdout
    for item in ("test:browser", "playwright install", "playwright test"):
        assert item not in package_change.stdout, package_change.stdout
    _assert_browser_selection(client, package_change.stdout, False)
    _assert_no_duplicate_test_inputs(client, package_change.stdout)

    # Every library owns its lint target. The three initial test owners also keep
    # their own source filters; the real Vitest file partition is checked live.
    for library in sorted((client / "libs").glob("*/*")):
        package = json.loads((library / "package.json").read_text(encoding="utf-8"))
        relative = library.relative_to(client).as_posix()
        source = next((library / "src").rglob("*.ts"))
        original = source.read_bytes()
        source.write_bytes(original + b"\n// selected library lint\n")
        listed = _run_list(node, client, tools, [package["name"]], base)
        source.write_bytes(original)
        assert listed.returncode == 0, listed.stdout + listed.stderr
        assert f"run {package['name']}:lint" in listed.stdout, listed.stdout
        assert f"eslint {relative}" in listed.stdout, listed.stdout
        if relative in ("libs/core/server", "libs/history/server", "libs/shared/util"):
            assert f"run {package['name']}:test" in listed.stdout, listed.stdout
            assert f"{relative}/src" in listed.stdout, listed.stdout

    logged = [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]
    assert logged and all(
        call[:5] == ["pnpm", "exec", "nx", "show", "projects"]
        and "--affected" in call and "--json" in call
        and f"--base={base}" in call for call in logged
    )

    repo.git("checkout", "--detach", cwd=client)
    gate_env = os.environ | {"PATH": str(tools) + os.pathsep + os.environ["PATH"],
                             "FORGE_NX_PROJECTS": '["web"]'}
    for name, comment in (("apps/web/src/index.css", "/* selection check */"),
                          ("apps/web/index.html", "<!-- selection check -->")):
        base = repo.git("rev-parse", "HEAD", cwd=client)
        with (client / name).open("a", encoding="utf-8") as source:
            source.write(f"\n{comment}\n")
        repo.git("add", name, cwd=client)
        tree = repo.git("write-tree", cwd=client)
        head = repo.git("commit-tree", tree, "-p", base, "-m", "Change one web file", cwd=client)
        repo.git("update-ref", "HEAD", head, cwd=client)
        assert "nx run web:test" in _starter_change_gate(client, gate_env, base)
