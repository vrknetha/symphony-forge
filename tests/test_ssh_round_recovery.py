"""Recover an interrupted SSH build through work and land.

Closest: test_1_build_tests_logs_and_commits_follow_the_selected_tool covers
normal completion. Losing the completion reply can skip the pending check,
merge the default branch too early, overwrite an ignored file, or spend the
fix's repair round again. Exercise all three commands with real Git and lose
the reply at the SSH boundary.
"""
import json
from pathlib import Path

import pytest

from test_codex_worker import _sent
from test_ssh_build_round import _receipts, _stub, _task, pytestmark

STORY = "REMOTE-2"


@pytest.mark.parametrize("resume", ["work", "land"])
def test_3_disconnected_work_returns_before_a_retry_even_with_ssh_off(
        repo, gh, monkeypatch, sdk_data, resume):
    host, clone, task, local_log = _task(repo, monkeypatch, sdk_data, codex_fast="off",
                                         test_place="ci" if resume == "work" else "local")
    repo.git("config", "user.name", "Laptop Owner")
    host.git("-C", str(clone), "config", "user.name", "Guest Runner")
    item = "BOARD/PAGE"
    if resume == "land":
        item = "return-work"
        task = repo.path.parent / f"{repo.path.name}-fix-{item}"
        branch = f"fix/{item}"
        repo.git("worktree", "add", "-qb", branch, str(task), "main")
        state = f".factory/fixes/{item}.json"
        (task / state).parent.mkdir(parents=True, exist_ok=True)
        (task / state).write_text(json.dumps({
            "kind": "fix", "branch": branch, "why": "Recover a build", "done_when": "Keep the remote proof",
            "status": "fixing", "tests": "The proof is missing", "land": {"rounds": 1},
        }), encoding="utf-8")
        repo.git("add", state, cwd=task)
        repo.git("commit", "-qm", "Record the failed check", cwd=task)
        gh.respond("pr", "list", stdout="[]")

    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.setenv("STUB_CODEX_TEST_COMMAND", "forge test")
    monkeypatch.setenv("STUB_CODEX_COMMIT", "1")
    host.disconnect_round()
    lost = repo.forge("work", item)
    assert lost.returncode == 1 and "lost contact with the build on devbox" in lost.stderr
    remote, = (clone.parent / "runs").glob("*/worktree")
    returned = host.git("-C", str(remote), "rev-parse", "HEAD")
    before = repo.git("rev-parse", "HEAD", cwd=task)
    assert before != returned and not (task / "remote-proof.json").exists()
    if resume == "work":
        turn = _sent(host.home / ".local/bin/codex-app-server.jsonl", "turn/start")[0]
        assert f"forge test --round {before}" in turn["input"][0]["text"]
    if resume == "land":
        assert json.loads((task / state).read_text("utf-8"))["status"] == "fixing"

    config = repo.path / "forge.toml"
    config.write_text(config.read_text("utf-8").replace('boxes = "ssh"', 'boxes = "off"'), encoding="utf-8")
    repo.git("commit", "-qam", "Turn off SSH builds and advance the default branch")
    repo.git("push", "-q", "origin", "main")
    default = repo.git("rev-parse", "HEAD")
    for command in ("close", "merge"):
        blocked = repo.forge(command, item)
        assert blocked.returncode == 1 and "still needs to be checked" in blocked.stderr
        assert f"forge work {item}" in blocked.stderr

    # A mismatched returned commit must not import unrelated receipts.
    if resume == "work":
        result_file = remote.parent / "result.json"
        saved_result = result_file.read_text(encoding="utf-8")
        stale = json.loads(saved_result)
        stale["head"] = "0" * 40
        stale["usage"] = [{
            "attempt_id": "stale-build",
            "activity": "build",
            "item": item,
            "uncached_input_tokens": 999,
        }]
        result_file.write_text(json.dumps(stale), encoding="utf-8")
        mismatched = repo.forge("work", item)
        assert mismatched.returncode == 1 and "returned an unexpected commit" in mismatched.stderr
        assert _receipts(repo.path, item)[0] == []
        result_file.write_text(saved_result, encoding="utf-8")

    # A failed fast-forward must leave the host commit and the local file available.
    proof = task / "remote-proof.json"
    if resume == "work":
        exclude = Path(repo.git("rev-parse", "--path-format=absolute", "--git-path", "info/exclude", cwd=task))
        with exclude.open("a", encoding="utf-8") as out:
            out.write("\n/remote-proof.json\n")
    proof.write_text("local work\n", encoding="utf-8")
    blocked = repo.forge("work", item)
    assert blocked.returncode == 1 and f"could not update {task} safely" in blocked.stderr
    assert proof.read_text("utf-8") == "local work\n"
    assert repo.git("rev-parse", "HEAD", cwd=task) == before
    proof.unlink()
    first_receipts, first_totals = _receipts(repo.path, item)
    assert first_receipts and all(r["activity"] == "build" and r["starter"] == "Laptop Owner" for r in first_receipts)
    first_ids = {r["attempt_id"] for r in first_receipts}

    monkeypatch.delenv("STUB_CODEX_TEST_COMMAND")
    monkeypatch.delenv("STUB_CODEX_COMMIT")
    done = repo.forge(resume, item)
    if resume == "land":
        assert f"Closing {item}." in done.stdout, done.stdout + done.stderr
        assert not any(call.get("forge_worker") == "1" for call in _stub(local_log)), done.stdout
        assert json.loads((task / state).read_text("utf-8"))["land"]["rounds"] == 1
    else:
        assert done.returncode == 0, done.stdout + done.stderr
    merges = repo.git("log", "--first-parent", "--merges", "--format=%P", cwd=task)
    assert f"{returned} {default}" in merges.splitlines()
    assert Path(json.loads(proof.read_text("utf-8"))["cwd"]) == remote
    after_receipts, after_totals = _receipts(repo.path, item)
    if resume == "land":
        build_receipts = [r for r in after_receipts if r["activity"] == "build"]
        assert {r["attempt_id"] for r in build_receipts} == first_ids
        assert build_receipts == first_receipts
        assert all(r["activity"] == "review" for r in after_receipts if r["attempt_id"] not in first_ids)
    else:
        assert first_ids <= {r["attempt_id"] for r in after_receipts}
        recovered_by_id = {r["attempt_id"]: r for r in after_receipts if r["attempt_id"] in first_ids}
        assert recovered_by_id == {r["attempt_id"]: r for r in first_receipts}

    if resume == "work":
        retried = repo.forge("work", item)
        assert retried.returncode == 0, retried.stdout + retried.stderr
    assert repo.git("log", "--format=%H", "--", proof.name, cwd=task) == returned
