"""Confirmed regression attribution on `forge fix start` and `forge fix amend`."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from test_setup import _fresh_client
from test_worker import calls, install_claude

STORY = "FORGE-ESCAPES-1"


def assert_regression_guides(skill_md: str, run_ref: str) -> None:
    assert "--regression-of <origin>" in skill_md
    assert "--escape-kind" in skill_md
    assert "run-reference.md#confirmed-regressions" in skill_md
    assert "## Confirmed regressions\n" in run_ref
    section = run_ref.split("## Confirmed regressions\n", 1)[1].split("\n## ", 1)[0]
    for token in (
        "--regression-of <origin>",
        "forge fix start",
        "forge fix amend",
        "--escape-kind",
        "fix-forward",
        "revert",
        "release-failure",
        "defaults to `fix-forward`",
    ):
        assert token in section, f"missing {token!r} in Confirmed regressions section"


def assert_regression_brief(brief: str) -> None:
    normalized = " ".join(brief.split())
    assert (
        "For a confirmed regression, the coordinator links it with "
        "`--regression-of <origin>` and `--escape-kind` on `forge fix start` or `fix amend`."
    ) in normalized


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


def _dated_git(repo, *args: str, date: str, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    done = subprocess.run(
        ["git", *args], cwd=cwd or repo.path, env=env,
        capture_output=True, text=True, encoding="utf-8", check=True,
    )
    return done.stdout.strip()


def _commit_on_default(
    repo, branch: str, files: dict[str, str], message: str, *, date: str | None = None,
) -> str:
    for rel, content in files.items():
        repo.write(rel, content)
    repo.git("add", *files.keys())
    if date:
        _dated_git(repo, "commit", "-q", "-m", message, date=date)
    else:
        repo.git("commit", "-q", "-m", message)
    repo.git("push", "-q", "origin", branch)
    return repo.git("rev-parse", "HEAD").strip()


def _land_started_fix(
    repo, slug: str, code_file: str, code_content: str, message: str, *, date: str,
) -> str:
    """Copy a started fix's state onto main as a landed commit, then remove its worktree."""
    checkout = repo.path.with_name(f"{repo.path.name}-fix-{slug}")
    state_rel = f".factory/fixes/{slug}.json"
    state_text = (checkout / state_rel).read_text("utf-8")
    commit = _commit_on_default(
        repo, "main", {state_rel: state_text, code_file: code_content}, message, date=date,
    )
    repo.git("worktree", "remove", "--force", str(checkout))
    repo.git("branch", "-D", f"fix/{slug}")
    return commit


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
    # Declare disjoint scopes so file-queue ordering lets unrelated regression checks run together.
    reg_record = repo.path.with_name(f"{repo.path.name}-fix-reg-item") / ".factory/fixes/reg-item.json"
    reg_record.write_text(json.dumps({**json.loads(reg_record.read_text("utf-8")), "scope": ["reg-item.txt"]}), "utf-8")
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
    for slug in ("reg-revert", "reg-pr", "reg-sha", "waiting-fix", "question-fix"):
        rec = repo.path.with_name(f"{repo.path.name}-fix-{slug}") / f".factory/fixes/{slug}.json"
        rec.write_text(json.dumps({**json.loads(rec.read_text("utf-8")), "scope": [f"{slug}.txt"]}), "utf-8")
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


