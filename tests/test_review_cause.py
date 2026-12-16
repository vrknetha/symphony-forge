"""Close prints and records why each code review ran and whether it followed a clean AI review.

Test-audit answers:
1. Protects the observable CLI review announcement, events.jsonl/timings.jsonl cause/after_clean/mechanical
   fields, review_inputs persistence across close and merge reuse refreshes, and pre-upgrade legacy handling.
2. Credible regressions: wrong cause priority, failure or mechanical review failing to break after_clean,
   missing review_inputs refresh blaming main merges as product edits, or --reviewer masking the real cause.
3. Closest existing test: tests/test_reviewchoice_skip.py (covers skip behavior, not cause classification,
   review_inputs persistence, or after_clean sequencing). This file owns the review-cause CLI contract.
4. No production test seam needed: every case drives the real forge close / forge merge commands.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from test_close import CLEAN, FAILED, STORY_DOC, blocked, body, env, finding  # noqa: F401 -- pytest fixture
from test_land import _agent

STORY = "FORGE-REVIEWCAUSE-1"


def _forge_dir(env) -> Path:
    return (env.repo.path / env.repo.git("rev-parse", "--git-common-dir")).resolve() / "forge"


def _review_events(env, item: str) -> list[dict]:
    path = _forge_dir(env) / "events.jsonl"
    if not path.is_file():
        return []
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("item") == item and r.get("event") == "review result" and not r.get("signoff")]


def _review_timings(env, item: str) -> list[dict]:
    path = _forge_dir(env) / "timings.jsonl"
    if not path.is_file():
        return []
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("item") == item and r.get("step") == "review"]


def _advance_main(env, tmp_path: Path, filename: str, content: str, name: str = "main-writer") -> str:
    writer = tmp_path / name
    remote = env.repo.git("remote", "get-url", "origin")
    env.repo.git("clone", "-q", remote, str(writer))
    env.commit(writer, filename, content, f"Advance main with {filename}")
    env.repo.git("push", "-q", "origin", "main", cwd=writer)
    return env.repo.git("rev-parse", "HEAD", cwd=writer)


def _case_first_retry_and_product(env):
    item, where = env.start_fix()
    env.reviews(CLEAN)
    first = env.close(item)
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"Running AI review for {item}: first review." in first.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["cause"] == "first review"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is False
    assert timings[-1]["cause"] == "first review"
    assert timings[-1]["after_clean"] is False
    assert timings[-1]["mechanical"] is False
    saved = json.loads((where / ".factory/fixes" / f"{item}.json").read_text("utf-8"))
    assert set(saved["review"]["review_inputs"]) == {
        "product", "tests_workflows", "cited", "requirements", "review_level", "proof",
    }

    env.open_pr(body(env.gh_calls("pr", "create")[-1]))
    env.commit(where, "app.py", "print('v2')\n", "Update app\n\nProof list:\n- Done when: check: ok")
    env.reviews(FAILED, FAILED)
    failed = env.close(item)
    assert failed.returncode != 0
    assert f"Running AI review for {item} again after a clean review: product code changed." in failed.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["outcome"] == "failed"
    assert events[-1]["cause"] == "product code changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False
    assert timings[-1]["outcome"] == "failed"
    assert timings[-1]["cause"] == "product code changed"
    assert timings[-1]["after_clean"] is True

    # Retry after failure: failure broke the clean sequence, so after_clean is False.
    env.reviews(CLEAN)
    retried = env.close(item)
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert f"Running AI review for {item}: retry after failed review." in retried.stdout
    assert "again after a clean review" not in retried.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["cause"] == "retry after failed review"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is False
    assert timings[-1]["cause"] == "retry after failed review"
    assert timings[-1]["after_clean"] is False

    # Next product edit immediately follows that clean AI review -> after_clean is True.
    env.commit(where, "app.py", "print('v3')\n", "Update app again\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    repeat = env.close(item)
    assert repeat.returncode == 0, repeat.stdout + repeat.stderr
    assert f"Running AI review for {item} again after a clean review: product code changed." in repeat.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["cause"] == "product code changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False
    assert timings[-1]["cause"] == "product code changed"
    assert timings[-1]["after_clean"] is True


def _case_open_findings(env):
    # Clean AI review first, then a blocked AI review, then a repair review.
    item, where = env.start_fix()
    env.reviews(CLEAN)
    first = env.close(item)
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"Running AI review for {item}: first review." in first.stdout

    env.open_pr(body(env.gh_calls("pr", "create")[-1]))
    env.commit(where, "app.py", "print('broken')\n", "Introduce defect\n\nProof list:\n- Done when: check: ok")
    env.reviews(blocked(finding("P0", "Greeting is missing", "app.py")))
    second = env.close(item)
    assert second.returncode == 1
    assert f"Running AI review for {item} again after a clean review: product code changed." in second.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["outcome"] == "blocked"
    assert events[-1]["cause"] == "product code changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False
    assert timings[-1]["outcome"] == "blocked"
    assert timings[-1]["cause"] == "product code changed"
    assert timings[-1]["after_clean"] is True
    assert timings[-1]["mechanical"] is False

    # Repairing the open finding does not count as after_clean because the blocked review intervened.
    env.commit(where, "app.py", "print('hello world')\n", "Fix greeting\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    repaired = env.close(item)
    assert repaired.returncode == 0, repaired.stdout + repaired.stderr
    assert f"Running AI review for {item}: open findings." in repaired.stdout
    assert "again after a clean review" not in repaired.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["outcome"] == "clean"
    assert events[-1]["cause"] == "open findings"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is False
    assert timings[-1]["outcome"] == "clean"
    assert timings[-1]["cause"] == "open findings"
    assert timings[-1]["after_clean"] is False
    assert timings[-1]["mechanical"] is False


def _case_changes_after_skip(env):
    # Clean AI review first, then an intervening named skip, then a product change.
    item, where = env.start_fix()
    env.reviews(CLEAN)
    first = env.close(item)
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"Running AI review for {item}: first review." in first.stdout

    env.open_pr(body(env.gh_calls("pr", "create")[-1]))
    env.commit(where, "app.py", "print('skip me')\n", "Small change\n\nProof list:\n- Done when: check: ok")
    skipped = env.close(item, "--no-review", "--by", "A Person", "--reason", "Docs only")
    assert skipped.returncode == 0, skipped.stdout + skipped.stderr
    assert f"Running automatic check for {item}: skipped review." in skipped.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["outcome"] == "clean"
    assert events[-1]["cause"] == "skipped review"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is True
    assert timings[-1]["outcome"] == "clean"
    assert timings[-1]["cause"] == "skipped review"
    assert timings[-1]["after_clean"] is False
    assert timings[-1]["mechanical"] is True

    # The intervening automatic skip broke the earlier clean AI review sequence.
    env.commit(where, "later.py", "print('later work')\n", "Later work\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    reviewed = env.close(item)
    assert reviewed.returncode == 0, reviewed.stdout + reviewed.stderr
    assert f"Running AI review for {item}: changes after skipped review." in reviewed.stdout
    assert "again after a clean review" not in reviewed.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["cause"] == "changes after skipped review"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is False
    assert timings[-1]["cause"] == "changes after skipped review"
    assert timings[-1]["after_clean"] is False
    assert timings[-1]["mechanical"] is False


def _case_switch_and_reviewer(env):
    # Automatic merge check (switch).
    toml = (env.repo.path / "forge.toml").read_text("utf-8")
    switch_item, _ = env.start(
        "let-the-agent-merge",
        "fix/let-the-agent-merge",
        ".factory/fixes/let-the-agent-merge.json",
        {
            "kind": "fix",
            "why": "Let the agent merge this repo's ready pull requests.",
            "done_when": 'The default branch\'s forge.toml sets merge = "agent".',
        },
        {"forge.toml": 'merge = "agent"\n' + toml},
    )
    switched = env.close(switch_item)
    assert switched.returncode == 0, switched.stdout + switched.stderr
    assert f"Running automatic check for {switch_item}: automatic merge check." in switched.stdout
    sw_events = _review_events(env, switch_item)
    sw_timings = _review_timings(env, switch_item)
    assert sw_events[-1]["cause"] == "automatic merge check"
    assert sw_events[-1]["after_clean"] is False
    assert sw_events[-1]["mechanical"] is True
    assert sw_timings[-1]["cause"] == "automatic merge check"
    assert sw_timings[-1]["mechanical"] is True

    # --reviewer does not invalidate reuse on a clean item and is not a cause on an edited item.
    item, where = env.start_fix()
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    env.open_pr(body(env.gh_calls("pr", "create")[-1]))
    before_calls = len(env.review_calls())
    reused = env.close(item, "--reviewer", "codex")
    assert reused.returncode == 0, reused.stdout + reused.stderr
    assert len(env.review_calls()) == before_calls
    assert "Running AI review" not in reused.stdout

    env.commit(where, "app.py", "print('edited')\n", "Edit app\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    edited = env.close(item, "--reviewer", "codex")
    assert edited.returncode == 0, edited.stdout + edited.stderr
    assert f"Running AI review for {item} again after a clean review: product code changed." in edited.stdout
    events = _review_events(env, item)
    assert events[-1]["cause"] == "product code changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False


def _case_main_merge_refresh(env, tmp_path: Path):
    # Path A: close.py refreshes clean review when main absorbs one of the reviewed product files.
    item, where = env.start_fix({"app.py": "print('absorbed')\n", "extra.py": "print('branch only')\n"})
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    initial_inputs = json.loads((where / ".factory/fixes" / f"{item}.json").read_text("utf-8"))["review"]["review_inputs"]
    pr_body_a = body(env.gh_calls("pr", "create")[-1])
    env.gh.respond("pr", "list", "--head", "fix/tidy-readme", stdout=json.dumps([
        {"number": 7, "state": "OPEN", "body": pr_body_a, "isDraft": False, "mergeStateStatus": "BEHIND"},
    ]))
    before_calls = len(env.review_calls())

    # Main absorbs app.py with the exact reviewed content, changing the branch's product diff.
    _advance_main(env, tmp_path, "app.py", "print('absorbed')\n", "main-writer-close")
    reused = env.close(item)
    assert reused.returncode == 0, reused.stdout + reused.stderr
    assert len(env.review_calls()) == before_calls
    refreshed_inputs = json.loads((where / ".factory/fixes" / f"{item}.json").read_text("utf-8"))["review"]["review_inputs"]
    assert refreshed_inputs["product"] != initial_inputs["product"]

    env.repo.git("commit", "--allow-empty", "-q", "-m",
                 "Update proof\n\nProof list:\n- Done when: check: updated proof after close refresh",
                 cwd=where)
    env.reviews(CLEAN)
    proof_close = env.close(item)
    assert proof_close.returncode == 0, proof_close.stdout + proof_close.stderr
    assert f"Running AI review for {item} again after a clean review: proof or functional check changed." in proof_close.stdout
    events = _review_events(env, item)
    assert events[-1]["cause"] == "proof or functional check changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False

    # Path B: merge.py refreshes clean review when main absorbs one of the reviewed product files.
    env.repo.git("fetch", "-q", "origin", "main")
    env.repo.git("merge", "-q", "--ff-only", "origin/main")
    _agent(env)
    item2, where2 = env.start(
        "merge-refresh-fix",
        "fix/merge-refresh-fix",
        ".factory/fixes/merge-refresh-fix.json",
        {"kind": "fix", "why": "Test merge refresh", "done_when": "Merge refreshes review inputs"},
        {"absorbed.py": "print('absorbed via merge')\n", "second.py": "print('second')\n"},
    )
    env.reviews(CLEAN)
    assert env.close(item2).returncode == 0
    initial_inputs2 = json.loads((where2 / ".factory/fixes" / f"{item2}.json").read_text("utf-8"))["review"]["review_inputs"]
    pr_body = body(env.gh_calls("pr", "create")[-1])
    head2 = env.repo.git("rev-parse", "HEAD", cwd=where2)
    env.gh.respond("pr", "list", "--head", "fix/merge-refresh-fix", stdout=json.dumps([
        {"number": 8, "state": "OPEN", "body": pr_body, "isDraft": False,
         "title": "Test merge refresh", "mergeStateStatus": "BEHIND",
         "baseRefName": "main", "headRefName": "fix/merge-refresh-fix",
         "headRefOid": head2, "isCrossRepository": False},
    ]))
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout=json.dumps([
        {"type": "required_status_checks",
         "parameters": {"strict_required_status_checks_policy": False}},
    ]))
    # Fail gh pr merge so forge merge refreshes state["review"] and stops before merging the PR.
    env.gh.respond("pr", "merge", exit=1, stderr="stop after refresh")
    # Main absorbs absorbed.py with the exact reviewed content, changing the branch's product diff.
    _advance_main(env, tmp_path, "absorbed.py", "print('absorbed via merge')\n", "main-writer-merge")
    merged = env.repo.forge("merge", item2)
    assert "main moved; Forge will merge it into this branch" in merged.stdout + merged.stderr
    refreshed_inputs2 = json.loads((where2 / ".factory/fixes" / f"{item2}.json").read_text("utf-8"))["review"]["review_inputs"]
    assert refreshed_inputs2["product"] != initial_inputs2["product"]

    env.repo.git("commit", "--allow-empty", "-q", "-m",
                 "Update proof\n\nProof list:\n- Done when: check: updated proof after merge refresh",
                 cwd=where2)
    env.reviews(CLEAN)
    proof_merge = env.close(item2)
    assert proof_merge.returncode == 0, proof_merge.stdout + proof_merge.stderr
    assert f"Running AI review for {item2} again after a clean review: proof or functional check changed." in proof_merge.stdout
    events2 = _review_events(env, item2)
    assert events2[-1]["cause"] == "proof or functional check changed"
    assert events2[-1]["after_clean"] is True


def _case_live_requirements_edit(env):
    item, _ = env.start_approved_task(STORY_DOC, "T1", {"app.py": "print('basket')\n"})
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    env.open_pr(body(env.gh_calls("pr", "create")[-1]))

    # Edit the live story plan in story/SHOP's worktree so review.task reads the updated requirements.
    story_tree = env.repo.path.parent / f"{env.repo.path.name}-story-SHOP"
    plan = (story_tree / "plans/SHOP.md").read_text("utf-8")
    env.commit(story_tree, "plans/SHOP.md",
               plan.replace("1. A shopper can save a basket.", "1. A shopper can save a basket and name it."),
               "Update story requirements")

    env.reviews(CLEAN)
    recheck = env.close(item)
    assert recheck.returncode == 0, recheck.stdout + recheck.stderr
    assert f"Running AI review for {item} again after a clean review: requirements changed." in recheck.stdout
    events = _review_events(env, item)
    assert events[-1]["cause"] == "requirements changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False


def _case_legacy_pre_upgrade_clean(env):
    item, where = env.start_fix()
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    env.open_pr(body(env.gh_calls("pr", "create")[-1]))

    # Simulate a pre-upgrade clean model review: remove cause/after_clean/mechanical from events.jsonl,
    # keeping the non-empty model on timings.jsonl.
    events_path = _forge_dir(env) / "events.jsonl"
    rows = [json.loads(line) for line in events_path.read_text("utf-8").splitlines() if line.strip()]
    for row in rows:
        if row.get("item") == item and row.get("event") == "review result":
            row.pop("mechanical", None)
            row.pop("cause", None)
            row.pop("after_clean", None)
    events_path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    # Confirm timings.jsonl has a non-empty model for that legacy review.
    timings_path = _forge_dir(env) / "timings.jsonl"
    trows = [json.loads(line) for line in timings_path.read_text("utf-8").splitlines() if line.strip()]
    for trow in trows:
        if trow.get("item") == item and trow.get("step") == "review":
            trow["model"] = trow.get("model") or "gpt-5.3-codex"
            trow.pop("mechanical", None)
            trow.pop("cause", None)
            trow.pop("after_clean", None)
    timings_path.write_text("".join(json.dumps(r) + "\n" for r in trows), encoding="utf-8")

    env.commit(where, "app.py", "print('post-upgrade')\n", "Post-upgrade edit\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    recheck = env.close(item)
    assert recheck.returncode == 0, recheck.stdout + recheck.stderr
    assert f"Running AI review for {item} again after a clean review: product code changed." in recheck.stdout
    events = _review_events(env, item)
    assert events[-1]["cause"] == "product code changed"
    assert events[-1]["after_clean"] is True
    assert events[-1]["mechanical"] is False


def _case_docs_only_mechanical(env):
    # Seed an eligible docs/ file on main, get a clean AI review first, then drop the code change
    # so an intervening mechanical docs-only check runs before a later product edit.
    env.commit(env.repo.path, "docs/guide.md", "# Guide\n\nOriginal text.\n", "Add guide")
    env.repo.git("push", "-q", "origin", "main")

    item, where = env.start_fix({"docs/guide.md": "# Guide\n\nUpdated text.\n", "app.py": "print('v1')\n"})
    env.reviews(CLEAN)
    first = env.close(item)
    assert first.returncode == 0, first.stdout + first.stderr
    assert f"Running AI review for {item}: first review." in first.stdout
    assert len(env.review_calls()) == 1

    # Remove app.py so only the in-place docs/guide.md edit remains -> mechanical docs-only review.
    env.open_pr(body(env.gh_calls("pr", "create")[-1]))
    (where / "app.py").unlink()
    env.repo.git("add", "-A", cwd=where)
    env.repo.git("commit", "-q", "-m", "Keep docs edit only\n\nProof list:\n- Done when: check: ok", cwd=where)
    docs_run = env.close(item)
    assert docs_run.returncode == 0, docs_run.stdout + docs_run.stderr
    assert f"Running automatic check for {item}: docs-only review." in docs_run.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["outcome"] == "clean"
    assert events[-1]["cause"] == "docs-only review"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is True
    assert timings[-1]["outcome"] == "clean"
    assert timings[-1]["cause"] == "docs-only review"
    assert timings[-1]["after_clean"] is False
    assert timings[-1]["mechanical"] is True
    assert len(env.review_calls()) == 1

    # Following product edit runs a model review; the intervening docs-only check broke after_clean.
    env.commit(where, "app.py", "print('now code')\n", "Add code\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    second = env.close(item)
    assert second.returncode == 0, second.stdout + second.stderr
    assert f"Running AI review for {item}: mechanical review invalidated." in second.stdout
    assert "again after a clean review" not in second.stdout
    events = _review_events(env, item)
    timings = _review_timings(env, item)
    assert events[-1]["cause"] == "mechanical review invalidated"
    assert events[-1]["after_clean"] is False
    assert events[-1]["mechanical"] is False
    assert timings[-1]["cause"] == "mechanical review invalidated"
    assert timings[-1]["after_clean"] is False
    assert timings[-1]["mechanical"] is False


@pytest.mark.parametrize("case", [
    "first_retry_and_product",
    "open_findings",
    "changes_after_skip",
    "switch_and_reviewer",
    "main_merge_refresh",
    "live_requirements_edit",
    "legacy_pre_upgrade_clean",
    "docs_only_mechanical",
])
def test_1_record_review_causes(env, tmp_path, case):
    if case == "first_retry_and_product":
        _case_first_retry_and_product(env)
    elif case == "open_findings":
        _case_open_findings(env)
    elif case == "changes_after_skip":
        _case_changes_after_skip(env)
    elif case == "switch_and_reviewer":
        _case_switch_and_reviewer(env)
    elif case == "main_merge_refresh":
        _case_main_merge_refresh(env, tmp_path)
    elif case == "live_requirements_edit":
        _case_live_requirements_edit(env)
    elif case == "legacy_pre_upgrade_clean":
        _case_legacy_pre_upgrade_clean(env)
    elif case == "docs_only_mechanical":
        _case_docs_only_mechanical(env)


def test_2_board_summarizes_repeat_reviews(env, tmp_path, monkeypatch):
    """Board --json and --out show review causes in activity and summarize repeat AI reviews."""
    began = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    at = lambda seconds: (began + timedelta(seconds=seconds)).isoformat()

    # Real close runs producing attributed repeats across blocked, clean, and failed outcomes.
    # Freeze FORGE_NOW per close so real close runs record exact 0.0s run intervals without jitter.
    monkeypatch.setenv("FORGE_NOW", at(500))
    item, where = env.start_fix()
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    env.open_pr(body(env.gh_calls("pr", "create")[-1]))

    # Repeat 1 (blocked): product code changed after clean AI review.
    monkeypatch.setenv("FORGE_NOW", at(520))
    env.commit(where, "app.py", "print('bug')\n", "Introduce bug\n\nProof list:\n- Done when: check: ok")
    env.reviews(blocked(finding("P0", "Buggy print", "app.py")))
    assert env.close(item).returncode == 1
    blocked_board = env.repo.forge("board", "--json")
    assert blocked_board.returncode == 0, blocked_board.stdout + blocked_board.stderr
    assert "Review blocked (product code changed)" in [
        e["line"] for e in json.loads(blocked_board.stdout)["events"]
    ]

    # Repair (not a repeat): open findings after blocked review.
    monkeypatch.setenv("FORGE_NOW", at(540))
    env.commit(where, "app.py", "print('fixed')\n", "Fix bug\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0

    # Repeat 2 (clean): product code changed after clean AI review.
    monkeypatch.setenv("FORGE_NOW", at(560))
    env.commit(where, "app.py", "print('clean v2')\n", "Update app\n\nProof list:\n- Done when: check: ok")
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0

    # Repeat 3 (failed): proof changed after clean AI review.
    monkeypatch.setenv("FORGE_NOW", at(580))
    env.repo.git("commit", "--allow-empty", "-q", "-m",
                 "Update proof\n\nProof list:\n- Done when: check: updated proof", cwd=where)
    env.reviews(FAILED, FAILED)
    assert env.close(item).returncode != 0

    # Append deterministic records for sign-off exclusion, pre-upgrade legacy handling,
    # queue-wait separation, and multi-repeat duration accumulation across blocked/clean/failed outcomes.
    extra_events = [
        # Client sign-off reviews run twice (both item == "client-signoff" and signoff: True) -> excluded.
        {"id": "so-1", "item": "client-signoff", "event": "review result", "outcome": "clean",
         "signoff": True, "at": at(0)},
        {"id": "so-2", "item": "client-signoff", "event": "review result", "outcome": "clean",
         "signoff": True, "after_clean": True, "mechanical": False, "cause": "product code changed", "at": at(10)},
        {"id": "so-3", "item": "proto-fix", "event": "review result", "outcome": "clean",
         "signoff": True, "after_clean": True, "mechanical": False, "cause": "product code changed", "at": at(20)},
        # Pre-upgrade mechanical upgrade review (no model in timings) followed by model review -> NOT a repeat.
        {"id": "leg-mech-1", "item": "legacy-upgrade", "event": "review result", "round": 1,
         "outcome": "clean", "at": at(100)},
        {"id": "leg-mech-2", "item": "legacy-upgrade", "event": "review result", "round": 2,
         "outcome": "clean", "at": at(120)},
        # Confirmed pre-upgrade clean-to-clean model repeat (both have model in timings) -> "unattributed".
        {"id": "leg-mod-1", "item": "legacy-model", "event": "review result", "round": 1,
         "outcome": "clean", "at": at(210)},
        {"id": "leg-mod-2", "item": "legacy-model", "event": "review result", "round": 2,
         "outcome": "clean", "at": at(224)},
        # Repeat review that waited 60s in line before 5s of active review (modeled on test_14).
        {"id": "q-prev", "item": "queued-fix", "event": "review result", "round": 1,
         "outcome": "clean", "cause": "first review", "after_clean": False, "mechanical": False, "at": at(300)},
        {"id": "q-run", "item": "queued-fix", "event": "run start", "kind": "review", "round": 2, "at": at(400)},
        {"id": "q-join", "item": "queued-fix", "event": "lane joined", "kind": "review", "round": 2,
         "lane_id": "q-lane", "at": at(400)},
        {"id": "q-admit", "item": "queued-fix", "event": "lane admitted", "kind": "review", "round": 2,
         "lane_id": "q-lane", "at": at(460)},
        {"id": "q-end", "item": "queued-fix", "event": "run end", "kind": "review", "round": 2,
         "run_id": "q-run", "at": at(465)},
        {"id": "q-res", "item": "queued-fix", "event": "review result", "round": 2, "review_round": 2,
         "outcome": "clean", "findings": [], "cause": "tests or workflows changed",
         "after_clean": True, "mechanical": False, "at": at(465)},
        # Multiple repeats of the same cause with deterministic durations (blocked 7.3s + clean 2.4s = 9.7s)
        # plus a failed repeat (3.6s) to verify accumulation across all outcomes.
        {"id": "t-run-1", "item": "timed-fix", "event": "run start", "kind": "review", "round": 2, "at": at(600)},
        {"id": "t-end-1", "item": "timed-fix", "event": "run end", "kind": "review", "round": 2,
         "run_id": "t-run-1", "at": at(607.3)},
        {"id": "t-res-1", "item": "timed-fix", "event": "review result", "round": 2, "review_round": 2,
         "outcome": "blocked", "cause": "product code changed",
         "after_clean": True, "mechanical": False, "at": at(607.3)},
        {"id": "t-run-2", "item": "timed-fix", "event": "run start", "kind": "review", "round": 3, "at": at(620)},
        {"id": "t-end-2", "item": "timed-fix", "event": "run end", "kind": "review", "round": 3,
         "run_id": "t-run-2", "at": at(622.4)},
        {"id": "t-res-2", "item": "timed-fix", "event": "review result", "round": 3, "review_round": 3,
         "outcome": "clean", "cause": "product code changed",
         "after_clean": True, "mechanical": False, "at": at(622.4)},
        {"id": "t-run-3", "item": "timed-fix", "event": "run start", "kind": "review", "round": 4, "at": at(640)},
        {"id": "t-end-3", "item": "timed-fix", "event": "run end", "kind": "review", "round": 4,
         "run_id": "t-run-3", "at": at(643.6)},
        {"id": "t-res-3", "item": "timed-fix", "event": "review result", "round": 4, "review_round": 4,
         "outcome": "failed", "cause": "proof or functional check changed",
         "after_clean": True, "mechanical": False, "at": at(643.6)},
    ]
    extra_timings = [
        {"item": "legacy-upgrade", "step": "review", "round": 1, "start": at(99), "seconds": 1.0, "outcome": "clean"},
        {"item": "legacy-upgrade", "step": "review", "round": 2, "start": at(115), "seconds": 5.0,
         "outcome": "clean", "model": "gpt-5.3-codex"},
        {"item": "legacy-model", "step": "review", "round": 1, "start": at(205), "seconds": 5.0,
         "outcome": "clean", "model": "gpt-5.3-codex"},
        {"item": "legacy-model", "step": "review", "round": 2, "start": at(220), "seconds": 4.2,
         "outcome": "clean", "model": "gpt-5.3-codex"},
        {"item": "queued-fix", "step": "review", "round": 2, "start": at(400), "seconds": 65.0,
         "outcome": "clean", "model": "gpt-5.3-codex", "cause": "tests or workflows changed",
         "after_clean": True, "mechanical": False},
        {"item": "timed-fix", "step": "review", "round": 2, "start": at(600), "seconds": 7.3,
         "outcome": "blocked", "model": "gpt-5.3-codex", "cause": "product code changed",
         "after_clean": True, "mechanical": False},
        {"item": "timed-fix", "step": "review", "round": 3, "start": at(620), "seconds": 2.4,
         "outcome": "clean", "model": "gpt-5.3-codex", "cause": "product code changed",
         "after_clean": True, "mechanical": False},
        {"item": "timed-fix", "step": "review", "round": 4, "start": at(640), "seconds": 3.6,
         "outcome": "failed", "model": "gpt-5.3-codex", "cause": "proof or functional check changed",
         "after_clean": True, "mechanical": False},
    ]
    forge_dir = _forge_dir(env)
    with (forge_dir / "events.jsonl").open("a", encoding="utf-8") as handle:
        for row in extra_events:
            handle.write(json.dumps(row) + "\n")
    with (forge_dir / "timings.jsonl").open("a", encoding="utf-8") as handle:
        for row in extra_timings:
            handle.write(json.dumps(row) + "\n")

    board_json = env.repo.forge("board", "--json")
    assert board_json.returncode == 0, board_json.stdout + board_json.stderr
    out_file = tmp_path / "board.json"
    board_out = env.repo.forge("board", "--out", str(out_file))
    assert board_out.returncode == 0, board_out.stdout + board_out.stderr

    for data in (json.loads(board_json.stdout), json.loads(out_file.read_text("utf-8"))):
        lines = [e["line"] for e in data["events"]]
        assert "Review blocked (product code changed)" in lines
        assert "Review clean (product code changed)" in lines
        assert "Review failed (proof or functional check changed)" in lines
        assert "Review clean (tests or workflows changed)" in lines
        # Pre-upgrade event with no cause preserves the exact existing format.
        assert "Review clean" in lines

        repeats = data["review_repeats"]
        assert repeats["total"] == 8
        assert repeats["clean"] == 4
        assert repeats["blocked"] == 2
        assert repeats["failed"] == 2
        assert repeats["seconds"] == 22.5

        by_cause = repeats["by_cause"]
        assert by_cause == [
            {
                "cause": "product code changed",
                "count": 4,
                "clean": 2,
                "blocked": 2,
                "failed": 0,
                "seconds": 9.7,
            },
            {
                "cause": "proof or functional check changed",
                "count": 2,
                "clean": 0,
                "blocked": 0,
                "failed": 2,
                "seconds": 3.6,
            },
            {
                "cause": "tests or workflows changed",
                "count": 1,
                "clean": 1,
                "blocked": 0,
                "failed": 0,
                "seconds": 5.0,
            },
            {
                "cause": "unattributed",
                "count": 1,
                "clean": 1,
                "blocked": 0,
                "failed": 0,
                "seconds": 4.2,
            },
        ]
