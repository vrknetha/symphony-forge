"""The first build step uses the command that takes the item through close."""
from conftest import ROOT
from test_task import story

STORY = "FORGE-LANDDEFAULT-1"


def test_1_started_task_and_fix_name_land(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-qm", "Configure Forge")
    story(repo)
    repo.git("merge", "-q", "--ff-only", "story/BOARD")
    repo.git("push", "-q", "origin", "main")
    for item, args in (
        ("BOARD/PAGE", ("task", "start", "BOARD/PAGE")),
        ("greet-readers", ("fix", "start", "Greet readers", "--done", "The readme greets readers")),
    ):
        started = repo.forge(*args)
        assert started.returncode == 0, started.stdout + started.stderr
        assert f"Next: forge land {item}" in started.stdout.splitlines()
        shown = repo.forge("next")
        assert shown.returncode == 0, shown.stdout + shown.stderr
        assert f"Next: forge land {item}" in [line.split("  # ", 1)[0]
                                              for line in shown.stdout.splitlines()], shown.stdout


def test_2_shipped_instructions_leave_started_work_to_the_runner():
    templates = ROOT / "src/forge/templates"
    guide = (templates / "skill.md").read_text(encoding="utf-8")
    instructions = (templates / "adapters/AGENTS.md").read_text(encoding="utf-8")
    # Start still prints a recovery command. The coordinator leaves routine runs to Forge.
    assert '| "Build it" | Let the runner build and check the started item' in guide
    assert "Leave routine builds and close checks to the runner." in " ".join(instructions.split())
