"""A merge can keep ignore comments that already exist on main."""
import subprocess

import pytest

from test_setup import _fresh_client

STORY = "FIX-THE-SUPPRESSION-CHECK-COMPARES-STAGED-CH"


@pytest.mark.platform
def test_1_merge_checks_only_new_ignore_comments(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    started = repo.forge("fix", "start", "Adjust values", "--done", "Update values",
                         "--kind", "backend", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    folder = tmp_path / "client-fix-adjust-values"
    app = folder / "app.py"
    work = "value = 1\n"
    app.write_text(work, encoding="utf-8")
    repo.git("add", app.name, cwd=folder)
    repo.git("commit", "-qm", "Set value", cwd=folder)

    incoming = "other = load()  # type: ignore\n"
    (client / app.name).write_text(incoming, encoding="utf-8")
    repo.git("add", app.name, cwd=client)
    repo.git("-c", f"core.hooksPath={tmp_path / 'legacy-hooks'}", "commit", "-qm", "Old app",
             cwd=client)
    merge = subprocess.run(["git", "merge", "main"], cwd=folder, capture_output=True, timeout=60)
    assert merge.returncode == 1 and repo.git("ls-files", "-u", app.name, cwd=folder)

    resolved = work + incoming
    app.write_text(resolved + "extra = load()  # type: ignore\n", encoding="utf-8")
    repo.git("add", app.name, cwd=folder)
    commit = ["git", "commit", "-qm", "Keep both values"]
    rejected = subprocess.run(commit, cwd=folder, capture_output=True, text=True, timeout=60)
    assert rejected.returncode != 0
    assert "app.py:3: Add a reason for type: ignore." in rejected.stderr
    assert "app.py:2:" not in rejected.stderr

    app.write_text(resolved, encoding="utf-8")
    repo.git("add", app.name, cwd=folder)
    repo.git("commit", "-qm", "Keep both values", cwd=folder)
    assert repo.git("show", "HEAD:app.py", cwd=folder) == resolved.strip()