def test_2_board_reports_escaped_regressions(repo, gh, tmp_path, monkeypatch):
    # 0. A repo with only its root commit reports merged_changes == 0 and None rates.
    empty_remote = tmp_path / "empty-remote.git"
    empty_local = tmp_path / "empty-local"
    repo.git("init", "-q", "--bare", str(empty_remote), cwd=tmp_path)
    repo.git("init", "-q", "-b", "main", str(empty_local), cwd=tmp_path)
    repo.git("config", "user.email", "t@e.com", cwd=empty_local)
    repo.git("config", "user.name", "Test", cwd=empty_local)
    version = repo.forge("--version").stdout.split()[-1]
    (empty_local / "forge.toml").write_text(
        f'version = "{version}"\ntools = "both"\ntest = "true"\nmerge = "human"\n', encoding="utf-8",
    )
    repo.git("add", "forge.toml", cwd=empty_local)
    repo.git("commit", "-q", "-m", "Root commit", cwd=empty_local)
    repo.git("remote", "add", "origin", str(empty_remote), cwd=empty_local)
    repo.git("push", "-q", "-u", "origin", "main", cwd=empty_local)
    zero_board = repo.forge("board", "--json", cwd=empty_local)
    assert zero_board.returncode == 0, zero_board.stdout + zero_board.stderr
    assert json.loads(zero_board.stdout)["escapes"] == {
        "merged_changes": 0,
        "counts": {"reverts": 0, "fix_forwards": 0, "release_failures": 0,
                   "total_confirmed": 0, "unattributed": 0},
        "per_1000": {"reverts": None, "fix_forwards": None,
                     "release_failures": None, "total_confirmed": None},
        "entries": [],
    }

    # Build a full history on origin/main covering every confirmed and unattributed escape case.
    _commit_on_default(
        repo, "main",
        {"forge.toml": f'version = "{version}"\ntools = "both"\ntest = "true"\nmerge = "human"\n'},
        "Add forge.toml", date="2026-11-01T10:00:00+00:00",
    )
    c_billing = _commit_on_default(
        repo, "main", {"billing.py": "v = 1\n"}, "Ship billing feature (#10)",
        date="2026-11-02T10:00:00+00:00",
    )
    c_release = _commit_on_default(
        repo, "main", {"release.py": "v = 1\n"}, "Ship release candidate (#11)",
        date="2026-11-03T10:00:00+00:00",
    )
    c_plain = _commit_on_default(
        repo, "main", {"plain.py": "v = 1\n"}, "Ship plain change (#12)",
        date="2026-11-04T10:00:00+00:00",
    )
    # Create a real merge commit on main so git revert -m 1 emits a merge-commit revert body.
    repo.git("checkout", "-q", "-b", "feat/cart")
    repo.write("cart.py", "items = []\n")
    repo.git("add", "cart.py")
    _dated_git(repo, "commit", "-q", "-m", "Add cart module", date="2026-11-05T09:00:00+00:00")
    repo.git("checkout", "-q", "main")
    _dated_git(
        repo, "merge", "-q", "--no-ff", "feat/cart", "-m", "Merge pull request #13 from org/cart",
        date="2026-11-05T10:00:00+00:00",
    )
    repo.git("push", "-q", "origin", "main")
    c_merge = repo.git("rev-parse", "HEAD").strip()
    repo.git("branch", "-D", "feat/cart")

    # Create a merged side-branch commit (non-first-parent) so reverting it exercises batched PR subject lookup.
    repo.git("checkout", "-q", "-b", "feat/tax")
    repo.write("tax.py", "rate = 0.1\n")
    repo.git("add", "tax.py")
    _dated_git(repo, "commit", "-q", "-m", "Add cart tax helper (#16)", date="2026-11-05T11:00:00+00:00")
    c_side_tax = repo.git("rev-parse", "HEAD").strip()
    repo.git("checkout", "-q", "main")
    _dated_git(
        repo, "merge", "-q", "--no-ff", "feat/tax", "-m", "Merge pull request #17 from org/tax",
        date="2026-11-05T12:00:00+00:00",
    )
    repo.git("push", "-q", "origin", "main")
    repo.git("branch", "-D", "feat/tax")

    c_ship = _commit_on_default(
        repo, "main", {"shipping.py": "rate = 5\n"}, "Ship shipping change (#14)",
        date="2026-11-06T10:00:00+00:00",
    )
    c_checkout = _commit_on_default(
        repo, "main", {"checkout.py": "total = 1\n"}, "Ship checkout change (#15)",
        date="2026-11-07T10:00:00+00:00",
    )

    # 1. Confirmed fix-forward fix merged more than 7 days before FORGE_NOW.
    res = repo.forge("fix", "start", "Fix billing rounding", "--slug", "fix-old-ff",
                     "--done", "Billing rounds cleanly", "--regression-of", c_billing)
    assert res.returncode == 0, res.stdout + res.stderr
    c_old_ff = _land_started_fix(
        repo, "fix-old-ff", "billing.py", "v = 2\n", "Fix billing rounding (#20)",
        date="2026-11-10T10:00:00+00:00",
    )

    # 2. Confirmed release-failure fix linked by PR number.
    gh.respond("pr", "view", "11", stdout=json.dumps({
        "number": 11, "state": "MERGED",
        "mergeCommit": {"oid": c_release}, "baseRefName": "main",
    }))
    res = repo.forge("fix", "start", "Fix failed release promotion", "--slug", "fix-rel-fail",
                     "--done", "Release promotion succeeds",
                     "--regression-of", "#11", "--escape-kind", "release-failure")
    assert res.returncode == 0, res.stdout + res.stderr
    c_rel_fail = _land_started_fix(
        repo, "fix-rel-fail", "release.py", "v = 2\n", "Fix failed release (#21)",
        date="2026-12-01T10:00:00+00:00",
    )

    # 3. Plain Git `Revert "..."` commit.
    _dated_git(repo, "revert", "--no-edit", c_plain, date="2026-12-02T10:00:00+00:00")
    repo.git("push", "-q", "origin", "main")
    c_plain_revert = repo.git("rev-parse", "HEAD").strip()

    # 4. Verified Git merge-commit revert (`This reverts commit <sha>, reversing changes made to ...`).
    _dated_git(repo, "revert", "-m", "1", "--no-edit", c_merge, date="2026-12-03T10:00:00+00:00")
    repo.git("push", "-q", "origin", "main")
    c_merge_revert = repo.git("rev-parse", "HEAD").strip()

    # 4b. Plain Git revert of a non-first-parent merged commit (exercises batched origin PR subject lookup).
    _dated_git(repo, "revert", "--no-edit", c_side_tax, date="2026-12-03T11:00:00+00:00")
    repo.git("push", "-q", "origin", "main")
    c_side_revert = repo.git("rev-parse", "HEAD").strip()

    # 5. Linked fix that is subsequently reverted (both confirmed events must remain visible).
    res = repo.forge("fix", "start", "Fix checkout edge", "--slug", "fix-later-reverted",
                     "--done", "Checkout edge works", "--regression-of", c_checkout)
    assert res.returncode == 0, res.stdout + res.stderr
    c_later_rev_fix = _land_started_fix(
        repo, "fix-later-reverted", "checkout.py", "total = 2\n", "Fix checkout edge (#22)",
        date="2026-12-04T10:00:00+00:00",
    )
    _dated_git(repo, "revert", "--no-edit", c_later_rev_fix, date="2026-12-05T10:00:00+00:00")
    repo.git("push", "-q", "origin", "main")
    c_revert_of_fix = repo.git("rev-parse", "HEAD").strip()

    # 6. Forge-linked revert fix whose landing commit is also a Git revert (no double-counting).
    res = repo.forge("fix", "start", "Revert billing change", "--slug", "fix-managed-revert",
                     "--done", "Billing restored",
                     "--regression-of", c_billing, "--escape-kind", "revert")
    assert res.returncode == 0, res.stdout + res.stderr
    c_managed_revert = _land_started_fix(
        repo, "fix-managed-revert", "billing.py", "v = 0\n",
        f'Revert "Ship billing feature (#10)" (#23)\n\nThis reverts commit {c_billing}.',
        date="2026-12-06T10:00:00+00:00",
    )

    # 7. Unlinked revert-worded fix whose landing IS a verified Git revert (unattributed += 0, reverts += 1).
    c_unlinked_git_rev = _commit_on_default(
        repo, "main",
        {".factory/fixes/unlinked-git-revert.json": json.dumps({
            "kind": "fix", "status": "merged", "why": "Revert broken shipping change",
        }) + "\n", "shipping.py": "rate = 0\n"},
        f'Revert "Ship shipping change (#14)" (#24)\n\nThis reverts commit {c_ship}.',
        date="2026-12-07T10:00:00+00:00",
    )

    # 8. Non-revert squash commit with embedded `This reverts commit ...` lines (0 confirmed, 0 unattributed).
    _commit_on_default(
        repo, "main", {"dashboard.py": "ok = True\n"},
        f"Polish dashboard layout (#25)\n\nBranch cleanup:\nThis reverts commit {c_plain}.\n"
        "This reverts commit deadbeefdeadbeefdeadbeefdeadbeefdeadbeef.",
        date="2026-12-08T10:00:00+00:00",
    )

    # 9. Unverifiable Git revert on the same landing commit as an unlinked revert-worded fix (counted once).
    _commit_on_default(
        repo, "main",
        {".factory/fixes/unverifiable-rev.json": json.dumps({
            "kind": "fix", "status": "merged", "why": "Revert phantom deploy",
        }) + "\n", "phantom.py": "x = 0\n"},
        'Revert "Phantom deploy" (#26)\n\nThis reverts commit deadbeefdeadbeefdeadbeefdeadbeefdeadbeef.',
        date="2026-12-09T10:00:00+00:00",
    )

    # 10. Unlinked regression-worded fix whose landing is not a Git revert (unattributed only).
    _commit_on_default(
        repo, "main",
        {".factory/fixes/unlinked-reg.json": json.dumps({
            "kind": "fix", "status": "merged", "why": "Fix payment regression in retries",
        }) + "\n", "retries.py": "n = 3\n"},
        "Fix payment retries (#27)",
        date="2026-12-10T10:00:00+00:00",
    )

    expected_escapes = {
        "merged_changes": 20,
        "counts": {
            "reverts": 6,
            "fix_forwards": 2,
            "release_failures": 1,
            "total_confirmed": 9,
            "unattributed": 2,
        },
        "per_1000": {
            "reverts": 300.0,
            "fix_forwards": 100.0,
            "release_failures": 50.0,
            "total_confirmed": 450.0,
        },
        "entries": [
            {"kind": "revert", "origin_commit": c_ship, "origin_item": None, "origin_pr": 14,
             "fix_item": "unlinked-git-revert", "fix_commit": c_unlinked_git_rev, "fix_pr": 24,
             "at": "2026-12-07T10:00:00+00:00"},
            {"kind": "revert", "origin_commit": c_billing, "origin_item": None, "origin_pr": 10,
             "fix_item": "fix-managed-revert", "fix_commit": c_managed_revert, "fix_pr": 23,
             "at": "2026-12-06T10:00:00+00:00"},
            {"kind": "revert", "origin_commit": c_later_rev_fix, "origin_item": "fix-later-reverted",
             "origin_pr": 22, "fix_item": None, "fix_commit": c_revert_of_fix, "fix_pr": None,
             "at": "2026-12-05T10:00:00+00:00"},
            {"kind": "fix-forward", "origin_commit": c_checkout, "origin_item": None, "origin_pr": 15,
             "fix_item": "fix-later-reverted", "fix_commit": c_later_rev_fix, "fix_pr": 22,
             "at": "2026-12-04T10:00:00+00:00"},
            {"kind": "revert", "origin_commit": c_side_tax, "origin_item": None, "origin_pr": 16,
             "fix_item": None, "fix_commit": c_side_revert, "fix_pr": None,
             "at": "2026-12-03T11:00:00+00:00"},
            {"kind": "revert", "origin_commit": c_merge, "origin_item": None, "origin_pr": 13,
             "fix_item": None, "fix_commit": c_merge_revert, "fix_pr": None,
             "at": "2026-12-03T10:00:00+00:00"},
            {"kind": "revert", "origin_commit": c_plain, "origin_item": None, "origin_pr": 12,
             "fix_item": None, "fix_commit": c_plain_revert, "fix_pr": None,
             "at": "2026-12-02T10:00:00+00:00"},
            {"kind": "release-failure", "origin_commit": c_release, "origin_item": None, "origin_pr": 11,
             "fix_item": "fix-rel-fail", "fix_commit": c_rel_fail, "fix_pr": 21,
             "at": "2026-12-01T10:00:00+00:00"},
            {"kind": "fix-forward", "origin_commit": c_billing, "origin_item": None, "origin_pr": 10,
             "fix_item": "fix-old-ff", "fix_commit": c_old_ff, "fix_pr": 20,
             "at": "2026-11-10T10:00:00+00:00"},
        ],
    }

    monkeypatch.setenv("FORGE_NOW", "2026-12-10T12:00:00+00:00")

    # Online: GitHub returns a partial PR window (only 2 PRs); denominator stays pinned to Git first-parents.
    gh.respond("pr", "list", stdout=json.dumps([
        {"number": 27, "headRefName": "fix/unlinked-reg", "state": "MERGED",
         "mergedAt": "2026-12-10T10:00:00+00:00", "files": [], "body": ""},
        {"number": 26, "headRefName": "fix/unverifiable-rev", "state": "MERGED",
         "mergedAt": "2026-12-09T10:00:00+00:00", "files": [], "body": ""},
    ]))
    online_json_res = repo.forge("board", "--json")
    assert online_json_res.returncode == 0, online_json_res.stdout + online_json_res.stderr
    online_json = json.loads(online_json_res.stdout)
    # Confirm 7-day trimming removed fix-old-ff from `items`, while `escapes` still includes it.
    assert "fix-old-ff" not in {row["id"] for row in online_json["items"]}
    assert online_json["escapes"] == expected_escapes

    online_out_path = tmp_path / "board-online.json"
    online_out_res = repo.forge("board", "--out", str(online_out_path))
    assert online_out_res.returncode == 0, online_out_res.stdout + online_out_res.stderr
    online_out = json.loads(online_out_path.read_text("utf-8"))
    assert online_out["escapes"] == expected_escapes

    # Offline: clear GitHub caches and make gh fail; both exports must remain identical.
    forge_dir = repo.path / ".git/forge"
    for cache_file in forge_dir.glob("*cache*.json"):
        cache_file.unlink(missing_ok=True)
    gh.respond("pr", "list", exit=1, stderr="offline")
    gh.respond("api", exit=1, stderr="offline")

    offline_json_res = repo.forge("board", "--json")
    assert offline_json_res.returncode == 0, offline_json_res.stdout + offline_json_res.stderr
    offline_json = json.loads(offline_json_res.stdout)
    assert offline_json["escapes"] == expected_escapes

    offline_out_path = tmp_path / "board-offline.json"
    offline_out_res = repo.forge("board", "--out", str(offline_out_path))
    assert offline_out_res.returncode == 0, offline_out_res.stdout + offline_out_res.stderr
    offline_out = json.loads(offline_out_path.read_text("utf-8"))
    assert offline_out["escapes"] == expected_escapes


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

    # New repo created via `forge init` gets the updated coordinator/builder guides, command options, and `escapes` board view.
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    for host in (".claude", ".codex"):
        assert_regression_guides(
            (client / host / "skills/forge/SKILL.md").read_text("utf-8"),
            (client / host / "skills/forge/run-reference.md").read_text("utf-8"),
        )
    init_board = repo.forge("board", "--json", cwd=client)
    assert init_board.returncode == 0, init_board.stdout + init_board.stderr
    init_escapes = json.loads(init_board.stdout)["escapes"]
    assert init_escapes["counts"] == {
        "reverts": 0, "fix_forwards": 0, "release_failures": 0,
        "total_confirmed": 0, "unattributed": 0,
    }
    assert init_escapes["entries"] == []

    # Exercise both --regression-of and --escape-kind in the initialized client and verify its builder brief + board.
    builder_log = install_claude(repo)
    client_origin = repo.git("rev-parse", "origin/main", cwd=client).strip()
    started_client_reg = repo.forge(
        "fix", "start", "Repair client setup regression", "--slug", "client-reg",
        "--done", "Client regression is fixed", "--kind", "mechanical",
        "--regression-of", client_origin, "--escape-kind", "fix-forward", "--tool", "claude",
        cwd=client,
    )
    assert started_client_reg.returncode == 0, started_client_reg.stdout + started_client_reg.stderr
    client_tree = client.with_name(f"{client.name}-fix-client-reg")
    client_added_commit = repo.git("rev-parse", "HEAD", cwd=client_tree).strip()
    client_state_file = client_tree / ".factory/fixes/client-reg.json"
    assert json.loads(client_state_file.read_text("utf-8"))["regression"] == {
        "origin": client_origin, "kind": "fix-forward", "commit": client_origin,
        "item": None, "pr": None,
    }
    amended_client_reg = repo.forge(
        "fix", "amend", "client-reg", "--escape-kind", "release-failure",
        "--because", "Release promotion failed on initial setup",
        cwd=client_tree,
    )
    assert amended_client_reg.returncode == 0, amended_client_reg.stdout + amended_client_reg.stderr
    assert json.loads(client_state_file.read_text("utf-8"))["regression"]["kind"] == "release-failure"

    client_worked = repo.forge("work", "client-reg", "--tool", "claude", cwd=client_tree)
    assert client_worked.returncode == 0, client_worked.stdout + client_worked.stderr
    assert_regression_brief(calls(builder_log)[-1]["brief"])

    client_fix_commit = repo.git("rev-parse", "HEAD", cwd=client_tree).strip()
    repo.git("push", "-q", "origin", "fix/client-reg", cwd=client_tree)
    repo.git("--git-dir", str(tmp_path / "client.git"), "update-ref", "refs/heads/main", client_fix_commit)
    repo.git("pull", "-q", "--ff-only", "origin", "main", cwd=client)
    after_client_board = repo.forge("board", "--json", cwd=client)
    assert after_client_board.returncode == 0, after_client_board.stdout + after_client_board.stderr
    after_escapes = json.loads(after_client_board.stdout)["escapes"]
    assert after_escapes["counts"]["release_failures"] == 1
    assert after_escapes["counts"]["total_confirmed"] == 1
    assert after_escapes["entries"][0]["kind"] == "release-failure"
    assert after_escapes["entries"][0]["origin_commit"] == client_origin
    assert after_escapes["entries"][0]["fix_item"] == "client-reg"
    assert after_escapes["entries"][0]["fix_commit"] == client_added_commit
