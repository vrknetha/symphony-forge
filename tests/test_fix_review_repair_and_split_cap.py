"""Close gives a fix a repair round and limits the choices on a split fix."""
import pytest

from test_close import Forge, blocked, env, finding  # noqa: F401  # pytest discovers env here
from test_proto_signoff import _client, _decision
from test_simplicity_enforcement import _simpler_finding
from test_two_round_limit import client, note

STORY = "forge-asks-the-owner-to-decide-on-open-p"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("kind", ["Test", "Simpler"])
def test_1_fix_repairs_p1_before_owner_choice(env, kind):
    client(env, False)
    item, where = env.start_fix()
    finding = (note("P1", "Test: The save test passes when saving fails") if kind == "Test"
               else _simpler_finding("P1", "Simpler: delete duplicate save code → use save",
                                     gain=4, work=2, harm=3))
    env.reviews(blocked(finding))
    first = env.close(item)
    assert first.returncode == 1 and finding["title"] in first.stdout
    assert f"Next: forge work {item}" in first.stderr

    env.commit(where, "app.py", "print('save still needs work')\n")
    env.reviews(blocked(finding))
    second = env.close(item)
    assert second.returncode == 1 and finding["title"] in second.stdout
    assert "One more round, split or accept?" in second.stderr
    if kind == "Test":
        assert_client_guides(env)


def test_2_split_fix_cannot_split_again(env):
    client(env, True)
    item, where = env.start_fix()
    finding = note("P0", "Saving loses the basket")
    for attempt in range(2):
        env.commit(where, "app.py", f"print({attempt})\n")
        env.reviews(blocked(finding))
        result = env.close(item)
        assert result.returncode == 1 and finding["title"] in result.stdout
    branches = local_branches(env.repo)
    split = env.close(item, "--resolve", "split", "--reason", "Repair saving separately")
    assert split.returncode == 0, split.stdout + split.stderr
    assert_split_fix_choices(env, branches, finding)
    assert_client_guides(env)


def test_3_signoff_split_fix_cannot_split_again(repo, gh, tmp_path, monkeypatch):
    signoff, answers, _ = _client(repo, tmp_path, monkeypatch)
    _decision(signoff, answers)
    env = Forge(repo, gh, tmp_path)
    gh.respond("pr", "list", stdout="[]")
    gh.respond("pr", "create", stdout="https://github.com/acme/shop/pull/7\n")
    gh.respond("pr", "edit")
    signoff_finding = finding("P1", "Order submission fails")
    signoff_finding["body"] = "Gain 5, Work 2, Harm 3\nThe order cannot be submitted."
    env.reviews(blocked(signoff_finding))
    for _ in range(2):
        stopped = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", cwd=signoff)
        assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert "One more round, split or accept?" in stopped.stderr
    branches = local_branches(repo)
    from test_close import answer_stop
    answer_stop(repo, "client-signoff", "split", kind="signoff", cwd=signoff)
    split = repo.forge("decision", "accept", "client-signoff", "--by", "Ravi", "--resolve", "split",
                       "--reason", "Repair order submission separately", cwd=signoff)
    assert split.returncode == 0, split.stdout + split.stderr
    assert_split_fix_choices(env, branches, finding("P0", "Order submission loses the order"))


def local_branches(repo):
    return set(repo.git("branch", "--format=%(refname:short)").splitlines())


def assert_split_fix_choices(env, branches, finding):
    after = local_branches(env.repo)
    [branch] = after - branches
    child = branch.removeprefix("fix/")
    child_where = env.repo.path.parent / f"{env.repo.path.name}-fix-{child}"
    for attempt in range(2):
        env.commit(child_where, "app.py", f"print('repair {attempt}')\n",
                   "Repair the reported issue\n\nProof list:\n- Done when: check: The issue is resolved")
        env.reviews(blocked(finding))
        result = env.close(child)
        assert result.returncode == 1 and finding["title"] in result.stdout, result.stdout + result.stderr
        if attempt == 0:
            too_early = env.close(child, "--resolve", "split", "--reason", "Split the repair again")
            assert too_early.returncode == 1
            assert f"Next: forge work {child}" in too_early.stderr
    assert "One more round or accept?" in result.stderr
    assert "<more|accept>" in result.stderr
    shown = env.repo.forge("next")
    assert shown.returncode == 0 and f"forge close {child} --resolve <more|accept>" in shown.stdout

    refused = env.close(child, "--resolve", "split", "--reason", "Split the repair again")
    assert refused.returncode == 1 and "already came from a split" in refused.stderr
    assert "<more|accept>" in refused.stderr
    assert local_branches(env.repo) == after
    accepted = env.close(child, "--resolve", "accept", "--reason", "The owner accepts the risk")
    assert accepted.returncode == 0, accepted.stdout + accepted.stderr


def assert_client_guides(env):
    for host in (".claude", ".codex"):
        guide = env.repo.path / host / "skills/forge/close-reference.md"
        text = " ".join(guide.read_text(encoding="utf-8").split())
        assert "goes back to the worker after the first blocked review" in text
        assert "A fix created by splitting review or sign-off findings offers one more round or accept." in text
