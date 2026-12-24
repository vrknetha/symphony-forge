"""Pull request 'How it went' shows builder model and effort, tokens, change size and cost status.

Test-audit: protects the end-to-end PR 'How it went' usage summary contract through real Forge
commands (`forge work`, `forge read`, `forge close`, `forge board --json`) with external provider
CLIs faked only at their process edge. A change to run recording, token aggregation, PR history
refresh, diff size calculation, exclusions, or PR rendering could omit the build model/effort,
corrupt round lines, place lines outside How it went, double-count tokens on refresh, drop review
retries or plan reads, misclassify change size or boundaries, or leak token/cost fields onto the
board. Closest existing tests are `tests/test_effort_records.py` and
`tests/test_item_time_history.py`; no existing test asserts these PR lines. No production seam is
added. This file also checks that a repeat close keeps the single run-details fold and readable
history comments while the board CLI reads equal history and totals from old and folded bodies.
Test 4 is extended because its board check did not compare the two body formats. There is no new
production seam.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

import pytest

from conftest import ROOT, _install
from test_close import (CLEAN, FAILED, GREEN, STORY_DOC, approve_story, blocked, body, env,  # noqa: F401
                        finding, report, run)
from test_item_time_history import row
from test_story import worktree

STORY = "FORGE-PRUSAGE-1"
pytestmark = pytest.mark.platform

CODEX_EDGE_STUB = '''#!{python}
import json, os, pathlib, runpy, sys

args = sys.argv[1:]
if "exec" in args:
    print(json.dumps({{"type": "thread.started", "thread_id": "rev-thread-1"}}), flush=True)
    if not os.environ.get("STUB_REVIEW_NO_USAGE"):
        print(json.dumps({{
            "type": "turn.completed",
            "usage": {{"input_tokens": 5000, "cached_input_tokens": 2000, "output_tokens": 400}},
        }}), flush=True)
    sys.exit(0)
runpy.run_path(str(pathlib.Path(__file__).resolve().with_name("codex-app-server")), run_name="__main__")
'''


def _configure_codex(env, tmp_path, monkeypatch):
    """Install external-edge Codex stub for both app-server (work/read) and exec (review)."""
    env.repo.enable_codex_sdk()
    _install(env.repo.bin, "codex-app-server", (ROOT / "tests/stubs/codex-app-server").read_text("utf-8"))
    _install(env.repo.bin, "codex", CODEX_EDGE_STUB.format(python=sys.executable))
    program = env.repo.bin / ("codex.cmd" if os.name == "nt" else "codex")
    monkeypatch.setenv("CODEX_BIN", str(program))
    home = tmp_path / "codex-home"
    home.mkdir(exist_ok=True)
    (home / "config.toml").write_text(
        f'[projects.{json.dumps(str(env.repo.path))}]\ntrust_level = "trusted"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("CODEX_THREAD_ID", "coordinator")
    monkeypatch.delenv("CLAUDECODE", raising=False)
    version = env.repo.forge("--version").stdout.split()[-1]
    env.repo.write(
        "forge.toml",
        f'version = "{version}"\n'
        'tools = "codex"\n'
        'workers = "codex"\n'
        'test_place = "ci"\n'
        'checks = ["tests", "forge-pr-check"]\n'
        'interfaces = ["**/routes/**"]\n'
        'models.build = { model = "gpt-6.1-sol", effort = "low" }\n'
        'models.fix = { model = "gpt-6.1-sol", effort = "low" }\n'
        'models.lite = { model = "gpt-6.1-sol", effort = "low" }\n'
        'models.grill.codex = { model = "gpt-6.1-terra", effort = "max" }\n'
        'models.review.codex = { model = "gpt-6.1-terra", effort = "max" }\n',
    )
    env.repo.git("add", "forge.toml")
    env.repo.git("commit", "-q", "-m", "Configure Codex builder and reviewer")
    env.repo.git("push", "-q", "origin", "main")


def _pr_body(env):
    calls = [c for c in env.gh_calls("pr") if "--body-file" in c]
    return body(calls[-1])


def _how_it_went(pr_body: str) -> str:
    managed = re.search(r"<!-- forge:begin -->(.*?)<!-- forge:end -->", pr_body, re.S)
    assert managed, "PR body missing managed forge block"
    section = re.search(r"## How it went\n\n(.*?)\n<!-- forge:history ", managed[1], re.S)
    assert section, "PR body missing '## How it went' section"
    return section[1]


def _run_details(pr_body: str) -> str:
    details = re.search(r"<details>\n<summary>Forge run details</summary>\n\n(.*?)\n</details>",
                        pr_body, re.S)
    assert details, "PR body must keep one closed run-details section"
    assert pr_body.count("<summary>Forge run details</summary>") == 1
    assert pr_body.count("<details>") == pr_body.count("</details>") == 1
    for kind in ("history", "time-record"):
        marker = re.search(rf"<!-- forge:{kind} (\{{.*?\}}) -->", details[1], re.S)
        assert marker, f"PR body missing its {kind} comment"
        json.loads(marker[1])
    return details[1]


def _board_totals_for_body(env, item, body):
    branch = f"fix/{item}"
    head = env.repo.git("ls-remote", "origin", f"refs/heads/{branch}").split()[0]
    env.gh.respond("pr", "list", "--state", "open", stdout=json.dumps([{
        "number": 7, "headRefName": branch, "headRefOid": head, "state": "OPEN",
        "title": "Keep the basket", "url": "https://github.com/acme/shop/pull/7",
        "isDraft": False, "body": body,
    }]))
    # Board pull request lists are cached for a minute; each CLI read must see this body.
    for cache in env.tmp.rglob("prs-cache.json"):
        cache.unlink()
    board_row = row(env.repo, item)
    return {key: board_row[key] for key in ("time_breakdown", "rounds")}


def _new_fix(env, slug="usage-fix", changes=None):
    env.gh.respond("pr", "list", stdout="[]")
    fix, where = env.start(slug, f"fix/{slug}", f".factory/fixes/{slug}.json",
                           {"why": "Test usage", "done_when": "Usage is shown"},
                           changes=changes or {"feature.py": "print('hello')\n"})
    env.checks(GREEN)
    return fix, where


def test_1_pr_how_it_went_shows_build_model_and_effort(env, tmp_path, monkeypatch):
    _configure_codex(env, tmp_path, monkeypatch)
    fix, where = _new_fix(env, "build-model")
    worked = env.repo.forge("work", fix)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    env.commit(where, "feature.py", "print('built')\n", "Implement fix\n\nProof list:\n- Done when: check: synthetic fixture")
    env.reviews({"exit": 0, "report": report(finding("P2", "Clarify the usage label", "feature.py"))})
    closed = env.close(fix)
    assert closed.returncode == 0, closed.stdout + closed.stderr

    published = _pr_body(env)
    _run_details(published)
    section = _how_it_went(published)
    elapsed = r"(?:unknown|\d+ (?:seconds?|minutes?|hours?))"
    assert re.search(
        rf"^working: {elapsed}; waiting: {elapsed}; unmeasured time: {elapsed}\n\n"
        rf"building: {elapsed}; own tests: {elapsed}; reviewing: {elapsed}; fixing findings: {elapsed}; "
        rf"waiting for CI: {elapsed}; waiting in line: {elapsed}; waiting for the owner: {elapsed}\n\n"
        rf"Round 1: built at low; building completed \({elapsed}\); review clean \({elapsed}\); "
        rf"CI passed \({elapsed}\); (?:in line {elapsed}; )?"
        r"waiting for the owner \(ongoing\); findings: 1 new, 0 repeated — P2 Clarify the usage label \(feature\.py\)\n\n"
        r"Build: gpt-6\.1-sol at low$", section, re.M
    ), section
    assert sum(line.startswith("Round 1: ") for line in section.splitlines()) == 1, section
    assert sum(line.startswith("Build: ") for line in section.splitlines()) == 1, section


def test_2_pr_how_it_went_shows_token_totals_coverage_and_shortened_history(env, tmp_path, monkeypatch):
    _configure_codex(env, tmp_path, monkeypatch)

    # Case A: 3 real build runs (2 with tokens, 1 without), review retry with tokens,
    # and a real PR refresh through gh pr list -> gh pr edit without double-counting.
    fix, where = _new_fix(env, "token-coverage")
    # Build run 1: low effort, reports 1,200 / 1,000 / 300.
    assert env.repo.forge("work", fix).returncode == 0
    env.commit(where, "feature.py", "print('v1')\n", "Round 1\n\nProof list:\n- Done when: check: synthetic fixture")
    # Close 1: Autoreview fails attempt 1 after running codex exec, then passes attempt 2; CI fails so effort rises.
    env.reviews(FAILED, CLEAN)
    env.checks([run("tests", "failure"), run("forge-pr-check")])
    env.gh.respond("pr", "checks", stdout=json.dumps([
        {"name": "tests", "bucket": "fail", "link": "https://github.com/acme/shop/actions/runs/1/job/1"},
        {"name": "forge-pr-check", "bucket": "pass", "link": "https://github.com/acme/shop/actions/runs/1/job/2"},
    ]))
    env.gh.respond("run", "view", stdout="failed check output\n")
    first_close = env.close(fix)
    assert first_close.returncode == 1, first_close.stdout + first_close.stderr
    env.open_pr(_pr_body(env))

    # Build run 2: high effort, reports 1,200 / 1,000 / 300, pauses with a question.
    monkeypatch.setenv("STUB_CODEX_TEXT", "Question: Keep the existing fallback?")
    assert env.repo.forge("work", fix).returncode == 0
    monkeypatch.delenv("STUB_CODEX_TEXT")

    # Build run 3: high effort, reports NO tokens.
    monkeypatch.setenv("STUB_CODEX_NO_USAGE", "1")
    assert env.repo.forge("work", fix, "--note", "Yes, keep it.").returncode == 0
    monkeypatch.delenv("STUB_CODEX_NO_USAGE")

    env.commit(where, "feature.py", "print('v2')\n", "Round 2\n\nProof list:\n- Done when: check: synthetic fixture")
    env.checks(GREEN)
    env.reviews(CLEAN)
    second_close = env.close(fix)
    assert second_close.returncode == 0, second_close.stdout + second_close.stderr
    ready_body = _pr_body(env)
    _run_details(ready_body)
    ready_section = _how_it_went(ready_body)
    assert "Build: gpt-6.1-sol at low, gpt-6.1-sol at high" in ready_section
    assert "Build tokens: input 2,400 (cached 2,000), output 600; 2 of 3 runs reported tokens" in ready_section
    # 2 review runs from Close 1 (retry + pass) + 1 review run from Close 2 = 3 runs x (5000, 2000, 400).
    assert "Review tokens: input 15,000 (cached 6,000), output 1,200" in ready_section

    # Real PR refresh: return ready_body from gh pr list and close again.
    edits_before = len(env.gh_calls("pr", "edit"))
    env.open_pr(ready_body)
    third_close = env.close(fix)
    assert third_close.returncode == 0, third_close.stdout + third_close.stderr
    assert len(env.gh_calls("pr", "edit")) > edits_before
    refreshed_body = _pr_body(env)
    _run_details(refreshed_body)
    refreshed_section = _how_it_went(refreshed_body)
    assert "Build tokens: input 2,400 (cached 2,000), output 600; 2 of 3 runs reported tokens" in refreshed_section
    assert "Review tokens: input 15,000 (cached 6,000), output 1,200" in refreshed_section

    # Case B: all runs report no tokens -> "no tokens recorded" and no zero totals.
    fix_none, where_none = _new_fix(env, "no-tokens")
    monkeypatch.setenv("STUB_CODEX_NO_USAGE", "1")
    monkeypatch.setenv("STUB_REVIEW_NO_USAGE", "1")
    assert env.repo.forge("work", fix_none).returncode == 0
    env.commit(where_none, "feature.py", "print('none')\n", "Work\n\nProof list:\n- Done when: check: synthetic fixture")
    env.reviews(CLEAN)
    assert env.close(fix_none).returncode == 0
    monkeypatch.delenv("STUB_CODEX_NO_USAGE")
    monkeypatch.delenv("STUB_REVIEW_NO_USAGE")
    none_section = _how_it_went(_pr_body(env))
    assert "Build tokens: no tokens recorded" in none_section
    assert "Review tokens: no tokens recorded" in none_section
    assert "input 0" not in none_section

    # Case C: shortened history through real compaction adds the notice sentence inside How it went.
    env.use_local_tests()
    env.repo.git("merge", "--no-edit", "origin/main", cwd=where)
    env.open_pr(refreshed_body)
    env.commit(where, "feature.py", "print('v3')\n", "Round 3\n\nProof list:\n- Done when: check: synthetic fixture")
    many = [finding("P0", "Main blocker", "feature.py"),
            *(finding("P2", f"Detailed note {i} " + "x" * 160, "feature.py") for i in range(110))]
    env.reviews(blocked(*many))
    blocked_close = env.close(fix)
    assert blocked_close.returncode == 1, blocked_close.stdout + blocked_close.stderr
    compact_section = _how_it_went(_pr_body(env))
    assert "Earlier history was shortened; its earlier models are not shown." in compact_section

    # Case D: an existing story PR gets its own real plan read when close retries the history rebuild.
    with monkeypatch.context() as reader:
        reader.delenv("CODEX_THREAD_ID", raising=False)
        reader.setenv("CLAUDECODE", "1")
        reader.setenv("STUB_CODEX_TEXT", "No findings.")
        approve_story(env.repo, STORY_DOC)
    story_path = worktree(env.repo, "story/SHOP")
    env.repo.git("push", "-q", "origin", "HEAD:refs/pull/8/head", cwd=story_path)
    env.gh.respond("pr", "list", "--state", "open", stdout=json.dumps([
        {"number": 8, "state": "OPEN", "headRefName": "story/SHOP", "body": ""},
    ]))
    env.gh.respond("pr", "list", "--head", stdout="[]")
    env.gh.respond("api", "graphql", "--paginate", stdout="")
    (env.repo.path / ".git/forge/backfill-pending").touch()
    env.reviews(CLEAN)
    task, _ = env.start_task()
    task_close = env.close(task)
    assert task_close.returncode == 0, task_close.stdout + task_close.stderr
    story_edits = env.gh_calls("pr", "edit", "8")
    assert story_edits, task_close.stdout + task_close.stderr
    read_lines = [line for line in _how_it_went(body(story_edits[-1])).splitlines()
                  if line.startswith("Plan read tokens:")]
    assert read_lines == ["Plan read tokens: input 1,200 (cached 1,000), output 300"]
    task_pr = env.gh_calls("pr", "create", path="task/SHOP-T1")
    assert task_pr, task_close.stdout + task_close.stderr
    assert "Plan read tokens:" not in _how_it_went(body(task_pr[-1]))


def test_3_pr_how_it_went_shows_change_size_for_fix_and_task(env):
    # Pre-seed an existing product file (for deletions) and .gitattributes (for generated exclusion) on main.
    env.repo.write("existing.py", "".join(f"old_{i} = {i}\n" for i in range(15)))
    env.repo.write(".gitattributes", "gen.lock linguist-generated=true\n")
    env.repo.git("add", "existing.py", ".gitattributes")
    env.repo.git("commit", "-q", "-m", "Add baseline file and generated attribute")
    env.repo.git("push", "-q", "origin", "main")

    # S upper boundary (100 lines) across 3 product files (10 removed + 40 added + 50 added),
    # while ignoring test, doc, and generated files in the same change.
    fix_s, _ = _new_fix(env, "size-s", {
        "existing.py": "".join(f"old_{i} = {i}\n" for i in range(5)),  # 10 lines removed
        "part_a.py": "".join(f"a_{i} = {i}\n" for i in range(40)),     # 40 lines added
        "part_b.py": "".join(f"b_{i} = {i}\n" for i in range(50)),     # 50 lines added
        "tests/test_extra.py": "".join(f"t_{i} = {i}\n" for i in range(25)),
        "docs/notes.md": "# Notes\n" * 15,
        "gen.lock": "".join(f"pkg-{i}=1.0\n" for i in range(50)),
    })
    env.reviews(CLEAN)
    assert env.close(fix_s).returncode == 0
    assert "Size: S (100 lines in 3 files)" in _how_it_went(_pr_body(env))

    # Only a test file and a generated file -> no product lines.
    fix_test_only, _ = _new_fix(env, "size-test-only", {
        "tests/test_only.py": "def test_ok():\n    assert True\n",
        "gen.lock": "pkg-1=2.0\n",
    })
    env.reviews(CLEAN)
    assert env.close(fix_test_only).returncode == 0
    assert "Size: no product lines" in _how_it_went(_pr_body(env))

    # Only docs -> no product lines.
    fix_doc, _ = _new_fix(env, "size-doc", {"docs/guide.md": "# Guide\nSome docs.\n"})
    env.reviews(CLEAN)
    assert env.close(fix_doc).returncode == 0
    assert "Size: no product lines" in _how_it_went(_pr_body(env))

    # M lower boundary: 101 product lines in 1 file.
    fix_m_low, _ = _new_fix(env, "size-m-low", {"feature.py": "".join(f"m{i} = {i}\n" for i in range(101))})
    env.reviews(CLEAN)
    assert env.close(fix_m_low).returncode == 0
    assert "Size: M (101 lines in 1 file)" in _how_it_went(_pr_body(env))

    # M upper boundary: 400 product lines in 2 files.
    fix_m_high, _ = _new_fix(env, "size-m-high", {
        "feature_a.py": "".join(f"a{i} = {i}\n" for i in range(200)),
        "feature_b.py": "".join(f"b{i} = {i}\n" for i in range(200)),
    })
    env.reviews(CLEAN)
    assert env.close(fix_m_high).returncode == 0
    assert "Size: M (400 lines in 2 files)" in _how_it_went(_pr_body(env))

    # L lower boundary: 401 product lines.
    fix_l, _ = _new_fix(env, "size-l", {"feature.py": "".join(f"l{i} = {i}\n" for i in range(401))})
    env.reviews(CLEAN)
    assert env.close(fix_l).returncode == 0
    assert "Size: L (401 lines in 1 file)" in _how_it_went(_pr_body(env))

    # Blocked close has no ready record -> no Size line.
    env.use_local_tests()
    fix_blocked, _ = _new_fix(env, "size-blocked")
    env.reviews(blocked(finding("P0", "Crash on load", "feature.py")))
    assert env.close(fix_blocked).returncode == 1
    assert "Size:" not in _how_it_went(_pr_body(env))

    # Task item shows the same Size line.
    env.gh.respond("pr", "list", stdout="[]")
    task_item, _ = env.start_task(changes={"feature.py": "".join(f"t{i} = {i}\n" for i in range(12))})
    env.checks(GREEN)
    env.reviews(CLEAN)
    assert env.close(task_item).returncode == 0
    assert "Size: S (12 lines in 1 file)" in _how_it_went(_pr_body(env))


def test_4_pr_how_it_went_shows_cost_unavailable_and_board_unchanged(env, monkeypatch):
    fix, _ = _new_fix(env, "cost-check")
    env.reviews(CLEAN)
    assert env.close(fix).returncode == 0
    published = _pr_body(env)
    section = _how_it_went(published)
    assert "Cost: unavailable" in section
    assert not re.search(r"\$\d", section)
    item_row = row(env.repo, fix)
    for forbidden in ("cost", "tokens", "input_tokens", "output_tokens", "build_tokens", "size"):
        assert forbidden not in item_row
    _run_details(published)
    legacy = published.replace("<details>\n<summary>Forge run details</summary>\n\n", "", 1)
    legacy = legacy.replace("\n</details>", "", 1)
    # Use a clone with no local Forge records, so the CLI must read the supplied PR body.
    original = env.repo.path
    peer = env.tmp / "board-peer"
    env.repo.git("clone", "-q", env.repo.git("remote", "get-url", "origin"), str(peer))
    env.repo.path = peer
    monkeypatch.setenv("FORGE_NOW", datetime.now(timezone.utc).isoformat())
    try:
        old_totals = _board_totals_for_body(env, fix, legacy)
        new_totals = _board_totals_for_body(env, fix, published)
    finally:
        env.repo.path = original
    assert old_totals["rounds"]
    assert old_totals == new_totals


def _publish_receipts(repo, item, receipts, *, published=""):
    """Write usage attempt receipts to the local event log and publish via time_records.how_it_went."""
    import subprocess
    from pathlib import Path
    src = str(Path(__file__).resolve().parents[1] / "src")
    script = f"""
