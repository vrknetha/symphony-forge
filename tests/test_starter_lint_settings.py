"""New starter clients ship strict lint settings and reject test doubles."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from test_setup import _fresh_client

STORY = "FORGE-FASTCI-1"


@pytest.fixture
def lint_client(repo, gh, tmp_path, request):
    starter = "react" if request.param == "typescript" else request.param
    client, initialized = _fresh_client(repo, gh, tmp_path, "--starter", starter)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    return client


@pytest.mark.parametrize("lint_client", ["typescript", "python"], indirect=True)
def test_1_new_starters_lint_with_every_oxlint_group_as_errors(lint_client):
    source = (lint_client / ".oxlintrc.json").read_text(encoding="utf-8")
    config = json.loads("\n".join(line.split("//")[0] for line in source.splitlines()))
    assert not (lint_client / "eslint.config.mjs").exists()
    package = json.loads((lint_client / "package.json").read_text(encoding="utf-8"))
    assert not any(
        "eslint" in name and name != "eslint-plugin-playwright"
        for section in ("dependencies", "devDependencies")
        for name in package.get(section, {})
    )
    lint_commands = [step.split() for step in package["scripts"]["lint"].split("&&")]
    assert any(command[:1] == ["oxlint"] or command[:4] == ["corepack", "pnpm", "exec", "oxlint"]
               for command in lint_commands)
    assert config["categories"] == dict.fromkeys(
        ("correctness", "suspicious", "pedantic", "perf", "style", "restriction", "nursery"),
        "error",
    )
    assert config["options"]["typeAware"] is True
    assert all(line.partition("//")[2].strip() for line in source.splitlines()
               if '"off"' in line.partition("//")[0])
    assert [plugin for plugin in config["jsPlugins"] if "landmines" in str(plugin)] == [
        {"name": "landmines-testing", "specifier": "@interfere/landmines/testing"},
    ]
    for rule in ("no-test-doubles", "strict-msw", "no-fixed-sleep", "no-unsignaled-poll", "no-flake-masking"):
        setting = config["rules"][f"landmines-testing/{rule}"]
        assert setting == "error" or setting[0] == "error"
    formatting = next(override["rules"] for override in config["overrides"]
                      if {"apps/*/src/**", "libs/*/*/src/**"} <= set(override["files"])
                      and "no-restricted-globals" in override.get("rules", {}))
    severity, *restricted_globals = formatting["no-restricted-globals"]
    assert severity == "error" and "Intl" in {rule["name"] for rule in restricted_globals}
    severity, *properties = formatting["no-restricted-properties"]
    assert severity == "error"
    assert {"toLocaleString", "toLocaleDateString", "toLocaleTimeString", "toFixed"} <= {
        rule["property"] for rule in properties}
    if (lint_client / "apps/api/project.json").is_file():
        assert "@nx/oxlint/boundaries-plugin" in config["jsPlugins"]
        boundary = next(override["rules"]["@nx/enforce-module-boundaries"]
                        for override in config["overrides"]
                        if "@nx/enforce-module-boundaries" in override.get("rules", {}))
        assert {item["sourceTag"] for item in boundary[1]["depConstraints"]} == {
            "type:util", "type:ui", "type:contracts", "type:server", "type:web", "type:api",
            "type:app-web", "scope:shared", "scope:core", "scope:auth", "scope:projects",
            "scope:organisations", "scope:history", "scope:notifications", "scope:mcp", "scope:app",
        }
    else:
        boundary = next(override["rules"]["eslint/no-restricted-imports"]
                        for override in config["overrides"]
                        if "libs/*/web/src/**" in override["files"]
                        and "eslint/no-restricted-imports" in override.get("rules", {}))
        assert boundary[0] == "error"
        assert any({"@app/*-web", "!@app/core-web", "@app/*-server"} <= set(pattern.get("group", []))
                   for pattern in boundary[1]["patterns"])


@pytest.mark.platform
@pytest.mark.skipif(os.environ.get("FORGE_STARTER_LIVE") != "1", reason="requires the live starter")
@pytest.mark.parametrize("lint_client", ["typescript", "python"], indirect=True)
def test_2_a_module_mock_in_a_test_fails_lint(lint_client, tmp_path):
    corepack = shutil.which("corepack")
    assert corepack, "Corepack is required to install the new starter"
    home = tmp_path / "lint-home"
    home.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.lower().startswith(("npm_config_", "pnpm_config_"))}
    env.update(HOME=str(home), USERPROFILE=str(home), XDG_CONFIG_HOME=str(home / "config"),
               npm_config_store_dir=str(tmp_path.parent / "starter-downloads" / "pnpm-store"),
               COREPACK_HOME=str(tmp_path.parent / "starter-downloads" / "corepack"),
               NX_DAEMON="false")

    def pnpm(*args):
        return subprocess.run([corepack, "pnpm", *args], cwd=lint_client, env=env,
                              capture_output=True, text=True, timeout=600,
                              shell=sys.platform == "win32")

    installed = pnpm("install", "--frozen-lockfile")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    (lint_client / "apps/web/e2e/render-check.spec.ts").write_text(
        "import { test } from '@playwright/test';\n"
        "import { checkScreen } from '../../../.forge/design/render-check.mjs';\n\n"
        "test('renders orders', async ({ page }) => {\n"
        "  await checkScreen(page, { name: 'orders', path: '/orders' });\n"
        "});\n",
        encoding="utf-8",
    )
    clean = pnpm("run", "lint")
    assert clean.returncode == 0, clean.stdout + clean.stderr

    probe = lint_client / "apps/web/src/no-assertion-vitest.test.ts"
    probe.write_text("import { test } from 'vitest';\n\ntest('no assertion', () => {});\n", encoding="utf-8")
    blocked = pnpm("run", "lint")
    probe.unlink()
    output = blocked.stdout + blocked.stderr
    assert blocked.returncode != 0
    assert "expect-expect" in output
    assert probe.name in output
    probe = lint_client / "apps/web/e2e/no-assertion-playwright.spec.ts"
    probe.write_text(
        "import { test } from '@playwright/test';\n\n"
        "test('no assertion', async ({ page }) => { await page.title(); });\n",
        encoding="utf-8",
    )
    blocked = pnpm("run", "lint")
    probe.unlink()
    output = blocked.stdout + blocked.stderr
    assert blocked.returncode != 0, f"{probe.name} passed lint"
    assert "expect-expect" in output
    assert probe.name in output
    (lint_client / "mock-probe.test.ts").write_text(
        "import { vi } from 'vitest';\nvi.mock('./anything');\n", encoding="utf-8",
    )
    blocked = pnpm("run", "lint")
    assert blocked.returncode != 0
    assert "landmines-testing(no-test-doubles)" in blocked.stdout + blocked.stderr
