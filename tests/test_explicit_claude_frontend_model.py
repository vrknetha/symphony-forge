"""An explicit Claude family choice uses the models for the work rounds."""

from test_codex_worker import _codex_repo, sdk_data  # noqa: F401
from test_story import prototype_design
from test_task import story
from test_worker import calls, install_claude

STORY = "forge-gives-the-frontend-role-s-design-m"


def test_1_explicit_claude_frontend_uses_build_fix_and_item_model_settings(repo, monkeypatch, sdk_data):
    _codex_repo(repo, monkeypatch, sdk_data, start_task=False)
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\nstage = "prototype"\n'
               'workers = "codex"\n'
               '\n[models.design.claude]\nmodel = "design-sonnet"\neffort = "xhigh"\n'
               '\n[models.build.claude]\nmodel = "build-opus"\neffort = "high"\n'
               '\n[models.fix.claude]\nmodel = "fix-sonnet"\neffort = "medium"\n')
    prototype_design(repo)
    repo.git("add", "forge.toml", "docs/decisions/0001-prototype-design.md")
    repo.git("commit", "-qm", "Set Claude models for each round")
    repo.git("push", "-q", "origin", "main")
    story(repo)
    repo.git("merge", "-q", "--no-edit", "story/BOARD")
    repo.git("push", "-q", "origin", "main")
    started = repo.forge("task", "start", "BOARD/PAGE", "--tool", "claude")
    assert started.returncode == 0, started.stdout + started.stderr
    log = install_claude(repo)

    folder = repo.path.parent / f"{repo.path.name}-BOARD-PAGE"
    preview = repo.forge("next", cwd=folder)
    built = repo.forge("work", "BOARD/PAGE")
    assert built.returncode == 0, built.stdout + built.stderr
    first = calls(log)[0]
    assert (first["options"]["model"], first["options"]["effort"]) == ("build-opus", "high")
    assert "selected builder family" in built.stdout
    assert "model from forge.toml [models.build.claude]" in built.stdout
    assert "model from forge.toml [models.build.claude]" in preview.stdout, preview.stdout

    local = repo.write("forge.local.toml", '[models.fix.claude]\nmodel = "local-fix"\neffort = "low"\n')
    fixed = repo.forge("work", "BOARD/PAGE")
    assert fixed.returncode == 0, fixed.stdout + fixed.stderr
    assert (calls(log)[-1]["options"]["model"], calls(log)[-1]["options"]["effort"]) == ("local-fix", "low")
    assert "model from forge.local.toml [models.fix.claude]" in fixed.stdout

    local.unlink()
    settings = folder / "forge.toml"
    settings.write_text(settings.read_text("utf-8").replace('model = "fix-sonnet"', 'model = "item-fix"'),
                        encoding="utf-8")
    repo.git("commit", "-qam", "Set the item model", cwd=folder)
    repaired = repo.forge("work", "BOARD/PAGE")
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert (calls(log)[-1]["options"]["model"], calls(log)[-1]["options"]["effort"]) == ("item-fix", "medium")
    assert "model from forge.toml [models.fix.claude]" in repaired.stdout
