"""Doctor and sync name faster checks without changing a client repo."""
from __future__ import annotations

import json

import pytest

from test_setup import _fresh_client, doctor_sdks  # noqa: F401

STORY = "FORGE-FASTCI-1"
pytestmark = pytest.mark.usefixtures("isolated_codex_home")


@pytest.mark.parametrize("init_args,linter,expected", [
    ((), "eslint", "Faster lint: Oxlint can replace ESLint here."),
    ((), "oxlint", "Honest tests: the landmines testing rules can stop mocks, fixed sleeps and retries in tests here."),
    (("--starter",), None, None),
    (("--starter", "python"), None, None),
], ids=("plain-eslint", "plain-oxlint", "typescript-starter", "python-starter"))
def test_3_doctor_and_sync_name_only_faster_checks_the_repo_lacks(repo, gh, tmp_path, doctor_sdks,
                                                                   isolated_codex_home, init_args,
                                                                   linter, expected):
    client, initialized = _fresh_client(repo, gh, tmp_path, *init_args)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    gh.respond("auth", "status")
    (isolated_codex_home / "config.toml").write_text(
        f'[projects.{json.dumps(str(client))}]\ntrust_level = "trusted"\n', encoding="utf-8")

    if linter is None:
        checked = repo.forge("doctor", cwd=client)
        output = checked.stdout + checked.stderr
        assert checked.returncode == 0, output
        for line in ("Faster type checks:", "Faster lint:", "Honest tests:"):
            assert line not in output, output
        return

    package = {
        "name": "client",
        "private": True,
        "devDependencies": {
            "typescript": "^5.9.3",
            linter: "9.38.0" if linter == "eslint" else "1.94.0",
        },
    }
    package_path = client / "package.json"
    package_path.write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
    repo.git("add", "package.json", cwd=client)
    repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
             "commit", "-m", "Add the client package manifest", cwd=client)
    package_before = package_path.read_bytes()
    settings = client / "forge.toml"
    settings_before = settings.read_bytes()
    expected_lines = [
        "Faster type checks: TypeScript 7's native compiler can replace TypeScript 5.9.3 here.",
        expected,
    ]
    absent_lines = [
        "Faster lint: Oxlint can replace ESLint here." if linter == "oxlint"
        else "Honest tests: the landmines testing rules",
    ]

    for command in ("doctor", "sync"):
        done = repo.forge(command, cwd=client)
        output = done.stdout + done.stderr
        assert done.returncode == 0, output
        for line in expected_lines:
            assert line in output, output
        for line in absent_lines:
            assert line not in output, output
        assert package_path.read_bytes() == package_before
        assert settings.read_bytes() == settings_before
        assert repo.git("status", "--porcelain", cwd=client) == ""


def test_4_sync_ships_owner_approval_and_fix_guidance(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("checkout", "-b", "fix/suggestions-guide", cwd=client)

    guide_paths = [client / host / "skills/forge/SKILL.md" for host in (".claude", ".codex")]
    for guide_path in guide_paths:
        guide_path.unlink()

    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for guide_path in guide_paths:
        assert guide_path.is_file(), guide_path
        guide = " ".join(guide_path.read_text("utf-8").split())
        assert "## Faster checks for an existing app" in guide, guide_path
        assert ("These lines are advice only. Ask the owner before changing the app, then apply each "
                "agreed change in one fix.") in guide, guide_path
