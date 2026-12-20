"""Real Git merges and Forge commands own recovery. The session fixture supplies the builder."""
import subprocess

import pytest

from test_work_rounds_merge_default import ITEM, _advance, _handout, rounds  # noqa: F401
from test_conflicting_pull_requests_stop_check_waits import client  # noqa: F401
from test_close import env  # noqa: F401

STORY = "forge-treats-an-unfinished-merge-as-ordi"


@pytest.mark.parametrize("finish", [True, False])
def test_1_same_builder_gets_one_merge_follow_up(rounds, finish):
    environment, remote, where, host = rounds
    repo = environment.repo
    environment.commit(where, "shared.txt", "Builder text\n")
    incoming = _advance(environment, remote, "shared.txt", "Incoming text\n")
    number, _ = _handout(host)
    merge = subprocess.run(["git", "merge", "--no-edit", incoming], cwd=where, capture_output=True)
    assert merge.returncode == 1
    assert repo.git("diff", "--name-only", "--diff-filter=U", cwd=where) == "shared.txt"

    def handback():
        return host.forge("handback", ITEM, "--round", number, "--subagent", "builder",
                          input="Report: The builder has ended its turn.")

    follow = handback()
    assert follow.returncode == 0, follow.stdout + follow.stderr
    assert "Send this to subagent builder" in follow.stdout
    assert "resolve the merge conflicts" in follow.stdout.lower()
    assert "forge test" in follow.stdout
    assert "commit the merge" in follow.stdout.lower()
    if finish:
        environment.commit(where, "shared.txt", "Builder text\nIncoming text\n")
        repo.git("merge-base", "--is-ancestor", incoming, "HEAD", cwd=where)
    ended = handback()
    assert "Send this to subagent" not in ended.stdout
    if finish:
        assert ended.returncode == 0, ended.stdout + ended.stderr
        assert repo.git("status", "--porcelain", cwd=where) == ""
    else:
        assert ended.returncode == 1
        assert "merge is still open" in ended.stderr
        assert "shared.txt" in ended.stderr
        assert f"Next: forge work {ITEM}" in ended.stderr


def test_2_land_stops_before_loading_an_open_merge_and_work_hands_it_to_the_builder(rounds):
    environment, remote, where, host = rounds
    repo = environment.repo
    settings = (where / "forge.toml").read_text("utf-8")
    environment.commit(where, "forge.toml", settings + '# Builder\n')
    incoming = _advance(environment, remote, "forge.toml", settings + '# Incoming\n')
    merge = subprocess.run(["git", "merge", "--no-edit", incoming], cwd=where, capture_output=True)
    assert merge.returncode == 1
    assert repo.git("diff", "--name-only", "--diff-filter=U", cwd=where) == "forge.toml"

    for checkout in (repo.path, where):
        refused = host.forge("land", ITEM, cwd=checkout)
        assert refused.returncode == 1
        assert f"Next: forge work {ITEM}" in refused.stderr
        assert "forge.toml" in refused.stderr and "merge is still open" in refused.stderr

    number, brief = _handout(host)
    assert "resolve the merge conflicts" in brief.lower()
    assert "commit the merge" in brief.lower()
    assert repo.git("rev-parse", "MERGE_HEAD", cwd=where) == incoming
    environment.commit(where, "forge.toml", settings + '# Incoming\n')
    ended = host.forge("handback", ITEM, "--round", number, "--subagent", "builder",
                       input="Report: The merge is committed.")
    assert ended.returncode == 0, ended.stdout + ended.stderr
    assert repo.git("merge-base", incoming, "HEAD", cwd=where) == incoming
