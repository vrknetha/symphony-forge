"""A stopped review loop needs a recorded human choice before another close or land."""
STORY = "the-review-loop-stop-pauses-only-one-clo"

import shutil
import re
from pathlib import Path

import pytest

from test_close import CLEAN, ROOT, STORY_DOC, blocked, body, env, finding  # noqa: F401
from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
from test_hotspot_stop import saved, seed
from test_setup import _fresh_client

GUIDANCE = (
    "Land prints the owner's question, open findings and failing checks, then exits with status 3 (needs a choice)."
)


def stopped(env, kind="task"):
    seed(env, "src/a.py")
    # A task's plan row may hold markdown and paths; its question names it in plain words.
    doc = STORY_DOC.replace("Shoppers can save their basket with one click",
                            "Shoppers can **save** their basket at `app.py:3` with one click")
    item, where = env.start_approved_task(doc) if kind == "task" else env.start_fix()
    # An open P0 stops the item after its second review.
    final_round = 2
    for number in range(1, final_round + 1):
        env.reviews(blocked({**finding("P0", "Round 1 defect", "src/a.py"),
                             "body": "Gain 5, Work 1, Harm 5\nCase: normal use - Normal saves lose the basket."}))
        env.commit(where, "app.py", f"print({number})\n")
        env.commit(where, "src/a.py", f"pass  # review round {number}\n")
        result = env.close(item)
        assert result.returncode == 1, result.stdout + result.stderr
    if kind == "task":
        assert ("Save a basket (part of Shoppers can save a basket): "
                "Shoppers can save their basket with one click") in result.stderr
    if "/" in item:
        assert f"Review round {final_round}" in result.stderr and "Forge stopped" in result.stderr
    else:
        assert "reached the round limit with open findings, so Forge stopped." in result.stderr
    assert "Round 1 defect" in result.stderr
    assert "One more round, split or accept?" in result.stderr
    assert (f'Next: forge close {item} --resolve <more|split|accept> '
            '--reason "<human\'s choice>"') in result.stderr
    return item, where


@pytest.mark.parametrize("kind", ["fix", "task", "fix-claude"])
def test_1_close_and_land_wait_for_the_human_choice(env, tmp_path, monkeypatch, kind):
    # The legacy setting still loads, but every review stop waits for the owner.
    toml = env.repo.path / "forge.toml"
    env.commit(env.repo.path, "forge.toml", toml.read_text("utf-8") + 'stop_default = "off"\n')
    env.repo.git("push", "-q", "origin", "main")
    if kind == "fix-claude":
        _claude_only(tmp_path, monkeypatch, env.repo.bin,
                     (ROOT / "tests/stubs/autoreview").read_text())
    item, where = stopped(env, kind)
    for call in env.review_calls():
        # With tools absent, both chooses Codex when installed and Claude otherwise.
        expected = "claude" if kind == "fix-claude" else "codex"
        assert call["args"][call["args"].index("--engine") + 1] == expected
    before = len(env.review_calls())
    env.commit(where, "app.py", "print('changed after stop')\n")
    head = env.repo.git("rev-parse", "HEAD", cwd=where)
    env.reviews(CLEAN)
    for command in ("close", "land", "close", "land"):
        result = env.repo.forge(command, item)
        assert result.returncode == (3 if command == "land" else 1), result.stdout + result.stderr
        assert "Ask the human" in result.stderr
        assert len(env.review_calls()) == before
        assert env.repo.git("rev-parse", "HEAD", cwd=where) == head
    result = env.repo.forge("next")
    assert "Ask the human" in result.stdout
    assert "--resolve" in result.stdout


