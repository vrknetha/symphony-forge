"""The generated pull request workflow groups small selections by recorded runtime."""
import json

import pytest

from test_close import env  # noqa: F401
from test_small_pull_request_tests import base_commit, classify, configure, suite  # noqa: F401

STORY = "small-selection-mode-sends-all-selected"


@pytest.mark.parametrize("changed_seconds,one_group", [(239, "true"), (240, "false"), (None, "false")],
                         ids=["under-eight-minutes", "eight-minutes", "missing-time"])
def test_1_small_selection_uses_one_group_only_with_a_short_estimate(
        env, suite, monkeypatch, changed_seconds, one_group):
    configure(env, "ci", "small")
    durations = {"tests/test_core_0.py::test_value": 120,
                 "tests/test_core_1.py::test_value": 120,
                 "tests/test_core_1.py::test_other": 600,
                 "tests/test_core_2.py::test_value": 600}
    env.repo.write("tests/test_core_1.py", "def test_value():\n    pass\n\ndef test_other():\n    pass\n")
    if changed_seconds is not None:
        durations["tests/test_core_3.py::test_value"] = changed_seconds
    env.repo.write(".test_durations", json.dumps(durations))
    base_commit(env)
    _, where = env.start_fix({"tests/test_core_3.py": "def test_value():\n    assert 2 > 0\n"})
    env.commit(where, "tests/test_core_3.py", "def test_value():\n    assert 3 > 0\n",
               "Update the test\n\nProof list:\n- Done when: tests/test_core_1.py::test_value (reuse)\n"
               "- Done when: tests/test_core_3.py (reuse)")
    routing = classify(env, where)
    assert routing["one-group"] == one_group
    groups = 1 if routing["one-group"] == "true" else 6
    monkeypatch.setenv("FORGE_GROUPS", str(groups))
    for group in range(1, groups + 1):
        monkeypatch.setenv("FORGE_GROUP", str(group))
        checked = env.repo.forge("test", "--change", cwd=where)
        assert checked.returncode == 0, checked.stdout + checked.stderr
    assert sorted(suite.read_text("utf-8").splitlines()) == [
        "tests/test_core_0.py::test_value",
        "tests/test_core_1.py::test_value",
        "tests/test_core_3.py::test_value",
    ]
