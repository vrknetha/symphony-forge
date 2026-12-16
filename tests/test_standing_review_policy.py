"""One standing permission buys one functional repair round through close."""
import json
import sys
from pathlib import Path

import pytest

from test_close import CLEAN, STORY_DOC, blocked, env  # noqa: F401
from test_land import land, _workers  # noqa: F401
from test_two_round_limit import client, note
from test_worker import calls, install_claude

STORY = "FIX-STANDING-OWNER-POLICY"


@pytest.mark.parametrize("enabled", [False, True])
def test_1_standing_policy_grants_one_round_for_a_lower_required_functional_finding(env, enabled):
    client(env, False)
    path = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", f"auto_more_round = {str(enabled).lower()}\n" + path.read_text("utf-8"))
    env.repo.git("push", "-q", "origin", "main")
    entry = note("P1", "Not done: The readme opens with a greeting")
    entry["body"] += "\n  Raise: Functional"
    ordinary = note("P1", "Saving loses quantities")
    ordinary["body"] += "\nRaise: Functional"
    env.reviews(blocked(entry, ordinary))
    item, where = env.start_fix()
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert "Named follow-up at the round limit" in first.stdout
    assert "Applied the owner's policy" not in first.stdout
    if not enabled:
        refused = env.close(item, "--dismiss", "1", "--because", "app.py:1 The builder says it works")
        assert refused.returncode == 1
        assert "A P0 or required finding needs a repair or the owner's choice." in refused.stderr
    env.commit(where, "app.py", "print('repair the greeting')\n")
    second = env.close(item)
    assert second.returncode == 1, second.stdout + second.stderr
    if not enabled:
        assert "One more round, split or accept?" in second.stderr
        return
    assert "Applied the owner's policy: one more round for functional findings." in second.stdout
    assert "One more round, split or accept?" not in second.stderr
    again = env.close(item)
    assert "One more round, split or accept?" not in again.stderr
    assert "Applied the owner's policy" not in again.stdout
    env.commit(where, "app.py", "print('repair the greeting again')\n")
    third = env.close(item)
    assert "One more round, split or accept?" in third.stderr
    assert "Applied the owner's policy" not in third.stdout


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("local_red", [False, True], ids=["review-only", "local-tests-red"])
def test_2_land_runs_the_policy_round_after_its_normal_repair(land, monkeypatch, queued, local_red):
    # Land owns dispatch and queue limits, which a close-only test cannot reach.
    # A grant must dispatch once after the ordinary repair. No new test seam is needed.
    env = land
    path = env.repo.path / "forge.toml"
    settings = "auto_more_round = true\n"
    if local_red:
        command = f'"{Path(sys.executable).as_posix()}" client-tests.py'
        settings += f'test_place = "local"\nfast_test = {json.dumps(command)}\n'
        env.commit(env.repo.path, "client-tests.py",
                   "from pathlib import Path\n"
                   "if Path('work-1.txt').exists() and not Path('work-2.txt').exists():\n"
                   "    raise SystemExit('The first repair breaks local tests.')\n")
    env.commit(env.repo.path, "forge.toml", settings + path.read_text("utf-8"))
    env.repo.git("push", "-q", "origin", "main")
    entry = note("P1", "Not done: A shopper can save a basket")
    entry["body"] += "\nRaise: Functional"
    item, where = env.start_approved_task(STORY_DOC)
    if queued:
        env.reviews(blocked(entry))
        early = env.close(item)
        assert "The review left serious findings open" in early.stderr
        env.commit(where, "work-1.txt", "worked\n", "First repair")
        monkeypatch.setenv("FORGE_LAND_QUEUED", "1")
        monkeypatch.setenv("FORGE_LAND_ROUNDS", "1")
    env.reviews(blocked(entry), CLEAN) if queued else env.reviews(blocked(entry), blocked(entry), CLEAN)
    done = env.repo.forge("land", item)
    if local_red:
        assert "The first repair breaks local tests." in done.stdout
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Applied the owner's policy: one more round for functional findings." in done.stdout
    assert len(_workers(env)) == (1 if queued else 2)
    assert "The owner's policy authorized this repair round." in _workers(env)[-1]["brief"]
    assert "is ready; a human merges" in done.stdout