@pytest.mark.parametrize("choice", ["more", "split", "accept"])
def test_2_recorded_choice_unlocks_the_item(env, choice):
    if choice == "more":
        # This case reads the follow-ups on a blocked draft.
        env.use_local_tests()
    item, where = stopped(env)
    before = len(env.review_calls())
    no_reason = env.close(item, "--resolve", choice)
    assert no_reason.returncode == 1
    assert no_reason.stderr == (
        "Record the human's choice only on a stopped review loop, with a non-empty "
        "--reason and no finding dismissals.\n"
        f'Next: forge close {item} --resolve <more|split|accept> --reason "<human\'s choice>"\n'
    )
    reason = "The human chose this after reading the remaining findings"
    result = env.close(item, "--resolve", choice, "--reason", reason)
    assert result.returncode == 0, result.stderr
    assert len(env.review_calls()) == before
    assert env.close(item, "--resolve", choice, "--reason", reason).returncode == 1
    # The owner accepts the latest findings; later work needs review again.
    if choice == "accept":
        resumed = env.close(item)
        assert resumed.returncode == 0, resumed.stderr
        assert "Ready:" in resumed.stdout
        assert len(env.review_calls()) == before
        checked = env.repo.forge("hook", "pr-check", "--base", "origin/main",
                                 "--head", "HEAD", "--branch", "task/SHOP-T1", cwd=where)
        assert checked.returncode == 0, checked.stderr
        # An upstream edit outside this branch's diff no longer gets merged by close, so its
        # accepted review stays valid until the worker changes the branch itself.
        env.commit(env.repo.path, "NEWS.md", "Unrelated upstream change\n")
        env.repo.git("push", "-q", "origin", "main")
        env.reviews(blocked(finding("P1", "Round 3 defect", "src/a.py")))
        changed_base = env.close(item)
        assert changed_base.returncode == 0, changed_base.stdout + changed_base.stderr
        assert len(env.review_calls()) == before
        assert (where / "src/a.py").read_text("utf-8") == "pass  # review round 2\n"
    elif choice == "split":
        # Split now transfers the open findings to a follow-up, so the item can continue.
        resumed = env.close(item)
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        assert "Ready:" in resumed.stdout
    else:
        resumed = env.close(item)
        assert resumed.returncode == 1
        assert "The review left serious findings open" in resumed.stderr
    env.commit(where, "src/a.py", "pass  # human choice implemented\n")
    # An accepted finding comes back only as a disputed keep with new evidence of harm.
    title = "Disputed keep 1: Round 1 defect loses saved baskets" if choice == "accept" else "A new defect"
    new_finding = {**finding("P1" if choice == "more" else "P0", title, "src/a.py"),
                   "body": "Gain 4, Work 1, Harm 2\nEvidence" if choice == "more" else
                   "Gain 5, Work 1, Harm 5\nCase: normal use - A shopper loses their basket."}
    # More keeps the earlier blocker active; split and accept start from a clean review.
    if choice == "more":
        earlier = {**finding("P0", "Round 1 defect", "src/a.py"),
                   "body": "Gain 5, Work 1, Harm 5\nCase: normal use - Normal saves lose the basket."}
        env.reviews(blocked(earlier, new_finding))
    else:
        env.reviews(blocked(new_finding))
    resumed = env.close(item)
    assert resumed.returncode == 1
    if choice == "more":
        assert "Round 1 defect" in resumed.stderr
        assert title in body(env.gh_calls("pr", "edit")[-1]).split("Follow-ups:", 1)[1]
    else:
        assert title in resumed.stderr
    assert len(env.review_calls()) == before + 1


def test_5_later_review_instructions_keep_acceptance_and_evidence_dismissals(env):
    # Inspect the instructions delivered to the reviewer, not whether a canned response obeys them.
    seed(env, "src/a.py")
    item, where = env.start_task()
    safe = finding("P1", "Proven safe", "src/a.py")
    env.reviews(blocked(safe))
    assert env.close(item).returncode == 1
    evidence = "src/a.py:1 Proven harmless"
    assert env.close(item, "--dismiss", "1", "--because", evidence).returncode == 0
    defect = {**finding("P0", "Unfixed defect", "src/a.py", line=2), "body": "Gain 5, Work 1, Harm 5\nCase: normal use - Evidence for: Unfixed defect"}
    env.commit(where, "app.py", "print(2)\n")
    env.commit(where, "src/a.py", "pass\npass  # unfixed defect\n")
    env.reviews(blocked(safe, defect))
    assert env.close(item).returncode == 1
    reason = "The human accepts this risk for this version"
    accepted = env.close(item, "--resolve", "accept", "--reason", reason)
    assert accepted.returncode == 0, accepted.stderr
    assert env.close(item).returncode == 0
    # Leave the accepted defect intact and change another product file.
    env.commit(where, "other.py", "print('new work')\n")
    before = len(env.review_calls())
    env.reviews(CLEAN)
    reviewed = env.close(item)
    assert reviewed.returncode == 0, reviewed.stderr
    assert len(env.review_calls()) == before + 1
    prompt = env.prompt()
    # Old contract: repair reviews repeated full finding bodies for settled findings.
    # New contract (prompt deduplication): settled/accepted bodies are omitted while
    # priority, location, scores, dismissal reasons, and owner acceptance remain intact.
    assert "2. P0 Unfixed defect (src/a.py:2)" in prompt
    assert "Case: normal use - Evidence for: Unfixed defect" not in prompt
    # The owner's acceptance reaches the reviewer as known and accepted, not as a ruling.
    known = prompt.split("## Known and accepted", 1)[1].split("##", 1)[0]
    assert (f"Unfixed defect (src/a.py): accepted by the owner: "
            f"Human accepted the remaining finding: {reason}; Gain 5, Work 1, Harm 5") in known
    rulings = prompt.split(
        "The coordinator's rulings and dismissals on this branch so far, with their reasons:\n", 1
    )[1].split("\nThe owner decides", 1)[0]
    assert "Unfixed defect" not in rulings
    assert f"1. P1 Proven safe (src/a.py:1); dismissed because {evidence}" in prompt
    assert "Evidence for: Proven safe" not in prompt
    assert f"Proven safe (src/a.py): dismissed because {evidence}" in prompt


