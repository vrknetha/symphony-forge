"""A continued builder runs the command it received and repairs a real failure.

Prompt tests cannot detect a command that selects earlier work or misses the
broken price. Use the native host boundary and real Git and pytest throughout.
"""
import json
import re

from test_round_test_command import _python, _receipt_test
from test_work_rounds_merge_default import (  # noqa: F401 -- pytest resolves the fixture chain by name
    ITEM, _advance, _handout, client, env, rounds,
)

STORY = "FORGE-ROUNDTEST-1"


def test_3_repair_reruns_the_same_round_check_before_handback(rounds, monkeypatch, tmp_path):
    environment, remote, where, host = rounds
    repo = environment.repo
    _python(repo)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    config = (repo.path / "forge.toml").read_text("utf-8")
    repo.write("app/pyproject.toml", '[tool.pytest.ini_options]\npythonpath = ["."]\n')
    repo.write("app/shop.py", "VALUE = 1\n")
    repo.write("app/tests/test_shop.py", "from shop import VALUE\n\ndef test_price():\n    assert VALUE > 0\n")
    _advance(environment, remote, "forge.toml", config + 'test = "python -m pytest app/tests -q"\n'
             'fast_test = "forge test --pytest {base}"\n')

    number, _ = _handout(host)
    outside = tmp_path / "outside-round"
    earlier = environment.commit(where, "app/tests/test_old.py", _receipt_test(outside, "earlier"))
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: The earlier work is committed.")
    assert handed.returncode == 0, handed.stdout + handed.stderr
    record = f".factory/fixes/{ITEM}.json"
    state = json.loads((where / record).read_text("utf-8"))
    state.update(status="fixing", tests="Repair the price calculation.")
    environment.commit(where, record, json.dumps(state))
    incoming = _advance(environment, remote, "app/tests/test_new.py", _receipt_test(outside, "incoming"))
    number, brief = _handout(host)
    assert "The earlier brief in this conversation still applies" in brief
    command = re.search(r"forge (test --round [0-9a-f]{40})", brief)[1].split()
    base = command[-1]
    assert base == repo.git("rev-parse", "HEAD", cwd=where)
    for parent in (earlier, incoming):
        assert repo.git("merge-base", parent, base, cwd=where) == parent

    environment.commit(where, "app/shop.py", "VALUE = 0\n")
    failed = repo.forge(*command, cwd=where)
    assert failed.returncode != 0 and "test_price" in failed.stdout and "1 failed" in failed.stdout
    environment.commit(where, "app/shop.py", "VALUE = 20\n")
    passed = repo.forge(*command, cwd=where)
    assert passed.returncode == 0 and "1 passed" in passed.stdout, passed.stdout + passed.stderr
    assert not outside.exists()
    handed = host.forge("handback", ITEM, "--round", number, "--subagent", "w1",
                        input="Report: Repaired the price and reran the round check.")
    assert handed.returncode == 0, handed.stdout + handed.stderr
    assert f"Accepted the report for {ITEM}, round {number}." in handed.stdout
