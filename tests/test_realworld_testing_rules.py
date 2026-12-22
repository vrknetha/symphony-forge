"""New client repos receive real-world test scenario, assertion, and smoke-check rules.

Test audit:
1. Protects the init/story-new delivery of the real-world scenario, observable-assertion,
   real-entry-point / third-party edge-only fake, no-internal-monkeypatching, and built-artifact
   smoke-check rules to new client repos; protects the order-cancellation example from passing
   when `cancelledAtUtc` is omitted; and proves Plan read note 8 (recording a supplemental smoke
   check in a separate `Smoke check:` paragraph before `Proof list:` keeps `Proof list:` free
   of `check:` entries, whereas adding a `check:` line alongside a runtime test emits `check:`
   that `review.md` flags as P1 `Test:`).
2. A regression could drop substantive scenario, outcome, or fake rules from a canonical source
   or synced copy, permit internal service fakes in `cold-read.md`, let the cancellation example
   pass on `undefined` timestamps, break headings sliced by `antigravity.py`/`design.py`, or
   instruct builders to add a `check:` entry inside `Proof list:` for a runtime item.
3. Closest existing test: `tests/test_journey_next.py::test_3_forge_next_names_the_journey_step`
   (reuses `_fresh_client`, `approved_constitution`, and `_publish`). No existing test checks
   the delivered real-world testing rules across a newly initialized client and its scaffolded
   story worktree, or proves the `Smoke check:` vs `Proof list:` `check:` parser contract.
4. Uses real `forge init`, `forge story new`, and `forge close` commands via the shared `test_close`
   harness with no Forge imports and no production-only seam.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from test_close import env  # noqa: F401 -- pytest fixture used by test_2
from test_journey_next import _publish
from test_setup import _fresh_client
from test_story import approved_constitution

STORY = "FORGE-REALTEST-1"
ROOT = Path(__file__).resolve().parents[1]


def _flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _assert_smoke_rule(text: str, label: str) -> None:
    for phrase in (
        "separate `Smoke check:` paragraph before `Proof list:`",
        "commit body and in the handoff",
        "never add a `check:` line inside `Proof list:`",
        "neither replacing nor alongside",
    ):
        assert phrase.lower() in text.lower(), f"{label} missing {phrase!r}"


def _assert_independent_smoke_instruction(text: str, label: str) -> None:
    details = text.split("### Done-when details", 1)[1].split("Workers and reviewers", 1)[0]
    assert "for runtime items," in details.lower(), f"{label} missing runtime-items instruction"
    assert "(c)" not in details.lower(), f"{label} still lists the smoke check as a (c) clause"
    marker = "Whenever packaging, build, entry-point, or app-shell files change"
    assert marker in details, f"{label} missing independent smoke-check trigger {marker!r}"
    before, smoke_section = details.split(marker, 1)
    if before.strip():
        assert before.rstrip().endswith("."), (
            f"{label} must start {marker!r} as a separate sentence outside the runtime-items list"
        )
    smoke_sentence = smoke_section.split(". ", 1)[0]
    assert "packaging/build-only changes" in smoke_sentence, (
        f"{label} missing packaging/build-only scope in smoke-check instruction"
    )
    assert "built-artifact" in smoke_sentence.lower(), (
        f"{label} missing built-artifact smoke command in smoke-check instruction"
    )


def _assert_realworld_rules(text: str, label: str, *, edge_phrase: str, failure_phrase: str,
                            monkeypatch_phrase: str) -> None:
    for phrase in (
        "primary end-to-end",
        "1–2 realistic mid-flow transition or failure",
        "reload or re-query",
        failure_phrase,
        edge_phrase,
        monkeypatch_phrase,
        "built-artifact",
    ):
        assert phrase.lower() in text.lower(), f"{label} missing {phrase!r}"
    assert "persisted or visible" not in text.lower(), f"{label} still says 'persisted or visible'"
    _assert_smoke_rule(text, label)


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
        _assert_realworld_rules(
            standards,
            f"{host}/skills/forge/standards.md",
            edge_phrase="Fake only third-party services at their edge.",
            failure_phrase="no partial state leaked or changed",
            monkeypatch_phrase="never monkeypatch internal module attributes",
        )
        assert "module.sys" in standards

        audit_raw = (client / host / "skills/test-audit/SKILL.md").read_text(encoding="utf-8")
        assert "## Authoring gate\n" in audit_raw
        assert "## Junk patterns\n" in audit_raw
        audit = " ".join(audit_raw.split())
        _assert_realworld_rules(
            audit,
            f"{host}/skills/test-audit/SKILL.md",
            edge_phrase="real entry points with third-party edge-only fakes",
            failure_phrase="refusal reason and unchanged state on failure",
            monkeypatch_phrase="never monkeypatch internal module attributes",
        )
        assert "module.sys" in audit
        assert "hollow-outcome assertions" in audit
        assert "scenario/assertion completeness" in audit
        assert "both persisted and visible product state" in audit

        plan_ref = _flat(client / host / "skills/forge/plan-reference.md")
        _assert_realworld_rules(
            plan_ref,
            f"{host}/skills/forge/plan-reference.md",
            edge_phrase="real entry points with third-party edge-only fakes",
            failure_phrase="refusal reason and unchanged state on failure",
            monkeypatch_phrase="no internal-module monkeypatching",
        )
        assert "both persisted and visible state" in plan_ref
        _assert_independent_smoke_instruction(plan_ref, f"{host}/skills/forge/plan-reference.md")

    scaffolded = _flat(story_tree / "plans/REALTEST.md")
    _assert_realworld_rules(
        scaffolded,
        "plans/REALTEST.md",
        edge_phrase="real entry points with third-party edge-only fakes",
        failure_phrase="refusal reason and unchanged state on failure",
        monkeypatch_phrase="no internal-module monkeypatching",
    )
    assert "both persisted and visible state" in scaffolded
    _assert_independent_smoke_instruction(scaffolded, "plans/REALTEST.md")

    testing_conv = _flat(ROOT / "src/forge/templates/conventions/testing.md")
    _assert_realworld_rules(
        testing_conv,
        "templates/conventions/testing.md",
        edge_phrase="Fake only third-party services at their edge.",
        failure_phrase="no partial state leaked or changed",
        monkeypatch_phrase="never monkeypatch internal module attributes",
    )
    assert "module.sys" in testing_conv
    # Cancellation example must reject missing/undefined timestamps on both responses.
    assert "expect(order.body.data.cancelledAtUtc).toBeNull();" in testing_conv
    assert "expect(typeof res.body.data.cancelledAtUtc).toBe('string');" in testing_conv
    assert "expect(Number.isNaN(Date.parse(res.body.data.cancelledAtUtc))).toBe(false);" in testing_conv
    assert "not.toBeNull()" not in testing_conv
    assert "reloaded = await request(baseUrl)" in testing_conv
    assert "expect(reloaded.body.data.cancelledAtUtc).toBe(res.body.data.cancelledAtUtc);" in testing_conv
    assert "ORDER_NOT_FOUND" in testing_conv
    assert "expect(unchanged.body.data.cancelledAtUtc).toBeNull();" in testing_conv

    cold_read = _flat(ROOT / "src/forge/templates/cold-read.md")
    for phrase in (
        "Plan gap",
        "primary end-to-end journey plus 1–2 realistic mid-flow transition or failure cases",
        "both persisted and visible state after reload or re-query",
        "refusal reason plus unchanged state on failure",
        "bypass real entry points with internal service fakes",
        "internal-module monkeypatching",
        "third-party edge-only fakes",
        "Flag any story plan (including packaging/build-only changes) as `Plan gap`",
        "built-artifact smoke check",
        "F x H >= 2 x C",
    ):
        assert phrase in cold_read, f"templates/cold-read.md missing {phrase!r}"
    assert "persisted or visible" not in cold_read.lower()


def test_2_smoke_check_recording_never_replaces_runtime_proof_with_check_line(env):  # noqa: F811 -- pytest fixture from test_close
    review_text = _flat(ROOT / "src/forge/templates/review.md")
    assert "a `check:` entry for an item that changes runtime behaviour" in review_text
    assert "`Test: <the line>`" in review_text

    for rel in (
        "src/forge/standards.md",
        "src/forge/templates/conventions/testing.md",
        ".codex/skills/test-audit/SKILL.md",
        "src/forge/templates/story.md",
        "src/forge/templates/plan-reference.md",
        "src/forge/templates/brief.md",
    ):
        _assert_smoke_rule(_flat(ROOT / rel), rel)

    # Prove through real `forge close` that a separate `Smoke check:` paragraph before
    # `Proof list:` stays out of the reviewer's Proof list, whereas a supplemental `- 1: check:`
    # line inside `Proof list:` is delivered into the Proof list and hits review.md's P1 rule.
    item, where = env.start_approved_task((env.repo.path / "plans/SHOP.md").read_text("utf-8"))
    spec = where / "apps/web/e2e/shop.spec.ts"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("import { test, expect } from '@playwright/test';\n", "utf-8")
    env.repo.git("add", "apps/web/e2e/shop.spec.ts", cwd=where)
    env.repo.git(
        "commit", "-q",
        "-m", "Add routing change",
        "-m", "Smoke check: pnpm run build + playwright smoke — passed",
        "-m", "Proof list:\n- 1: apps/web/e2e/shop.spec.ts (reuse)",
        cwd=where,
    )
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    compliant_prompt = env.prompt()
    proof_section = compliant_prompt.split("## Proof list\n", 1)[1].split("\n## ", 1)[0]
    proof_body = proof_section.split("\nProof list:\n", 1)[1].split("\n\n", 1)[0]
    assert "apps/web/e2e/shop.spec.ts" in proof_body
    assert "Smoke check:" not in proof_section
    assert "check:" not in proof_body

    env.repo.git(
        "commit", "--allow-empty", "-q",
        "-m", "Add routing change with supplemental check line",
        "-m", "Proof list:\n- 1: apps/web/e2e/shop.spec.ts (reuse)\n- 1: check: pnpm run build + playwright smoke passed",
        cwd=where,
    )
    closed_bad = env.close(item)
    assert closed_bad.returncode == 0, closed_bad.stdout + closed_bad.stderr
    bad_prompt = env.prompt()
    bad_section = bad_prompt.split("## Proof list\n", 1)[1].split("\n## ", 1)[0]
    bad_body = bad_section.split("\nProof list:\n", 1)[1].split("\n\n", 1)[0]
    assert "- 1: check: pnpm run build + playwright smoke passed" in bad_body