@pytest.mark.parametrize("phase", ["before-accept", "close", "land"])
@pytest.mark.parametrize("old,new", [
    ("`app.py`", "`app.py`, `other.py`"),
    ("`tests/test_app.py`", "`tests/test_basket.py`"),
    ("A shopper can save a basket.", "A shopper can save two baskets."),
])
def test_6_live_story_changes_allow_owner_accept_and_keep_earlier_acceptance(env, phase, old, new):
    # The reviewer reads the story branch, even when the task's own commit stays unchanged.
    item, where = stopped(env, "task")
    reason = "Human accepts this version"
    if phase != "before-accept":
        accepted = env.close(item, "--resolve", "accept", "--reason", reason)
        assert accepted.returncode == 0, accepted.stderr
        assert env.close(item).returncode == 0
    story_tree = Path(re.search(r"^worktree (.+)\n[^\n]*\nbranch refs/heads/story/SHOP$",
                               env.repo.git("worktree", "list", "--porcelain"), re.M)[1])
    doc = (story_tree / "plans/SHOP.md").read_text("utf-8")
    assert old in doc
    env.commit(story_tree, "plans/SHOP.md", doc.replace(old, new), "Change the task requirements")
    before = len(env.review_calls())
    if phase == "before-accept":
        # The owner's current choice now applies after scope changes; later work still expires it.
        accepted = env.close(item, "--resolve", "accept", "--reason", reason)
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        accepted = env.close(item)
        assert accepted.returncode == 0, accepted.stdout + accepted.stderr
        assert "Ready:" in accepted.stdout
        assert len(env.review_calls()) == before
    else:
        env.reviews(CLEAN)
        if phase == "land":
            env.gh.respond("pr", "view", "task/SHOP-T1", "--json", "url",
                           stdout='{"url": "https://github.com/acme/shop/pull/7"}')
        reviewed = env.repo.forge(phase, item)
        assert reviewed.returncode == 0, reviewed.stdout + reviewed.stderr
        assert len(env.review_calls()) == before + 1
        for value in new.split(", "):
            assert value.replace("`", "") in env.prompt().replace("`", "")
        # The earlier acceptance stays settled and reaches the new review as known.
        assert f"Human accepted the remaining finding: {reason}" in env.prompt()


@pytest.mark.parametrize("previous", [False], ids=["init"])
def test_4_clients_receive_the_human_choice_instructions(repo, gh, tmp_path, previous):
    if previous:
        shutil.copytree(Path(__file__).parent / "fixtures/adopted-v1.2.2/client",
                        repo.path, dirs_exist_ok=True)
        repo.git("checkout", "-q", "-b", "fix/stop-guide")
        version = repo.forge("--version").stdout.split()[-1]
        config = (repo.path / "forge.toml").read_text()
        repo.write("forge.toml", config.replace('version = "v1.2.2"', f'version = "{version}"'))
        client, result = repo.path, repo.forge("sync")
    else:
        client, result = _fresh_client(repo, gh, tmp_path)
    assert result.returncode == 0, result.stderr
    for host in (".codex", ".claude"):
        text = (client / host / "skills/forge/run-reference.md").read_text(encoding="utf-8")
        assert GUIDANCE in " ".join(text.split())
        assert '--resolve <more|split|accept> --reason "<human\'s choice>"' in text
