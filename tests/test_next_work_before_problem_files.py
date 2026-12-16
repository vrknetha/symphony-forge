import re

import pytest

from test_close import env  # noqa: F401
from test_hotspots import land, opens, seed
from test_spotted import entry

STORY = "FIX-A-LONG-LIST-OF-PROBLEM-FILES-HIDES-FREE"
pytestmark = pytest.mark.platform


def test_1_next_shows_capacity_and_ready_work_before_problem_files(env):
    seed(env, opens())
    started = env.repo.forge("fix", "start", "Give readers a title", "--done", "The page has a title",
                             "--slug", "give-readers-a-title")
    assert started.returncode == 0, started.stderr

    shown = env.repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    report, _, _ = shown.stdout.partition("app.py keeps breaking")
    assert report != shown.stdout
    assert "Next: forge land give-readers-a-title" in report
    assert re.search(r"Free places: [1-9]\d* for builders, [1-9]\d* for tests\.", report)
    assert "Runner's next action: build give-readers-a-title." in report


def test_2_next_groups_generated_guide_notes_at_the_source(env):
    source = "src/forge/templates/skill.md"
    copies = [f"{host}/skills/forge/SKILL.md" for host in (".claude", ".codex")]
    for path in [source, *copies]:
        env.repo.write(path, "Guide text\n")
    seed(env, [entry("bug", path, 1, problem, "worker", item="earlier")
               for path, problem in ((source, "Wrong default"), (copies[0], "Old command"),
                                     (copies[1], "Wrong path"), (copies[1], "Old command"))])

    shown = env.repo.forge("next")
    assert shown.returncode == 0, shown.stderr
    assert f"{source} keeps breaking: 3 noted problems are open there." in shown.stdout
    assert all(path not in shown.stdout for path in copies)
    command = next(line for line in shown.stdout.splitlines()
                   if line.startswith(f'Next: forge fix start "Simplify {source}:'))
    assert all(command.count(problem) == 1 for problem in ("Wrong default", "Old command", "Wrong path"))

    item, _ = env.start_fix(done_when=f"{source} corrects the guide")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stderr
    land(env, "fix/tidy-readme")
    assert f"{source} keeps breaking" not in env.repo.forge("next").stdout
