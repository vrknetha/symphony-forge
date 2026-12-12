"""Published history survives another checkout without its original local diagnostics.

Audit: existing history proofs retain the original logs. This uses real closes,
a remote clone and a real squash; only GitHub and the reviewer are external fakes.
"""
import json
import re
from datetime import datetime, timezone

import pytest

from test_close import CLEAN, body, env, finding, report  # noqa: F401
from test_close_keeps_reviews_for_unchanged_branch_diffs import client
from test_last_task_records_story_outcome import github_merge
from test_recorded_wait_and_resume_times import start_tracked_fix
from test_story import hook
from test_worker import install_claude

STORY = "FIX-WHERE-TIME-WENT"


@pytest.mark.parametrize("previous", [False], ids=["new-client"])
@pytest.mark.parametrize("checkpoint", [True, False], ids=["recorded-checkpoint", "older-record-without-marker"])
def test_28_fresh_clone_preserves_published_rounds_findings_and_durations(
        env, previous, checkpoint, claude_payload):
    client(env, previous)
    version = env.repo.forge("--version").stdout.split()[-1]
    env.commit(env.repo.path, "forge.toml", f'version = "{version}"\nstage = "live"\n'
               'workers = "claude"\nmerge = "agent"\ntest = "echo passed"\n'
               'checks = ["tests", "forge-pr-check"]\n'
               'models.build = { model = "opus", effort = "high" }\n')
    env.repo.git("push", "-q", "origin", "main")
    item, where = start_tracked_fix(env)
    question = {"questions": [{"question": "Which label?", "options": [{"label": "Basket"}]}]}
    answer = claude_payload("PostToolUse", "AskUserQuestion", question,
                            {"answers": {"Which label?": "Basket"}}, cwd=where)
    for _ in range(2):
        assert hook(env.repo, answer).returncode == 0
    install_claude(env.repo)
    worked = env.repo.forge("work", item)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    env.reviews({"exit": 0, "report": report(finding("P2", "Keep the basket label clear"))})
    first = env.close(item)
    assert first.returncode == 0, first.stdout + first.stderr
    first_body = body(env.gh_calls("pr", "edit")[-1])
    env.open_pr(first_body)
    env.commit(where, "app.py", "print('clear basket label')\n")
    worked = env.repo.forge("work", item)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    env.reviews(CLEAN)
    second = env.close(item)
    assert second.returncode == 0, second.stdout + second.stderr
    published = body(env.gh_calls("pr", "edit")[-1])
    [earlier_round] = re.findall(r"^Round 1:.*$", published, re.M)
    [earlier_times] = re.findall(r"^building:.*$", published, re.M)
    assert "Keep the basket label clear" in earlier_round
    assert "review" in earlier_round.lower()
    assert "Round 2:" in published
    record_block = re.search(r"<!-- forge:time-record (\{.*?\}) -->", published, re.S)
    assert record_block
    time_record = json.loads(record_block[1])
    if checkpoint:
        assert time_record["state"].get("accounting_since")
    else:
        # Older published records can carry history without the optional start marker.
        time_record["state"].pop("accounting_since", None)
    # A recorded default-branch hold can be present both in git and in the pull request.
    hold = {"step": "default branch hold", "repair": "fix-red-main",
            "at": time_record["state"]["steps"][0]["at"]}
    time_record["state"]["steps"].append(hold)
    replacement = "<!-- forge:time-record " + json.dumps(time_record, separators=(",", ":")) + " -->"
    published = published[:record_block.start()] + replacement + published[record_block.end():]
    before = "## How it went\n\nThe owner checked the basket with Ana.\n\n"
    after = "\n\n## Owner notes\n\nCheck again next Tuesday.\n"
    published = before + published + after

    remote = env.repo.git("remote", "get-url", "origin")
    clone = env.tmp / "resumed-clone"
    env.repo.git("clone", "-q", remote, str(clone))
    env.repo.path = clone
    resumed = env.tmp / "resumed-fix"
    env.repo.git("worktree", "add", "-q", "-b", f"fix/{item}", str(resumed),
                 f"origin/fix/{item}")
    assert not (clone / ".git/forge/events.jsonl").exists()
    assert not (clone / ".git/forge/timings.jsonl").exists()
    state_path = resumed / ".factory" / "fixes" / f"{item}.json"
    state = json.loads(state_path.read_text("utf-8"))
    state["steps"].append(hold)
    if not checkpoint:
        state.pop("accounting_since", None)
    state_path.write_text(json.dumps(state), "utf-8")
    env.open_pr(published)
    board = env.repo.forge("board", "--json")
    assert board.returncode == 0, board.stderr
    items = json.loads(board.stdout)["items"]
    row = next(current for current in items if current["id"] == item)
    accounting = row["item_time"]
    assert accounting["total_seconds"] is not None and accounting["seconds"] is not None
    assert accounting["total_seconds"] == sum(accounting["seconds"].values())
    reviewed = len(env.review_calls())
    continued = env.close(item)
    assert continued.returncode == 0, continued.stdout + continued.stderr
    assert len(env.review_calls()) == reviewed, "A resumed close must reuse the saved clean review"
    refreshed = body(env.gh_calls("pr", "edit")[-1])
    env.open_pr(refreshed)
    again = env.close(item)
    assert again.returncode == 0, again.stdout + again.stderr
    assert len(env.review_calls()) == reviewed
    refreshed = body(env.gh_calls("pr", "edit")[-1])
    # Check both publication boundaries in one lifecycle; merge must not hide a
    # history loss in the resumed close by restoring the fetched published body.
    for command in ("close", "merge"):
        if command == "merge":
            # Supply the fetched body independently to guard merge's own refresh path.
            # The resumed close above produced the real ready receipt in the fresh clone.
            github_merge(env, f"fix/{item}", body=published,
                         merged_at=datetime.now(timezone.utc).isoformat())
            merged = env.repo.forge("merge", item)
            assert merged.returncode == 0, merged.stdout + merged.stderr
            refreshed = body(env.gh_calls("pr", "edit")[-1])
            committed = env.repo.git("log", "-1", "--format=%B", "origin/main")
            assert earlier_round in committed
            assert before in committed and after.strip() in committed
        assert refreshed.startswith(before) and refreshed.endswith(after)
        saved = re.search(r"<!-- forge:time-record (\{.*?\}) -->", refreshed, re.S)
        steps = json.loads(saved[1])["state"]["steps"]
        assert [s for s in steps if s["step"] == "default branch hold"] == [hold]
        managed = refreshed.split("<!-- forge:begin -->", 1)[1].split("<!-- forge:end -->", 1)[0]
        # Count the rendered history, excluding the shared machine record carried beside it.
        managed = re.sub(r"<!--.*?-->", "", managed, flags=re.S)
        assert earlier_round in managed
        assert managed.count("Round 1:") == managed.count("Round 2:") == 1
        assert managed.count("## How it went") == 1
        assert managed.count("Human touches: 1\n") == 1
        assert "Keep the basket label clear" in managed
        # Both structured records retain earlier work. Closing again can update CI time.
        for category in ("building", "own tests", "reviewing", "fixing findings"):
            fragment = re.search(rf"(?:^|; )({category}: [^;]+)", earlier_times)[1]
            assert fragment in managed
