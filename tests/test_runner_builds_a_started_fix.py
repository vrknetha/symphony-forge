from __future__ import annotations

import json
import re

STORY = "FORGE-RUNNER-1"
# Done-when 2: a fix started with Forge is built, checked and merged by the background runner,
# its folder is removed (both for agent merges and human merges polled by the runner, while keeping
# folders with local changes), and a settings fix naming forge.toml lets its worker edit forge.toml.

import pytest

from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (  # noqa: F401
    _human_merge,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _wait_for,
    runner_cleanup,
)
from test_worker import calls


def _pr_path(land, branch: str):
    return land.repo.bin / ("pr-" + branch.replace("/", "-") + ".json")


def _without_how_it_went(body: str) -> str:
    return re.sub(r"## How it went\n.*?(?=\n(?:## |Proof list:|Functional check:|<!-- forge:end -->)|\Z)",
                  "", body, count=1, flags=re.S)


@pytest.mark.parametrize("case", [
    "agent_and_settings_fix",
    "human_merge_cleans_up_folder",
])
def test_2_runner_builds_a_started_fix(case, land, tmp_path, monkeypatch, request):
    if case == "human_merge_cleans_up_folder":
        request.getfixturevalue("fake_clock")
        _install_multi_gh(land, tmp_path)
        monkeypatch.setenv("FORGE_RUNNER_TICK", "30")
        monkeypatch.setenv("FORGE_NOW", "2026-12-06T10:00:00+00:00")
        monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

        # Clean human-merged fix: runner polls, detects merge, and doctor.tidy_finished removes folder.
        started = land.repo.forge("fix", "start", "Human fix", "--done", "Human fix merged", "--slug", "human-fix")
        assert started.returncode == 0, started.stderr
        _wait_for(lambda: "human-fix is ready; a human merges" in _runner_log(land), timeout=45.0)
        assert (tmp_path / "repo-fix-human-fix").exists()
        pr_path = _pr_path(land, "fix/human-fix")
        pr = json.loads(pr_path.read_text("utf-8"))
        before = pr["body"] + "\nOwner note outside How it went.\n"
        assert "Human touches: 0\n" in before
        pr["body"] = before
        pr_path.write_text(json.dumps(pr), "utf-8")
        merged_at = "2026-12-11T10:00:00Z"
        _human_merge(land, tmp_path, "fix/human-fix", merged_at=merged_at)
        _wait_for(lambda: not (tmp_path / "repo-fix-human-fix").exists() and _runner_exited(tmp_path), timeout=45.0)
        after = json.loads(pr_path.read_text("utf-8"))["body"]
        before_touches = int(re.search(r"(?m)^Human touches: (\d+)\n", before)[1])
        after_touches = int(re.search(r"(?m)^Human touches: (\d+)\n", after)[1])
        assert after_touches - before_touches == 1
        assert after.count("Human touches: 1\n") == 1
        assert re.search(r"(?m)^building:.*waiting for the owner: 5 days$", after)
        assert f"Merged: {merged_at}" in after
        record = json.loads(re.search(r"<!-- forge:time-record (\{.*?\}) -->", after, re.S)[1])
        assert record["ended_at"] == merged_at
        merge_waits = [event for event in record["events"]
                       if event.get("event") == "owner wait start" and event.get("reason") == "merge"]
        assert len(merge_waits) == 1
        assert not any(event.get("event") == "owner wait end" and event.get("wait_id") == merge_waits[0]["id"]
                       for event in record["events"])
        assert _without_how_it_went(after) == _without_how_it_went(before)

        # Dirty human-merged fix: doctor.tidy_finished saves local changes to recovery and removes the folder.
        started_dirty = land.repo.forge("fix", "start", "Dirty fix", "--done", "Dirty fix merged", "--slug", "dirty-fix")
        assert started_dirty.returncode == 0, started_dirty.stderr
        _wait_for(lambda: "dirty-fix is ready; a human merges" in _runner_log(land), timeout=45.0)
        (tmp_path / "repo-fix-dirty-fix" / "local-notes.txt").write_text("keep me\n", encoding="utf-8")
        _human_merge(land, tmp_path, "fix/dirty-fix")
        _wait_for(lambda: not (tmp_path / "repo-fix-dirty-fix").exists() and _runner_exited(tmp_path), timeout=45.0)
        copies = list((land.repo.path / ".git" / "forge" / "recovery" / "dirty-fix").glob("saved-*"))
        assert len(copies) == 1
        land.repo.git("fetch", "-q", str(copies[0] / "snapshot.bundle"), "refs/recovery/worktree")
        assert land.repo.git("show", "FETCH_HEAD:local-notes.txt") == "keep me"
        dirty_path = _pr_path(land, "fix/dirty-fix")
        dirty = json.loads(dirty_path.read_text("utf-8"))["body"]
        assert "Human touches: 1\n" in dirty
        # Keep the completed runner from restarting while forge next owns the retry cases.
        monkeypatch.setenv("FORGE_NO_RUNNER", "1")
        repeated = land.repo.forge("next")
        assert repeated.returncode == 0, repeated.stdout + repeated.stderr
        dirty_again = json.loads(dirty_path.read_text("utf-8"))["body"]
        assert dirty_again.count("Human touches: 1\n") == 1
        assert _without_how_it_went(dirty_again) == _without_how_it_went(dirty)

        # Missing pull request data keeps the worktree until forge next can fetch a complete row.
        missing = land.repo.forge("fix", "start", "Missing data fix", "--done", "Retry missing data",
                                  "--slug", "missing-data-fix")
        assert missing.returncode == 0, missing.stderr
        built = land.repo.forge("land", "missing-data-fix")
        assert built.returncode == 0, built.stdout + built.stderr
        missing_path = _pr_path(land, "fix/missing-data-fix")
        missing_before = json.loads(missing_path.read_text("utf-8"))["body"]
        _human_merge(land, tmp_path, "fix/missing-data-fix", missing_body=True)
        before_edits = len(land.gh_calls("pr", "edit"))
        skipped = land.repo.forge("next")
        assert skipped.returncode == 0, skipped.stdout + skipped.stderr
        assert (tmp_path / "repo-fix-missing-data-fix").exists()
        assert len(land.gh_calls("pr", "edit")) == before_edits
        assert json.loads(missing_path.read_text("utf-8"))["body"] is None
        missing_pr = json.loads(missing_path.read_text("utf-8"))
        missing_pr["body"] = missing_before
        missing_path.write_text(json.dumps(missing_pr), "utf-8")
        retried = land.repo.forge("next")
        assert retried.returncode == 0, retried.stdout + retried.stderr
        assert not (tmp_path / "repo-fix-missing-data-fix").exists()
        missing_after = json.loads(missing_path.read_text("utf-8"))["body"]
        assert "Human touches: 1\n" in missing_after

        # A failed publication also keeps the worktree for the next forge next retry.
        failed = land.repo.forge("fix", "start", "Failed update fix", "--done", "Retry failed update",
                                 "--slug", "failed-update-fix")
        assert failed.returncode == 0, failed.stderr
        built = land.repo.forge("land", "failed-update-fix")
        assert built.returncode == 0, built.stdout + built.stderr
        failed_path = _pr_path(land, "fix/failed-update-fix")
        failed_before = json.loads(failed_path.read_text("utf-8"))["body"]
        (land.repo.bin / "gh-fail-pr-edit-once").write_text("retry\n", encoding="utf-8")
        _human_merge(land, tmp_path, "fix/failed-update-fix")
        failed_first = land.repo.forge("next")
        assert failed_first.returncode == 0, failed_first.stdout + failed_first.stderr
        assert (tmp_path / "repo-fix-failed-update-fix").exists()
        assert json.loads(failed_path.read_text("utf-8"))["body"] == failed_before
        failed_retry = land.repo.forge("next")
        assert failed_retry.returncode == 0, failed_retry.stdout + failed_retry.stderr
        assert not (tmp_path / "repo-fix-failed-update-fix").exists()
        failed_after = json.loads(failed_path.read_text("utf-8"))["body"]
        assert "Human touches: 1\n" in failed_after
        return

    _install_multi_gh(land, tmp_path)
    _agent(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    report = "The fix adds a numbered file to record the completed work."
    monkeypatch.setenv("STUB_CLAUDE_RESULT", report)
    monkeypatch.delenv("FORGE_NO_RUNNER", raising=False)

    # 1. Ordinary fix: reaches merge with no other command, folder removed, brief forbids forge.toml.
    started = land.repo.forge("fix", "start", "Ordinary fix", "--done", "Work file added", "--slug", "ordinary-fix")
    assert started.returncode == 0, started.stderr
    _wait_for(lambda: (land.repo.bin / "merged-fix-ordinary-fix").exists() and _runner_exited(tmp_path))
    assert not (tmp_path / "repo-fix-ordinary-fix").exists()
    ordinary_body = json.loads(_pr_path(land, "fix/ordinary-fix").read_text("utf-8"))["body"]
    ordinary_changes = ordinary_body.split("## What changed\n\n", 1)[1].split("\n## Verification", 1)[0]
    assert report in ordinary_changes
    ordinary_calls = calls(land.repo.bin / "claude-sdk-calls.jsonl")
    assert ordinary_calls
    assert "Workers never edit `forge.toml`" in ordinary_calls[-1]["prompt"]

    # 2. Settings fix naming forge.toml: stub edits forge.toml, keeps the edit, merges with no chat,
    #    and its brief lacks "Workers never edit `forge.toml`".
    module = land.repo.bin / "claude_agent_sdk" / "__init__.py"
    edit_toml = (
        '        p = Path("forge.toml")\n'
        '        p.write_text(p.read_text("utf-8") + "cold_read_rounds = 1\\n", encoding="utf-8")\n'
    )
    module.write_text(
        module.read_text("utf-8").replace('        Path(f"work-{done + 1}.txt").write_text("worked\\n", encoding="utf-8")\n', edit_toml),
        "utf-8",
    )
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "Updated the welcome text in greeting.py.")
    started_cfg = land.repo.forge(
        "fix", "start", "Update cold read rounds",
        "--done", "cold_read_rounds is set to 1 in forge.toml",
        "--slug", "settings-fix",
    )
    assert started_cfg.returncode == 0, started_cfg.stderr
    _wait_for(lambda: (land.repo.bin / "merged-fix-settings-fix").exists() and _runner_exited(tmp_path))
    assert not (tmp_path / "repo-fix-settings-fix").exists()
    settings_body = json.loads(_pr_path(land, "fix/settings-fix").read_text("utf-8"))["body"]
    lead = settings_body.split("## Verification", 1)[0]
    assert "forge.toml" in lead and "greeting.py" not in lead
    settings_calls = calls(land.repo.bin / "claude-sdk-calls.jsonl")
    assert "Workers never edit `forge.toml`" not in settings_calls[-1]["prompt"]
    land.repo.git("fetch", "-q", "origin", "main")
    assert "cold_read_rounds = 1" in land.repo.git("show", "origin/main:forge.toml")
