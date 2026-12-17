"""Repair-review prompts recheck only open blocking findings and keep settled findings in context."""
from __future__ import annotations

import shutil
import subprocess
import sys

from test_close import CLEAN, GREEN, blocked, env, finding  # noqa: F401 -- pytest fixture
from test_setup import _fresh_client
from test_upgrade_command import NAME, RELEASE, Upgrade, unsynced_up  # noqa: F401 -- pytest fixture

STORY = "FIX-REPAIR-REVIEW-FOCUS"
OLD_GUIDE = (
    "From the second review round, close checks the previous round's findings and new P0s that\n"
    "happen in normal use. The reviewer says fixed or not fixed for each previous finding.\n"
)
NEW_GUIDE = (
    "rechecks only open blocking findings from the previous round, "
    "not already-fixed or settled findings"
)


def _split_repair(prompt: str) -> tuple[str, str, str]:
    settled_context, repair_section = prompt.split("## Repair review", 1)
    repair_rules, recheck_list = repair_section.split(
        "Open blocking findings from the previous round to recheck:", 1)
    return settled_context, " ".join(repair_rules.split()), recheck_list


def _settled_sections(settled_context: str) -> tuple[str, str, str]:
    known_and_accepted = settled_context.split("## Known and accepted", 1)[1].split(
        "## Checks the plan owes", 1)[0]
    settled_block = settled_context.split("Settled findings:\n", 1)[1].split(
        "\n\nThe coordinator's rulings and dismissals", 1)[0]
    rulings_block = settled_context.split(
        "The coordinator's rulings and dismissals on this branch so far, with their reasons:\n", 1
    )[1].split("\nThe owner decides", 1)[0]
    return known_and_accepted, settled_block, rulings_block


def _assert_focused_repair_prompt(prompt: str, blocker: dict, settled_lines: list[str],
                                  excluded_titles: list[str]) -> None:
    settled_context, repair_rules, recheck_list = _split_repair(prompt)
    known_and_accepted, settled_block, _ = _settled_sections(settled_context)
    assert "check each previous finding, fixed or not fixed" not in repair_rules
    assert "Previous round's findings and answers:" not in prompt
    assert "recheck only the open blocking findings from the previous round listed below" in repair_rules
    assert "Do not re-evaluate already-fixed, dismissed, accepted, below-bar, or otherwise settled findings" in repair_rules
    assert "P0 regressions or P0 problems that happen in normal use" in repair_rules
    assert "unmet mandatory checks" in repair_rules
    assert "unmet listed plan checks" in repair_rules
    assert blocker["title"] in recheck_list
    for excluded in excluded_titles:
        assert excluded not in recheck_list, excluded
    for line in settled_lines:
        assert line in settled_block, (line, settled_block)
        assert line in known_and_accepted, (line, known_and_accepted)


def test_1_repair_review_prompt_rechecks_only_open_blockers(env):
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

    dismissed_settled = f"- {dismissed['title']} (app.py): dismissed because {reason}"
    declined_settled = (f"- {declined['title']} (app.py): known: Declined as not worth the code: "
                        "dates already use the shared helper")
    advice_settled = f"- {advice['title']} (app.py): known: below the bar (live with)"
    _assert_focused_repair_prompt(
        env.prompt(),
        open_blocker,
        [dismissed_settled, declined_settled, advice_settled],
        [dismissed["title"], declined["title"], advice["title"]],
    )
    settled_context, _, _ = _split_repair(env.prompt())
    _, _, rulings_block = _settled_sections(settled_context)
    assert (f"- Declined: {declined['title']} (app.py): not worth the code - "
            "dates already use the shared helper") in rulings_block
    assert f"- {dismissed['title']} (app.py): dismissed because {reason}" in rulings_block

    # Round 3: open_blocker was fixed in round 2; only round 2's open P0 is in the recheck list.
    assert env.close(item, "--resolve", "more", "--reason", "The owner chose another round").returncode == 0
    env.commit(where, "app.py", "print('keep checkout basket')\n", "Fix checkout basket loss")
    assert env.close(item).returncode == 0

    fixed_settled = f"- {open_blocker['title']} (app.py): fixed: absent from a later review"
    _assert_focused_repair_prompt(
        env.prompt(),
        p0_regression,
        [fixed_settled, dismissed_settled, declined_settled],
        [open_blocker["title"], dismissed["title"], declined["title"], advice["title"]],
    )

    # Round 4 after a clean round: no open blocking findings remain to recheck.
    env.commit(where, "app.py", "print('keep checkout basket safely')\n", "Polish checkout output")
    assert env.close(item).returncode == 0
    settled_context, _, recheck_list = _split_repair(env.prompt())
    known_and_accepted, settled_block, _ = _settled_sections(settled_context)
    assert recheck_list.strip().startswith("- none")
    assert p0_regression["title"] not in recheck_list
    for line in (f"- {p0_regression['title']} (app.py): fixed: absent from a later review",
                 fixed_settled, dismissed_settled):
        assert line in settled_block, (line, settled_block)
        assert line in known_and_accepted, (line, known_and_accepted)


def test_2_setup_and_upgrade_deliver_focused_repair_review_guidance(unsynced_up):
    up = unsynced_up
    blocker = finding("P0", "Saving drops the basket")
    settled_limit = finding("P1", "Saving requires an account")
    advice = finding("P2", "Simpler: remove the extra step")
    expected_settled = [
        f"- {settled_limit['title']} (app.py): known: Named follow-up at the round limit",
        f"- {advice['title']} (app.py): known: below the bar (live with)",
    ]

    def run_repair_flow(client_up: Upgrade, slug: str, runner) -> None:
        client_up.env.checks(GREEN)
        client_up.env.reviews(blocked(blocker, settled_limit, advice), CLEAN)
        item, where = client_up.env.start(
            slug, f"fix/{slug}", f".factory/fixes/{slug}.json",
            {"kind": "fix", "why": "Readme greets new readers",
             "done_when": "The readme opens with a greeting"},
            {"app.py": "print('hello')\n"},
        )
        first = runner("close", item)
        assert first.returncode == 1, first.stdout + first.stderr
        client_up.env.commit(where, "app.py", "print('keep basket')\n", "Fix basket saving")
        second = runner("close", item)
        assert second.returncode == 0, second.stdout + second.stderr
        _assert_focused_repair_prompt(
            client_up.env.prompt(),
            blocker,
            expected_settled,
            [settled_limit["title"], advice["title"]],
        )

    # New client at setup gets both the updated synced guide and the focused repair-review prompt.
    fresh, initialized = _fresh_client(up.repo, up.env.gh, up.tmp)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for host in (".codex", ".claude"):
        text = " ".join((fresh / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert NEW_GUIDE in text and "The reviewer says fixed or not fixed" not in text, host
    up.repo.path = fresh
    run_repair_flow(Upgrade(up.env, up.tmp), "setup-repair-focus",
                    lambda *args: up.repo.forge(*args))

    # Existing client starts with the old guidance on main and upgrades without a manual sync.
    existing_root = up.tmp / "existing"
    existing_root.mkdir()
    existing, initialized = _fresh_client(up.repo, up.env.gh, existing_root)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    up.repo.path = existing
    existing_up = Upgrade(up.env, up.tmp)
    for host in (".codex", ".claude"):
        existing_up.on_main(f"{host}/skills/forge/close-reference.md", OLD_GUIDE,
                            f"Seed old close reference for {host}")
        before = " ".join((existing / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert "The reviewer says fixed or not fixed for each previous finding." in before, host
        assert NEW_GUIDE not in before, host

    existing_up.env.checks(GREEN)
    existing_up.env.reviews(CLEAN)
    upgraded = existing_up.run(RELEASE)
    assert upgraded.returncode == 0, upgraded.stdout + upgraded.stderr
    for host in (".codex", ".claude"):
        after = " ".join(existing_up.show(f"{host}/skills/forge/close-reference.md").split())
        assert NEW_GUIDE in after and "The reviewer says fixed or not fixed" not in after, host

    # Land the upgrade branch on main and run close through the installed upgraded release.
    existing_up.repo.git("merge", "-q", "--ff-only", f"fix/{NAME}")
    existing_up.repo.git("-c", f"core.hooksPath={up.tmp / 'no-hooks'}", "push", "-q", "origin", "main")
    shutil.rmtree(up.tmp / "working-build-writer", ignore_errors=True)
    installed_forge = up.tmp / "uvbin" / "forge"
    run_repair_flow(
        existing_up,
        "upgrade-repair-focus",
        lambda *args: subprocess.run(
            [sys.executable, str(installed_forge), *args],
            cwd=existing, capture_output=True, text=True, encoding="utf-8", timeout=120,
        ),
    )
