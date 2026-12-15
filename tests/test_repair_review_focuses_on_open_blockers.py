"""Repair-review prompts recheck only open blocking findings and keep settled findings in context."""
from __future__ import annotations

from test_close import CLEAN, GREEN, blocked, env, finding  # noqa: F401 -- pytest fixture
from test_setup import _fresh_client
from test_upgrade_command import NAME, RELEASE, Upgrade, unsynced_up  # noqa: F401 -- pytest fixture

STORY = "FIX-REPAIR-REVIEW-FOCUS"


def _split_repair(prompt: str) -> tuple[str, str, str]:
    settled_context, repair_section = prompt.split("## Repair review", 1)
    repair_rules, recheck_list = repair_section.split(
        "Open blocking findings from the previous round to recheck:", 1)
    return settled_context, " ".join(repair_rules.split()), recheck_list


def test_1_repair_review_prompt_rechecks_only_open_blocking_findings(env):
    item, where = env.start_task()
    open_blocker = finding("P1", "Saving drops the basket")
    dismissed = finding("P1", "Saving requires an account")
    declined = finding("P1", "Saving formats dates slowly")
    advice = finding("P2", "Simpler: remove the extra step")
    p0_regression = finding("P0", "Checkout loses the basket")

    env.reviews(blocked(open_blocker, dismissed, declined, advice),
                blocked(p0_regression),
                CLEAN,
                CLEAN)
    assert env.close(item).returncode == 1
    reason = "app.py:1 owner chose account-only saving"
    assert env.close(item, "--dismiss", "2", "--because", reason).returncode == 1

    # Round 2: repair open_blocker and decline declined; dismissed and advice are already settled.
    env.commit(where, "app.py", "print('keep basket')\n",
               "Fix basket saving\n\n"
               "Declined: Saving formats dates slowly (app.py): not worth the code - "
               "dates already use the shared helper\n")
    assert env.close(item).returncode == 1

    settled_context, repair_rules, recheck_list = _split_repair(env.prompt())
    assert "check each previous finding, fixed or not fixed" not in repair_rules
    assert "Previous round's findings and answers:" not in env.prompt()
    assert "recheck only the open blocking findings from the previous round listed below" in repair_rules
    assert "Do not re-evaluate already-fixed, dismissed, accepted, below-bar, or otherwise settled findings" in repair_rules
    assert "P0 regressions or P0 problems that happen in normal use" in repair_rules
    assert "unmet mandatory checks" in repair_rules
    assert "unmet listed plan checks" in repair_rules

    assert open_blocker["title"] in recheck_list
    for excluded in (dismissed["title"], declined["title"], advice["title"]):
        assert excluded not in recheck_list, excluded

    for kept in (dismissed["title"], reason, declined["title"], advice["title"], "Settled findings:"):
        assert kept in settled_context, kept

    # Round 3: open_blocker was fixed in round 2; only round 2's open P0 is in the recheck list.
    assert env.close(item, "--resolve", "more", "--reason", "The owner chose another round").returncode == 0
    env.commit(where, "app.py", "print('keep checkout basket')\n", "Fix checkout basket loss")
    assert env.close(item).returncode == 0

    settled_context, _, recheck_list = _split_repair(env.prompt())
    assert p0_regression["title"] in recheck_list
    for excluded in (open_blocker["title"], dismissed["title"], declined["title"], advice["title"]):
        assert excluded not in recheck_list, excluded
    assert open_blocker["title"] in settled_context
    assert "fixed: absent from a later review" in settled_context
    assert dismissed["title"] in settled_context

    # Round 4 after a clean round: no open blocking findings remain to recheck.
    env.commit(where, "app.py", "print('keep checkout basket safely')\n", "Polish checkout output")
    assert env.close(item).returncode == 0
    settled_context, _, recheck_list = _split_repair(env.prompt())
    assert recheck_list.strip().startswith("- none")
    assert p0_regression["title"] not in recheck_list
    assert open_blocker["title"] in settled_context
    assert dismissed["title"] in settled_context


def test_2_setup_and_upgrade_deliver_focused_repair_review_guidance(unsynced_up):
    up = unsynced_up

    def check_guides(top):
        for host in (".codex", ".claude"):
            text = " ".join((top / host / "skills/forge/close-reference.md").read_text("utf-8").split())
            assert ("rechecks only open blocking findings from the previous round, "
                    "not already-fixed or settled findings") in text, host

    client, initialized = _fresh_client(up.repo, up.env.gh, up.tmp)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    check_guides(client)

    up.repo.path = client
    up = Upgrade(up.env, up.tmp)
    up.env.checks(GREEN)
    upgraded = up.run(RELEASE)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    where = up.tmp / f"{up.repo.path.name}-fix-{NAME}"
    synced = up.repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    check_guides(where)
