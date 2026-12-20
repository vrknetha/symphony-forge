"""Client commit hooks report new suppressions at their staged locations."""
import subprocess

import pytest

from test_setup import _fresh_client

STORY = "FIX-AGENTS-CAN-COMMIT-COMMENTS-THAT-SILENTLY"


@pytest.mark.platform
@pytest.mark.parametrize("refresh", [False, True], ids=["init", "upgrade-sync"])
def test_1_commit_reports_only_added_suppressions(repo, gh, tmp_path, refresh):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    app = client / "app with spaces.py"
    old = "# ruff: noqa\nvalue = 1\n"
    app.write_text(old, encoding="utf-8")
    repo.git("add", app.name, cwd=client)
    repo.git("-c", f"core.hooksPath={tmp_path / 'legacy-hooks'}", "commit", "-qm", "Old app",
             cwd=client)
    repo.git("-c", f"core.hooksPath={tmp_path / 'legacy-hooks'}", "push", "origin", "main",
             cwd=client)
    started = repo.forge("fix", "start", "Adjust app values", "--done", "Update app values",
                         "--kind", "backend", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    folder = tmp_path / "client-fix-adjust-app-values"
    if refresh:
        synced = repo.forge("sync", cwd=folder)
        assert synced.returncode == 0, synced.stdout + synced.stderr

    app = folder / app.name
    web = folder / "web.tsx"
    app.write_text(old + "typed = 2  # type: ignore[assignment]\n"
                   "named = 3  # noqa: F821\n"
                   "first = load()  # type: ignore[assignment]  # noqa: F821\n"
                   "second = load()  # noqa: F821  # type: ignore[assignment]\n"
                   "## noqa: F401\n"
                   "# - # type: ignore\n"
                   "mixed = load()  # type: ignore -- The loader sets the type. # noqa: F821\n",
                   encoding="utf-8")
    web.write_text(
        "// @ts-expect-error\n"
        "/* oxlint-disable-next-line no-console */\n"
        "// eslint-disable-next-line @nx/enforce-module-boundaries -- Legacy service.\n"
        "{/* impeccable-disable-next-line contrast */}\n"
        "// eslint-disable-next-line -- Legacy service.\n"
        "/* eslint-disable no-console,\n"
        "   @nx/enforce-module-boundaries -- Legacy output and service. */\n"
        "// oxlint-disable-next-line eslint/no-restricted-imports -- Legacy imports.\n"
        "// oxlint-disable-next-line eslint/no-restricted-modules -- Legacy imports.\n"
        "// oxlint-disable-next-line typescript/no-restricted-imports -- Legacy imports.\n"
        "// eslint-disable-next-line @typescript-eslint/no-restricted-imports -- Legacy imports.\n"
        "// eslint-disable-next-line no-console # Legacy output.\n"
        "// eslint-disable-next-line no-console # @nx/enforce-module-boundaries\n"
        "// oxlint-disable-next-line , -- Legacy output.\n"
        "{/* impeccable-disable-next-line contrast # Sample colors. */}\n",
        encoding="utf-8",
    )
    repo.git("add", app.name, web.name, cwd=folder)
    app.write_text(old + "unstaged = 3  # noqa\n", encoding="utf-8")
    commit = ["git", "commit", "-qm", "Update app values"]
    rejected = subprocess.run(commit, cwd=folder, capture_output=True, text=True, timeout=60)
    assert rejected.returncode != 0, rejected.stdout + rejected.stderr
    expected = {
        *(f"{app.name}:{line}: Add a reason for type: ignore." for line in (3, 5, 6, 8)),
        *(f"{app.name}:{line}: Add a reason for noqa." for line in (4, 5, 6, 7, 9)),
        *(f"web.tsx:{line}: Keep module boundary checks on." for line in (3, 5, 6, 8, 9, 10, 11, 13, 14)),
        "web.tsx:1: Add a reason for @ts-expect-error.",
        "web.tsx:2: Add a reason for oxlint-disable-next-line.",
        "web.tsx:4: Add a reason for impeccable-disable-next-line.",
        "web.tsx:12: Add a reason for eslint-disable-next-line.",
        "web.tsx:15: Add a reason for impeccable-disable-next-line.",
    }
    diagnostics = {line for line in rejected.stderr.splitlines()
                   if line.startswith((f"{app.name}:", "web.tsx:"))}
    assert diagnostics == expected

    app.write_text("value = 1\n"
                   "named = 3  # noqa: F821  # The framework injects the name.\n"
                   "stacked = load()  # type: ignore # Stub lacks types. # noqa: F821 -- Injected name.\n",
                   encoding="utf-8")
    web.write_text(
        "// @ts-expect-error: The library types omit this overload.\n"
        "/* oxlint-disable-next-line no-console -- Print the command result. */\n"
        "{/* impeccable-disable-next-line contrast: The preview uses sample colors. */}\n"
        'const sample = "// @ts-ignore";\n',
        encoding="utf-8",
    )
    repo.git("add", app.name, web.name, cwd=folder)
    app.write_text("# type: ignore\n", encoding="utf-8")
    accepted = subprocess.run(commit, cwd=folder, capture_output=True, text=True, timeout=60)
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr
