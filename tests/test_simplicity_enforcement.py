"""Enforce simplicity in code reviews, repair rounds, round limits and worker briefs."""
from __future__ import annotations

from test_close import CLEAN, STORY_DOC, blocked, body, env, finding  # noqa: F401 -- pytest fixture
from test_two_round_limit import client
from test_worker import calls, install_claude

STORY = "FORGE-SIMPLICITY-1"


def _simpler_finding(priority: str, title: str, *, gain: int, work: int, harm: int,
                     evidence: str = "Replace the duplicate parser with repo.parse.") -> dict:
    """Build a Simpler: finding with explicit Gain/Work/Harm scores."""
    note = finding(priority, title)
    raise_line = "Raise: Simplicity\n" if priority == "P1" else ""
    note["body"] = (f"Gain {gain}, Work {work}, Harm {harm}\n"
                    f"{raise_line}Case: normal use - {evidence}")
    return note


def _setup_client(env):
    """Prepare a local-test client repo for simplicity enforcement checks."""
    client(env, adopted=False)
    env.use_local_tests()


def test_1_p1_simpler_blocks_while_advisory_simpler_passes(env):
    _setup_client(env)
    # New client setup delivers the updated Simpler: rules in both host guides.
    for host in (".claude", ".codex"):
        skill = " ".join((env.repo.path / host / "skills/forge/SKILL.md").read_text("utf-8").split())
        ref = " ".join((env.repo.path / host / "skills/forge/close-reference.md").read_text("utf-8").split())
        assert "demonstrable substantial over-engineering" in skill, host
        assert "starts with `Test:` or `Simpler:` waits for the same choice at the review limit" in ref, host
        assert "new blocking P1 `Simpler:` findings" in ref, host

    # Initial review P1 Simpler: blocks close and stops for owner choice at a fix's round limit.
    blocking_simpler = _simpler_finding(
        "P1", "Simpler: delete custom CSV parser → use csv.DictReader",
        gain=4, work=2, harm=3,
    )
    fix_item, _ = env.start_fix()
    env.reviews(blocked(blocking_simpler))
    stopped = env.close(fix_item)
    assert stopped.returncode == 1, stopped.stdout + stopped.stderr
    assert blocking_simpler["title"] in stopped.stderr
    assert "One more round, split or accept?" in stopped.stderr
    assert "Ready:" not in stopped.stdout
    assert "Named follow-up at the round limit" not in stopped.stdout

    # Advisory P2 Simpler: and P3 Simpler (existing): do not block close.
    p2_advice = _simpler_finding(
        "P2", "Simpler: rename helper → format_name", gain=2, work=1, harm=1,
        evidence="Minor naming preference.",
    )
    p3_existing = _simpler_finding(
        "P3", "Simpler (existing): collapse old wrapper", gain=1, work=1, harm=1,
        evidence="Pre-existing helper in the file.",
    )
    task_item, _ = env.start_task()
    env.reviews(blocked(p2_advice, p3_existing))
    passed = env.close(task_item)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "Ready:" in passed.stdout
    assert p2_advice["title"] in passed.stdout
    assert p3_existing["title"] in passed.stdout


def test_2_repair_round_p1_simpler_stays_blocking_through_round_limit(env):
    _setup_client(env)
    item, where = env.start_task()
    round1_blocker = finding("P1", "Saving drops the basket")
    repair_simpler = _simpler_finding(
        "P1", "Simpler: drop custom retry cache → reuse existing save helper",
        gain=4, work=2, harm=3,
    )

    env.reviews(blocked(round1_blocker), blocked(repair_simpler))
    first = env.close(item)
    assert first.returncode == 1, first.stdout + first.stderr
    assert round1_blocker["title"] in first.stderr
    env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)

    # Round 2 fixes the round-1 blocker but introduces a blocking P1 Simpler: finding.
    env.commit(where, "app.py", "print('repair with custom cache')\n", "Repair basket saving")
    second = env.close(item)
    assert second.returncode == 1, second.stdout + second.stderr
    assert repair_simpler["title"] in second.stderr
    assert "One more round, split or accept?" in second.stderr
    assert "Follow-up: new finding below P0 in a repair review" not in second.stdout
    assert "Named follow-up at the round limit" not in second.stdout
    assert "Ready:" not in second.stdout

    repair_prompt = " ".join(env.prompt().split("## Repair review", 1)[1].split())
    assert "over-engineering introduced by the repair as P1 `Simpler:` under `Raise: Simplicity`" in repair_prompt


def test_3_fresh_and_resumed_worker_briefs_include_smallest_fix_guidance(env):
    _setup_client(env)
    config = (env.repo.path / "forge.toml").read_text("utf-8").replace(
        'workers = "codex"', 'workers = "claude"')
    env.commit(env.repo.path, "forge.toml", config, "Use Claude worker for brief test")
    env.repo.git("push", "-q", "origin", "main")
    log = install_claude(env.repo)
    item, where = env.start_approved_task(STORY_DOC)

    # Fresh worker brief includes both new REVIEW_LOOP instructions.
    worked = env.repo.forge("work", item)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    fresh_brief = calls(log)[-1]["brief"]
    smallest_fix = (
        "When repairing a finding, choose the smallest sufficient fix and reuse any existing "
        "helper named in the finding"
    )
    repair_simpler = (
        "From round two, new blocking P1 `Simpler:` findings also stay open and wait for the "
        "owner's choice at the review limit."
    )
    assert smallest_fix in fresh_brief
    assert repair_simpler in fresh_brief

    # After a blocked review, the resumed repair brief also includes both instructions.
    env.reviews(blocked(finding("P1", "Saving drops the basket")), CLEAN)
    assert env.close(item).returncode == 1
    resumed = env.repo.forge("work", item, cwd=where)
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    resumed_brief = calls(log)[-1]["brief"]
    assert "The earlier brief in this conversation still applies." in resumed_brief
    assert smallest_fix in resumed_brief
    assert repair_simpler in resumed_brief
