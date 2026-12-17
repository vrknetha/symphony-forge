"""The owner's acceptance dismisses the latest findings and carries on after changes."""
import shutil
from pathlib import Path

import pytest

from test_close import STORY_DOC, blocked, body, env, finding, folded_findings  # noqa: F401  # env is a pytest fixture
from test_close_keeps_reviews_for_unchanged_branch_diffs import client
from test_hotspot_stop import saved, seed
from test_setup import _fresh_client

STORY = "the-owner-s-review-loop-choice-often-can"


def _stop_with_remaining_findings(env):
    seed(env, "src/a.py")
    item, where = env.start_task()
    if not (where / "plans/SHOP.md").exists():
        env.commit(where, "plans/SHOP.md", STORY_DOC)
    safe = finding("P1", "Already proved safe", "src/a.py")
    env.reviews(blocked(safe))
    assert env.close(item).returncode == 1
    assert env.close(item, "--dismiss", "1", "--because", "src/a.py:1 Proven safe").returncode == 0
    env.commit(where, "app.py", "print(2)\n")
    # A new P0 at review two stops; the dismissal's cited line stays intact.
    env.commit(where, "src/a.py", "pass\nprint(2)\n")
    env.reviews(blocked(safe, {**finding("P0", "Remaining defect", "src/a.py", line=2), "body": "Gain 5, Work 1, Harm 4\nEvidence for the remaining defect."},
                        finding("P2", "Remaining advice", "app.py")))
    assert env.close(item).returncode == 1
    assert saved(where, item)["status"] == "hotspot"
    return item, where


@pytest.mark.parametrize("previous", [False], ids=["new"])
@pytest.mark.parametrize("drift", ["code", "default", "records"])
def test_1_owner_accept_dismisses_every_remaining_finding_and_carries_on(env, previous, drift):
    # The amended contract makes the owner's choice authoritative even after changes.
    # Advice remains a finding; prior evidence dismissals keep their own reason.
    client(env, previous)
    item, where = _stop_with_remaining_findings(env)
    if drift == "default":
        # Move main independently; merging the review commit would absorb the whole task.
        env.commit(env.repo.path, "NEWS.md", "Other work landed\n")
        env.repo.git("push", "-q", "origin", "main")
    elif drift == "code":
        env.commit(where, "app.py", "print('changed after review')\n")
    else:
        env.commit(where, ".factory/owner-note.txt", "Owner reviewed the remaining risk\n")
    before = len(env.review_calls())
    reason = "Owner accepts the remaining risk"
    result = env.close(item, "--resolve", "accept", "--reason", reason)
    assert result.returncode == 0, result.stdout + result.stderr
    result = env.close(item)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Ready:" in result.stdout
    assert len(env.review_calls()) == before
    shown = folded_findings(body(env.gh_calls("pr", "edit")[-1]))
    line = next(line for line in shown.splitlines() if "Already proved safe" in line)
    assert "dismissed because src/a.py:1 Proven safe" in line
    line = next(line for line in shown.splitlines() if "Remaining defect" in line)
    assert "dismissed because" in line and reason in line
    # Advice in this last review is accepted too; only prior evidence keeps its original reason.
    line = next(line for line in shown.splitlines() if "Remaining advice" in line)
    assert "dismissed because Human accepted the remaining finding: " + reason in line
    checked = env.repo.forge("hook", "pr-check", "--base", "origin/main", "--head", "HEAD",
                             "--branch", "task/SHOP-T1", cwd=where)
    assert checked.returncode == 0, checked.stdout + checked.stderr


@pytest.mark.parametrize("previous", [False], ids=["init"])
def test_5_clients_receive_the_choice_and_clean_review_rules(repo, gh, tmp_path, previous):
    if previous:
        shutil.copytree(Path(__file__).parent / "fixtures/adopted-v1.2.2/client",
                        repo.path, dirs_exist_ok=True)
        repo.git("checkout", "-q", "-b", "fix/choice-guide")
        version = repo.forge("--version").stdout.split()[-1]
        config = (repo.path / "forge.toml").read_text()
        repo.write("forge.toml", config.replace('version = "v1.2.2"', f'version = "{version}"'))
        folder, result = repo.path, repo.forge("sync")
    else:
        folder, result = _fresh_client(repo, gh, tmp_path)
    assert result.returncode == 0, result.stderr
    for host in (".codex", ".claude"):
        text = " ".join((folder / host / "skills/forge/run-reference.md").read_text(encoding="utf-8").split())
        assert "every remaining finding" in text
        assert "owner's reason" in text
        assert "Close saves the choice and returns while checks run." in text
        assert "A merge of the default branch or a clean review does not clear it." in text
