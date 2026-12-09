"""The upgrade Next line must give the manual drain steps before the command."""
import pytest

STORY = "workers-are-told-to-skip-settings-edits"


@pytest.mark.parametrize("pin,target,drain", [
    ("v1.2.50", "v1.2.52", True),
    ("v1.2.51", "v1.2.53", True),
    ("v1.2.52", "v1.2.53", False),
])
def test_2_next_places_required_runner_drain_before_upgrade(repo, gh, pin, target, drain):
    repo.write("forge.toml", f'version = "{pin}"\n')
    repo.pypi(target.removeprefix("v"))
    shown = repo.forge("next")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    line, = (line for line in shown.stdout.splitlines()
             if line.startswith("Next: ") and f"forge upgrade {target}" in line)
    if drain:
        steps = ("FORGE_NO_RUNNER=1", "Stop the background runner", "forge lanes",
                 "no active work", f"forge upgrade {target}")
        positions = [line.index(step) for step in steps]
        assert positions == sorted(positions)
    else:
        assert line == f"Next: forge upgrade {target}"
