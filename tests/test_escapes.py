"""Confirmed regression attribution on `forge fix start` and `forge fix amend`."""
from __future__ import annotations

import json
from pathlib import Path

from test_setup import _fresh_client
from test_worker import install_claude

STORY = "FORGE-ESCAPES-1"


def _init_repo(repo, branch: str = "main") -> None:
    if branch != "main":
        repo.git("branch", "-m", "main", branch)
        repo.git("push", "-q", "-u", "origin", branch)
        remote = repo.git("remote", "get-url", "origin").strip()
        repo.git("symbolic-ref", "HEAD", f"refs/heads/{branch}", cwd=Path(remote))
        repo.git("remote", "set-head", "origin", branch)
        repo.git("push", "-q", "origin", "--delete", "main")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\ntools = "both"\ntest = "true"\nmerge = "human"\n')
    repo.git("add", "forge.toml")
    repo.git("commit", "-q", "-m", "Add forge.toml")
    repo.git("push", "-q", "origin", branch)


def _commit_on_default(repo, branch: str, files: dict[str, str], message: str) -> str:
    for rel, content in files.items():
        repo.write(rel, content)
    repo.git("add", *files.keys())
    repo.git("commit", "-q", "-m", message)
    repo.git("push", "-q", "origin", branch)
    return repo.git("rev-parse", "HEAD").strip()


def _fix_state(repo, slug: str) -> dict:
    checkout = repo.path.with_name(f"{repo.path.name}-fix-{slug}")
    return json.loads((checkout / f".factory/fixes/{slug}.json").read_text("utf-8"))


def _push_from_clone(repo, tmp_path: Path, name: str, rel: str, content: str, message: str) -> str:
    """Push a commit directly to origin/main from another clone so local main and origin/main are stale."""
    remote = repo.git("remote", "get-url", "origin").strip()
    clone = tmp_path / name
    repo.git("clone", "-q", remote, str(clone), cwd=tmp_path)
    (clone / rel).write_text(content, encoding="utf-8")
    repo.git("add", rel, cwd=clone)
    repo.git("commit", "-q", "-m", message, cwd=clone)
    repo.git("push", "-q", "origin", "main", cwd=clone)
    return repo.git("rev-parse", "HEAD", cwd=clone).strip()


def _fix_snapshot(repo, slug: str) -> tuple[str, str]:
    checkout = repo.path.with_name(f"{repo.path.name}-fix-{slug}")
    state_text = (checkout / f".factory/fixes/{slug}.json").read_text("utf-8")
    head = repo.git("rev-parse", "HEAD", cwd=checkout).strip()
    return state_text, head


