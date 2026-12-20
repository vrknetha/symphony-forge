"""New client repos receive real-world test scenario, assertion, and smoke-check rules.

Test audit:
1. Protects the init/story-new delivery of the real-world scenario, observable-assertion,
   no-internal-monkeypatching, and built-artifact smoke-check rules to new client repos,
   and proves Plan read note 8 (smoke-check recording never replaces a runtime test with a
   `check:` line that `review.md` flags as P1 `Test:`).
2. A regression could drop a rule from a canonical source or synced copy, break a heading
   sliced by `antigravity.py`/`design.py`, revert the order-cancellation example, or instruct
   builders to record smoke checks as `check:` lines replacing runtime tests.
3. Closest existing test: `tests/test_journey_next.py::test_3_forge_next_names_the_journey_step`
   (reuses `_fresh_client`, `approved_constitution`, and `_publish`). No existing test checks
   the delivered real-world testing rules across a newly initialized client and its scaffolded
   story worktree, or the smoke-check vs `check:` contract with `review.md`.
4. Uses real `forge init` and `forge story new` commands with no production-only seam.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_journey_next import _publish
from test_setup import _fresh_client
from test_story import approved_constitution

STORY = "FORGE-REALTEST-1"
ROOT = Path(__file__).resolve().parents[1]


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _assert_realworld_rules(text: str, label: str) -> None:
    for phrase in (
        "mid-flow transition or failure",
        "internal-module monkeypatching",
        "built-artifact",
        "Proof list:",
    ):
        assert phrase in text, f"{label} missing {phrase!r}"


@pytest.mark.platform
def test_3_new_client_receives_realworld_testing_rules_and_story_template(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    (client / "docs/decisions/0002-client-signoff.md").write_text(
        "---\nstatus: accepted\n---\n\n# Client sign-off\n", encoding="utf-8")
    _publish(repo, client, "Record client sign-off")
    approved_constitution(repo, client)

    (client / "plans/roadmap.json").write_text(
        json.dumps({"items": [{"key": "REALTEST"}]}, indent=2) + "\n", "utf-8")
    _publish(repo, client, "Add REALTEST to roadmap")

    started = repo.forge("story", "new", "REALTEST", "Real-world testing rules", cwd=client)
    assert started.returncode == 0, started.stdout + started.stderr
    worktrees = repo.git("worktree", "list", "--porcelain", cwd=client)
    story_tree = next(
        Path(line.removeprefix("worktree "))
        for block in worktrees.split("\n\n")
        if "branch refs/heads/story/REALTEST" in block
        for line in block.splitlines()
        if line.startswith("worktree ")
    )

    for host in (".claude", ".codex"):
        standards = _flat(client / host / "skills/forge/standards.md")
        _assert_realworld_rules(standards, f"{host}/skills/forge/standards.md")
        assert "module.sys" in standards
        assert "Fake only third-party services at their edge." in standards
        assert "reload or re-query" in standards
        assert "no partial state" in standards

        audit_raw = (client / host / "skills/test-audit/SKILL.md").read_text(encoding="utf-8")
        assert "## Authoring gate\n" in audit_raw
        assert "## Junk patterns\n" in audit_raw
        audit = " ".join(audit_raw.split())
        _assert_realworld_rules(audit, f"{host}/skills/test-audit/SKILL.md")
        assert "module.sys" in audit
        assert "hollow-outcome assertions" in audit
        assert "scenario/assertion completeness" in audit

        plan_ref = _flat(client / host / "skills/forge/plan-reference.md")
        _assert_realworld_rules(plan_ref, f"{host}/skills/forge/plan-reference.md")

    scaffolded = _flat(story_tree / "plans/REALTEST.md")
    _assert_realworld_rules(scaffolded, "plans/REALTEST.md")

    testing_conv = _flat(ROOT / "src/forge/templates/conventions/testing.md")
    _assert_realworld_rules(testing_conv, "templates/conventions/testing.md")
    assert "module.sys" in testing_conv
    assert "reloaded = await request(baseUrl)" in testing_conv
    assert "ORDER_NOT_FOUND" in testing_conv
    assert "unchanged.body.data.cancelledAtUtc" in testing_conv

    cold_read = _flat(ROOT / "src/forge/templates/cold-read.md")
    assert "Plan gap" in cold_read
    assert "mid-flow transition or failure" in cold_read
    assert "internal-module monkeypatching" in cold_read
    assert "built-artifact smoke check" in cold_read
    assert "F x H >= 2 x C" in cold_read


def test_2_smoke_check_recording_never_replaces_runtime_proof_with_check_line():
    review_text = _flat(ROOT / "src/forge/templates/review.md")
    assert "a `check:` entry for an item that changes runtime behaviour" in review_text
    assert "`Test: <the line>`" in review_text

    for rel in (
        "src/forge/standards.md",
        "src/forge/templates/conventions/testing.md",
        ".codex/skills/test-audit/SKILL.md",
        "src/forge/templates/story.md",
        "src/forge/templates/plan-reference.md",
    ):
        text = _flat(ROOT / rel)
        assert "commit body and handoff" in text, rel
        assert "Proof list:" in text, rel
        assert "never replacing" in text, rel
        assert "`check:` line" in text or "check: line" in text, rel