import json
from pathlib import Path
from forge.workflows import run_usage, time_records

top = Path({json.dumps(repo.path.as_posix())})
events_path = top / ".git/forge/events.jsonl"
events_path.parent.mkdir(parents=True, exist_ok=True)
events_path.write_text("", "utf-8")
for raw in json.loads({json.dumps(json.dumps(receipts))}):
    receipt = run_usage.build_receipt(
        {json.dumps(item)}, raw["activity"], attempt_id=raw["attempt_id"],
        run_id=raw["run_id"], model=raw["model"], billing=raw["billing"],
        started_at=raw["started_at"], ended_at=raw["ended_at"],
        duration_seconds=raw["duration_seconds"], status="completed",
        tokens=raw["tokens"],
    )
    run_usage.record_attempt(top, receipt, round_number=1)
history = time_records.how_it_went(top, {json.dumps(item)}, {{"status": "open", "round": 1}}, {json.dumps(published)})
body = f"<!-- forge:begin -->\\n{{history}}\\n<!-- forge:end -->"
print(json.dumps({{"body": body, "parsed": time_records.view_body(body)}}))
"""
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repo.path,
        env={**os.environ, "PYTHONPATH": src},
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(done.stdout)
    return data["body"], data["parsed"]


def test_5_pr_how_it_went_prices_cache_writes_mixed_billing_and_unpriced_models(env, monkeypatch):
    def receipt(aid, *, model="claude-sonnet-5-6", activity="build", billing="api_key",
                started="2026-10-15T10:00:00+00:00", tokens=None):
        return {
            "attempt_id": aid, "run_id": f"run-{aid}", "activity": activity,
            "model": model, "billing": billing, "started_at": started,
            "ended_at": started, "duration_seconds": 1.5, "tokens": tokens,
        }

    # 1. Both cache-write durations (5m and 1h) priced separately for claude-sonnet-5-6.
    #    1M * ($2.00 + $0.10 + $2.50 + $4.00 + $10.00) = $18.60
    body_split, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("split-1", tokens={
            "uncached_input_tokens": 1_000_000,
            "cache_read_tokens": 1_000_000,
            "cache_write_5m_tokens": 1_000_000,
            "cache_write_1h_tokens": 1_000_000,
            "output_tokens": 1_000_000,
        }),
    ])
    section_split = _how_it_went(body_split)
    assert "Cost: $18.60 estimated API cost" in section_split
    assert "5-minute rate" not in section_split

    # 2. Unspecified cache-write duration falls back to the 5-minute rate with explanation.
    #    1M * $2.50 = $2.50
    body_fallback, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("fb-1", tokens={"cache_write_tokens": 1_000_000}),
    ])
    section_fallback = _how_it_went(body_fallback)
    assert "Cost: $2.50 estimated API cost (unspecified cache writes priced at 5-minute rate)" in section_fallback

    # 3. Reasoning tokens already inside output_tokens are not charged twice.
    #    gpt-6.1-sol: 1M output * $10.00 = $10.00 (not $15.00)
    body_reason, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("reason-1", model="gpt-6.1-sol", tokens={"output_tokens": 1_000_000, "reasoning_tokens": 500_000}),
    ])
    assert "Cost: $10.00 estimated API cost" in _how_it_went(body_reason)

    # 4. Mixed billing: api_key priced ($10.00) + plan shown as "on plan" (no dollar charge).
    body_mixed, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("mix-api", billing="api_key", tokens={"output_tokens": 1_000_000}),
        receipt("mix-plan", billing="plan", tokens={"output_tokens": 1_000_000}),
    ])
    section_mixed = _how_it_went(body_mixed)
    assert "Cost: $10.00 estimated API cost (plan runs on plan)" in section_mixed

    # 5. Partial data: one priced API-key attempt + one attempt with missing usage.
    body_partial, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("part-1", billing="api_key", tokens={"output_tokens": 1_000_000}),
        receipt("part-2", billing="api_key", tokens=None),
    ])
    section_partial = _how_it_went(body_partial)
    assert "Cost: $10.00 partial estimated API cost (some runs have missing tokens)" in section_partial

    # 6. Unpriced model stays unpriced with no dollar amount.
    body_unpriced, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("up-1", model="unknown-model-x", billing="api_key", tokens={"output_tokens": 1_000_000}),
    ])
    section_unpriced = _how_it_went(body_unpriced)
    assert "Cost: unavailable" in section_unpriced
    assert not re.search(r"\$\d", section_unpriced)

    # 7. Native Claude Code confirmed plan receipt (Plan read note 2): tokens + "on plan", no dollars.
    body_plan, parsed_plan = _publish_receipts(env.repo, "price-fix", [
        receipt("native-plan", model="claude-sonnet-5-6", billing="plan", tokens={
            "uncached_input_tokens": 200_000,
            "cache_read_tokens": 100_000,
            "output_tokens": 50_000,
        }),
    ])
    section_plan = _how_it_went(body_plan)
    assert "Build tokens: input 300,000 (cached 100,000), output 50,000; on plan" in section_plan
    assert "Cost: on plan" in section_plan
    assert not re.search(r"\$\d", section_plan)
    # Round-trip through PR body reader retains exact group and billing.
    assert parsed_plan["usage"]["groups"][0]["billing"] == "plan"

    # 8. Uncertain billing stays unpriced with no dollar amount.
    body_unknown, _ = _publish_receipts(env.repo, "price-fix", [
        receipt("native-unk", model="claude-sonnet-5-6", billing="unknown", tokens={"output_tokens": 50_000}),
    ])
    section_unknown = _how_it_went(body_unknown)
    assert "Cost: unavailable" in section_unknown
    assert not re.search(r"\$\d", section_unknown)

    # 9. End-to-end native Claude Code SubagentStop hook + handback + forge close with stubbed
    #    claude auth status --json -> plan billing reaches the pull request with "; on plan" and no $.
    import subprocess
    from test_tools_native_work import Session
    claude_bin = env.repo.bin / "claude"
    prev_claude = claude_bin.read_text("utf-8") if claude_bin.exists() else None
    claude_bin.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "if sys.argv[1:4] == ['auth', 'status', '--json']:\n"
        "    print(json.dumps({'loggedIn': True, 'apiProvider': 'firstParty', 'authMethod': 'claude.ai'}))\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    claude_bin.chmod(0o755)
    try:
        native_fix, native_where = _new_fix(env, "native-plan-pr")
        assert env.repo.forge("sync", cwd=native_where).returncode == 0
        env.repo.write("forge.local.toml", 'workers = "claude"\n')
        child_transcript = env.tmp / "native-plan-child.jsonl"
        child_transcript.write_text(json.dumps({
            "type": "assistant",
            "message": {
                "id": "resp-native-plan",
                "model": "claude-sonnet-5-6",
                "usage": {
                    "input_tokens": 200_000,
                    "cache_read_input_tokens": 100_000,
                    "output_tokens": 50_000,
                },
            },
        }) + "\n", encoding="utf-8")
        with monkeypatch.context() as native_ctx:
            native_ctx.delenv("CODEX_THREAD_ID", raising=False)
            native_ctx.setenv("CLAUDECODE", "1")
            native_ctx.setenv("CLAUDE_CODE_SESSION_ID", "native-plan-sess")
            host = Session(env.repo, env.tmp / "claude-host", "claude-session")
            try:
                offered = host.forge("work", native_fix)
                assert offered.returncode == 0, offered.stdout + offered.stderr
                rnd = int(re.search(r"--round (\d+)", offered.stdout)[1])
                hook_cmd = json.loads((native_where / ".claude/settings.json").read_text("utf-8"))["hooks"]["SubagentStop"][0]["hooks"][0]["command"]
                stop_payload = {
                    "hook_event_name": "SubagentStop",
                    "session_id": "native-plan-sess",
                    "agent_id": "native-plan-agent",
                    "cwd": str(env.repo.path),
                    "transcript_path": str(env.tmp / "missing-parent.jsonl"),
                    "agent_transcript_path": str(child_transcript),
                }
                hook_run = subprocess.run(["sh", "-c", hook_cmd], input=json.dumps(stop_payload),
                                          cwd=native_where, capture_output=True, text=True)
                assert hook_run.returncode == 0, hook_run.stdout + hook_run.stderr
                env.commit(native_where, "native_plan.py", "ok = True\n",
                           "Native plan work\n\nProof list:\n- Done when: check: synthetic fixture")
                hb = host.forge("handback", native_fix, "--round", str(rnd),
                                "--subagent", "native-plan-agent", "--text", "Report: Done.")
                assert hb.returncode == 0, hb.stdout + hb.stderr
            finally:
                host.close()
        env.repo.write("forge.local.toml", "")
        env.reviews(CLEAN)
        closed = env.close(native_fix)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        native_body = _pr_body(env)
        native_section = _how_it_went(native_body)
        assert "Build tokens: input 300,000 (cached 100,000), output 50,000; on plan" in native_section
        assert not re.search(r"Cost: \$", native_section)
    finally:
        if prev_claude is not None:
            claude_bin.write_text(prev_claude, encoding="utf-8")
            claude_bin.chmod(0o755)
        elif claude_bin.exists():
            claude_bin.unlink()