def test_1_link_confirmed_regressions_on_fixes(repo, gh, tmp_path, monkeypatch):
    _init_repo(repo, "main")

    # Seed merged changes on origin/main: a story part, a fix, a numberless squash PR, and a plain commit.
    task_commit = _commit_on_default(
        repo, "main",
        {".factory/stories/PAY-1/tasks/BILL.json": json.dumps({"kind": "task", "status": "merged", "pr": 41}) + "\n",
         "billing.py": "v = 1\n"},
        "Land PAY-1/BILL",
    )
    fix_commit = _commit_on_default(
        repo, "main",
        {".factory/fixes/old-bug.json": json.dumps({"kind": "fix", "status": "merged"}) + "\n",
         "old_bug.py": "fixed = True\n"},
        "Fix old bug (#42)",
    )
    squash_commit = _commit_on_default(
        repo, "main",
        {"checkout.py": "total = 10\n"},
        "Add checkout rounding",
    )
    plain_commit = _commit_on_default(
        repo, "main",
        {"shipping.py": "rate = 5\n"},
        "Adjust shipping rate",
    )

    # Create a side-branch commit that is NOT on origin/main.
    repo.git("checkout", "-q", "-b", "side-experiment")
    repo.write("side.py", "x = 1\n")
    repo.git("add", "side.py")
    repo.git("commit", "-q", "-m", "Side commit not on main")
    side_commit = repo.git("rev-parse", "HEAD").strip()
    repo.git("checkout", "-q", "main")

    # 1. Story part origin with default escape kind (fix-forward).
    res = repo.forge("fix", "start", "Repair billing regression", "--slug", "reg-item",
                     "--done", "Billing totals match", "--regression-of", "PAY-1/BILL")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _fix_state(repo, "reg-item")["regression"] == {
        "origin": "PAY-1/BILL", "kind": "fix-forward", "commit": task_commit,
        "item": "PAY-1/BILL", "pr": 41,
    }

    # 2. Merged fix slug origin with explicit revert kind.
    res = repo.forge("fix", "start", "Revert old bug change", "--slug", "reg-revert",
                     "--done", "Revert old bug cleanly",
                     "--regression-of", "old-bug", "--escape-kind", "revert")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _fix_state(repo, "reg-revert")["regression"] == {
        "origin": "old-bug", "kind": "revert", "commit": fix_commit,
        "item": "old-bug", "pr": 42,
    }

    # 3. Numberless Forge squash-merged PR resolved via GitHub mergeCommit.oid with release-failure kind.
    gh.respond("pr", "view", "99", stdout=json.dumps({
        "number": 99, "state": "MERGED",
        "mergeCommit": {"oid": squash_commit}, "baseRefName": "main",
    }))
    res = repo.forge("fix", "start", "Fix failed release from PR 99", "--slug", "reg-pr",
                     "--done", "Release promotion succeeds",
                     "--regression-of", "#99", "--escape-kind", "release-failure")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _fix_state(repo, "reg-pr")["regression"] == {
        "origin": "#99", "kind": "release-failure", "commit": squash_commit,
        "item": None, "pr": 99,
    }

    # 4. Commit SHA origin (short hex) on origin/main.
    res = repo.forge("fix", "start", "Fix shipping rate commit", "--slug", "reg-sha",
                     "--done", "Shipping rate is exact", "--regression-of", plain_commit[:10])
    assert res.returncode == 0, res.stdout + res.stderr
    assert _fix_state(repo, "reg-sha")["regression"] == {
        "origin": plain_commit[:10].lower(), "kind": "fix-forward", "commit": plain_commit,
        "item": None, "pr": None,
    }

    # 5. Metadata-only fix amend preserves a pending size-limit stop and keeps the fix blocked.
    res = repo.forge("fix", "start", "Wide repair waiting on owner", "--slug", "waiting-fix",
                     "--done", "Original done-when stays intact")
    assert res.returncode == 0, res.stdout + res.stderr
    checkout = repo.path.with_name(f"{repo.path.name}-fix-waiting-fix")
    state_file = checkout / ".factory/fixes/waiting-fix.json"
    state = json.loads(state_file.read_text("utf-8"))
    size_question = "Allow this fix to change 6 code files: a.py, b.py, c.py, d.py, e.py, f.py?"
    size_stop = {"predicted_files": ["a.py", "b.py", "c.py", "d.py", "e.py", "f.py"],
                 "question": size_question, "wait_id": "wait-size-1"}
    state["stop"] = size_stop
    state_file.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    repo.git("add", ".factory/fixes/waiting-fix.json", cwd=checkout)
    repo.git("commit", "-q", "-m", "Record pending size stop", cwd=checkout)

    amended = repo.forge("fix", "amend", "waiting-fix",
                         "--regression-of", "PAY-1/BILL", "--escape-kind", "revert",
                         "--because", "Confirmed regression from billing task", cwd=checkout)
    assert amended.returncode == 0, amended.stdout + amended.stderr
    assert size_question in amended.stdout
    assert 'forge fix allow-large "<reason>"' in amended.stdout
    assert "Next: forge work waiting-fix" not in amended.stdout
    assert "Next: forge close waiting-fix" not in amended.stdout
    after = json.loads(state_file.read_text("utf-8"))
    assert after["done_when"] == "Original done-when stays intact"
    assert after["stop"] == size_stop
    assert after["regression"] == {
        "origin": "PAY-1/BILL", "kind": "revert", "commit": task_commit,
        "item": "PAY-1/BILL", "pr": 41,
    }
    # Forge commands still block work and present the pending size decision.
    blocked_work = repo.forge("work", "waiting-fix", cwd=checkout)
    assert blocked_work.returncode != 0
    assert size_question in blocked_work.stderr
    assert 'forge fix allow-large "<reason>"' in blocked_work.stderr
    gh.respond("pr", "list", stdout="[]")
    shown_wait = repo.forge("next", cwd=checkout)
    assert shown_wait.returncode == 0, shown_wait.stderr
    assert size_question in shown_wait.stdout
    assert 'forge fix allow-large "<reason>"' in shown_wait.stdout

    # 5b. Real worker question recorded via `forge work` stays open and blocking across metadata-only amend.
    install_claude(repo)
    q_start = repo.forge("fix", "start", "Questioned regression fix", "--slug", "question-fix",
                         "--done", "Questioned done-when stays intact", "--tool", "claude")
    assert q_start.returncode == 0, q_start.stdout + q_start.stderr
    q_checkout = repo.path.with_name(f"{repo.path.name}-fix-question-fix")
    q_text = "Question: Should this fix narrow its scope with forge fix amend?"
    monkeypatch.setenv("STUB_CLAUDE_RESULT", "\n\n" + q_text)
    asked = repo.forge("work", "question-fix", "--tool", "claude", cwd=q_checkout)
    assert asked.returncode == 0, asked.stdout + asked.stderr
    monkeypatch.delenv("STUB_CLAUDE_RESULT", raising=False)

    q_amended = repo.forge("fix", "amend", "question-fix",
                           "--regression-of", "PAY-1/BILL",
                           "--because", "Confirmed billing regression", cwd=q_checkout)
    assert q_amended.returncode == 0, q_amended.stdout + q_amended.stderr
    assert q_text in q_amended.stdout
    assert 'Next: forge work question-fix --note "<answer>"' in q_amended.stdout
    assert "Next: forge work question-fix\n" not in q_amended.stdout
    q_state = _fix_state(repo, "question-fix")
    assert q_state["done_when"] == "Questioned done-when stays intact"
    assert q_state["regression"]["origin"] == "PAY-1/BILL"
    q_blocked = repo.forge("work", "question-fix", "--tool", "claude", cwd=q_checkout)
    assert q_blocked.returncode != 0
    assert "The worker is waiting for an answer:" in q_blocked.stderr and q_text in q_blocked.stderr
    q_next = repo.forge("next", cwd=q_checkout)
    assert q_next.returncode == 0, q_next.stderr
    assert q_text in q_next.stdout
    assert 'Next: forge work question-fix --note "<answer>"' in q_next.stdout

    # 6. Second fix amend updates origin while preserving previous regression in amendments and keeping kind.
    amended2 = repo.forge("fix", "amend", "waiting-fix",
                          "--regression-of", plain_commit,
                          "--because", "Root cause was actually shipping commit", cwd=checkout)
    assert amended2.returncode == 0, amended2.stdout + amended2.stderr
    assert 'forge fix allow-large "<reason>"' in amended2.stdout
    after2 = json.loads(state_file.read_text("utf-8"))
    assert after2["regression"] == {
        "origin": plain_commit, "kind": "revert", "commit": plain_commit,
        "item": None, "pr": None,
    }
    assert after2["amendments"][-1]["because"] == "Root cause was actually shipping commit"
    assert after2["amendments"][-1]["regression"]["origin"] == "PAY-1/BILL"

    # 7. Refusal messages: missing origin, non-default-branch commit, --escape-kind without --regression-of, self-reference.
    missing = repo.forge("fix", "start", "Bad origin", "--slug", "bad-origin",
                         "--done", "Should refuse", "--regression-of", "nonexistent-fix")
    assert missing.returncode != 0
    assert "nonexistent-fix" in missing.stderr and "origin/main" in missing.stderr

    off_default = repo.forge("fix", "start", "Side commit", "--slug", "bad-side",
                             "--done", "Should refuse", "--regression-of", side_commit)
    assert off_default.returncode != 0
    assert "not in the merged history of origin/main" in off_default.stderr

    kind_only_start = repo.forge("fix", "start", "Kind without origin", "--slug", "bad-kind",
                                 "--done", "Should refuse", "--escape-kind", "revert")
    assert kind_only_start.returncode != 0
    assert "--escape-kind requires --regression-of" in kind_only_start.stderr

    # On a fix with no saved regression yet, --escape-kind alone on fix amend must refuse and leave it unchanged.
    no_reg = repo.forge("fix", "start", "Plain fix", "--slug", "plain-fix", "--done", "Plain done")
    assert no_reg.returncode == 0, no_reg.stdout + no_reg.stderr
    plain_before = _fix_snapshot(repo, "plain-fix")
    kind_only_amend = repo.forge("fix", "amend", "plain-fix", "--escape-kind", "revert",
                                 "--because", "Missing origin")
    assert kind_only_amend.returncode != 0
    assert "--escape-kind requires --regression-of" in kind_only_amend.stderr
    assert _fix_snapshot(repo, "plain-fix") == plain_before

    self_start = repo.forge("fix", "start", "Self ref", "--slug", "self-fix",
                            "--done", "Should refuse", "--regression-of", "self-fix")
    assert self_start.returncode != 0
    assert "cannot be a regression of itself" in self_start.stderr

    self_amend = repo.forge("fix", "amend", "plain-fix", "--regression-of", "plain-fix",
                            "--because", "Accidental self link")
    assert self_amend.returncode != 0
    assert "cannot be a regression of itself" in self_amend.stderr
    assert _fix_snapshot(repo, "plain-fix") == plain_before

    # 8. GitHub PR checks: unmerged PR and merged PR whose mergeCommit is NOT on origin/main are refused.
    gh.respond("pr", "view", "105", stdout=json.dumps({
        "number": 105, "state": "OPEN", "mergeCommit": None, "baseRefName": "main",
    }))
    unmerged_pr = repo.forge("fix", "start", "Open PR", "--slug", "bad-pr",
                             "--done", "Should refuse", "--regression-of", "105")
    assert unmerged_pr.returncode != 0
    assert "Pull request #105 is not merged on origin/main" in unmerged_pr.stderr

    gh.respond("pr", "view", "106", stdout=json.dumps({
        "number": 106, "state": "MERGED",
        "mergeCommit": {"oid": side_commit}, "baseRefName": "release",
    }))
    off_branch_pr = repo.forge("fix", "start", "Merged off-default PR", "--slug", "bad-pr-branch",
                               "--done", "Should refuse", "--regression-of", "106")
    assert off_branch_pr.returncode != 0
    assert "Pull request #106 is not in the merged history of origin/main" in off_branch_pr.stderr
    off_branch_amend = repo.forge("fix", "amend", "plain-fix", "--regression-of", "106",
                                  "--because", "Wrong branch PR")
    assert off_branch_amend.returncode != 0
    assert "Pull request #106 is not in the merged history of origin/main" in off_branch_amend.stderr
    assert _fix_snapshot(repo, "plain-fix") == plain_before

    # 9. Already-merged fix whose local checkout survives cannot be amended; its checkout stays unchanged.
    survived = repo.forge("fix", "start", "Fix that later merges", "--slug", "survived-fix",
                          "--done", "Merged elsewhere")
    assert survived.returncode == 0, survived.stdout + survived.stderr
    _commit_on_default(
        repo, "main",
        {".factory/fixes/survived-fix.json": json.dumps({"kind": "fix", "status": "merged"}) + "\n"},
        "Merge survived-fix",
    )
    survived_before = _fix_snapshot(repo, "survived-fix")
    merged_amend = repo.forge("fix", "amend", "survived-fix", "--regression-of", "PAY-1/BILL",
                              "--because", "Post-merge backfill attempt")
    assert merged_amend.returncode != 0
    assert "Fix survived-fix is already merged. Start a new fix instead." in merged_amend.stderr
    assert _fix_snapshot(repo, "survived-fix") == survived_before

    # 10. Divergent local main vs fetched origin/main: unpushed local main is refused; unfetched remote main succeeds.
    repo.write("local_only.py", "local = True\n")
    repo.git("add", "local_only.py")
    repo.git("commit", "-q", "-m", "Unpushed local main commit")
    local_only_commit = repo.git("rev-parse", "HEAD").strip()

    local_start = repo.forge("fix", "start", "Local-only origin", "--slug", "bad-local-main",
                             "--done", "Should refuse", "--regression-of", local_only_commit)
    assert local_start.returncode != 0
    assert "not in the merged history of origin/main" in local_start.stderr
    local_amend = repo.forge("fix", "amend", "plain-fix", "--regression-of", local_only_commit,
                             "--because", "Unpushed local main commit")
    assert local_amend.returncode != 0
    assert "not in the merged history of origin/main" in local_amend.stderr
    assert _fix_snapshot(repo, "plain-fix") == plain_before

    remote_for_start = _push_from_clone(
        repo, tmp_path, "teammate-start", "remote_start.py", "remote = 1\n", "Land remote start commit")
    fetched_start = repo.forge("fix", "start", "Fresh remote origin", "--slug", "reg-remote-start",
                               "--done", "Resolves freshly fetched remote commit",
                               "--regression-of", remote_for_start)
    assert fetched_start.returncode == 0, fetched_start.stdout + fetched_start.stderr
    assert _fix_state(repo, "reg-remote-start")["regression"]["commit"] == remote_for_start

    remote_for_amend = _push_from_clone(
        repo, tmp_path, "teammate-amend", "remote_amend.py", "remote = 2\n", "Land remote amend commit")
    fetched_amend = repo.forge("fix", "amend", "plain-fix", "--regression-of", remote_for_amend,
                               "--because", "Resolves freshly fetched remote commit on amend")
    assert fetched_amend.returncode == 0, fetched_amend.stdout + fetched_amend.stderr
    assert _fix_state(repo, "plain-fix")["regression"]["commit"] == remote_for_amend


def test_3_master_default_branch_and_new_repo_setup(repo, gh, tmp_path):
    # Adopted repo whose default branch is `master` discovers origin/master instead of hardcoding main.
    _init_repo(repo, "master")
    master_commit = _commit_on_default(
        repo, "master",
        {"app.py": "ok = True\n"},
        "Ship feature (#77)",
    )
    # Offline PR fallback on origin/master (gh stub has no rule for PR 77, so it falls back to git log).
    res = repo.forge("fix", "start", "Repair master feature", "--slug", "master-reg",
                     "--done", "Master feature works", "--regression-of", "#77")
    assert res.returncode == 0, res.stdout + res.stderr
    assert _fix_state(repo, "master-reg")["regression"] == {
        "origin": "#77", "kind": "fix-forward", "commit": master_commit,
        "item": None, "pr": 77,
    }

    # New repo created via `forge init` gets the updated guides and command options.
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for host in (".claude", ".codex"):
        assert "--regression-of" in (client / host / "skills/forge/SKILL.md").read_text("utf-8")
        assert "## Confirmed regressions" in (client / host / "skills/forge/run-reference.md").read_text("utf-8")
