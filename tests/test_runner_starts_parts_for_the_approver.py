"""An unrelated land run must leave the approver's waiting parts alone."""
STORY = "when-a-teammate-lands-unrelated-work-the"

import json

import pytest

from test_close import env  # noqa: F401
from test_land import _agent, land  # noqa: F401
from test_runner_moves_approved_work_to_merge import (
    TWO_PART_PLAN,
    _approve,
    _install_multi_gh,
    _runner_exited,
    _runner_log,
    _setup_two_part_story,
    _wait_for,
    runner_cleanup,  # noqa: F401
)


@pytest.mark.platform
@pytest.mark.parametrize("legacy_approval", [False, True], ids=["new-approval", "old-approval"])
def test_1_only_the_approvers_runner_starts_an_unassigned_waiting_part(
        land, tmp_path, monkeypatch, claude_payload, legacy_approval):
    repo = land.repo
    _install_multi_gh(land, tmp_path)
    _agent(land)
    monkeypatch.setenv("FORGE_RUNNER_TICK", "0.05")
    monkeypatch.setenv("FORGE_RUNNER_PASS", "0.5")
    folder = _setup_two_part_story(land)
    if not legacy_approval:
        land.gh.respond("api", "user", stdout="alice\n")
    _approve(land, folder, TWO_PART_PLAN, claude_payload, monkeypatch)
    overlap_plan = (
        TWO_PART_PLAN
        .replace("# Two-part story", "# Overlapping story")
        .replace("| ONE | First part | First change | 1 | `one.txt` | none | | no | |",
                 "| THREE | Overlapping part | Touches one.txt | 1 | `one.txt` | none | | no | carol |")
        .replace("| TWO | Second part | Second change | 2 | `two.txt` | none | ONE | no | |\n", "")
    )
    overlap_folder = _setup_two_part_story(land, key="SHOP-2", plan=overlap_plan)
    _approve(land, overlap_folder, overlap_plan, claude_payload, monkeypatch)

    land.gh.respond("api", "user", stdout="bob\n")
    if legacy_approval:
        monkeypatch.setenv("GIT_AUTHOR_EMAIL", "bob@example.com")
    started = repo.forge("task", "start", "SHOP-1/ONE")
    assert started.returncode == 0, started.stdout + started.stderr
    fix = repo.forge("fix", "start", "Unrelated work", "--done", "The fix lands", "--slug", "unrelated-work")
    assert fix.returncode == 0, fix.stdout + fix.stderr
    land.commit(tmp_path / "repo-fix-unrelated-work", "unrelated.md", "Unrelated work\n",
                "Add a note\n\nProof list:\n- Done when: check: read the note")

    monkeypatch.delenv("FORGE_NO_RUNNER")
    landed = repo.forge("land", "unrelated-work")
    assert landed.returncode == 0, landed.stdout + landed.stderr
    assert (repo.bin / "merged-fix-unrelated-work").exists(), landed.stdout + landed.stderr

    def log():
        return _runner_log(land)

    _wait_for(lambda: (repo.bin / "merged-task-SHOP-1-ONE").exists(), timeout=90, detail=log)
    _wait_for(lambda: "Started SHOP-1/TWO" in log() or _runner_exited(tmp_path), timeout=45, detail=log)
    tag = "refs/tags/forge-start/task/SHOP-1-TWO"
    assert not repo.git("ls-remote", "origin", tag), log()
    # Without any `forge next` call, the runner's automatic scan still recorded SHOP-2/THREE's scope wait on SHOP-1/ONE.
    events_path = repo.path / ".git" / "forge" / "events.jsonl"
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    waits = [e for e in events if e.get("item") == "SHOP-2/THREE" and e.get("dependency") == "SHOP-1/ONE"]
    assert any(e.get("event") == "dependency wait start" for e in waits), waits
    assert any(e.get("event") == "dependency wait end" for e in waits), waits

    monkeypatch.setenv("FORGE_NO_RUNNER", "1")
    # Under the same non-approver identity, manual advice stays distinct from automatic start permission.
    advice = repo.forge("next")
    assert advice.returncode == 0, advice.stdout + advice.stderr
    assert "Next: forge task start SHOP-1/TWO" in advice.stdout, advice.stdout
    assert "Runner's next action: start SHOP-1/TWO" not in advice.stdout, advice.stdout
    queued = repo.forge("next", "--queue")
    assert queued.returncode == 0, queued.stdout + queued.stderr
    assert "[SHOP-1/TWO] · Waiting · Automatic start cannot verify the approver." in queued.stdout, queued.stdout
    if legacy_approval:
        monkeypatch.delenv("GIT_AUTHOR_EMAIL")
        land.gh.respond("api", "user", stdout="alice\n")
    else:
        assigned = repo.forge("assign", "SHOP-1/TWO", "bob")
        assert assigned.returncode == 0, assigned.stdout + assigned.stderr
    monkeypatch.delenv("FORGE_NO_RUNNER")
    assert repo.forge("lanes").returncode == 0
    _wait_for(lambda: (repo.bin / "merged-task-SHOP-1-TWO").exists() and _runner_exited(tmp_path),
              timeout=90, detail=log)
    assert repo.git("ls-remote", "origin", tag), log()
