"""CI owns combined-head tests for custom commands on new and upgraded clients.

Test audit: protect routing and admission through the real merge command.
Custom fast commands previously entered the laptop lane in CI repos.
Broad-pytest cases miss this failure. Reuse client setup, fake only external
services, and add no production seam.

Retry audit: preserve the saved combined head's check names after failed or
timed-out waits. Earlier cases ended after one attempt and missed that lifecycle.
Extend the same command cases with real retries, without another test seam.
"""
import json
import re
import sys

import pytest

from test_close import env, run  # noqa: F401
from test_merge_refreshes_behind_base import _client, _github_moves_default

STORY = "FIX-MERGE-RETEST-IN-CI"


@pytest.mark.parametrize("previous,configuration", [(False, "same"), (False, "local"), (False, "rename")], ids=["new-repo", "enable-ci", "rename-check"])
def test_1_merge_waits_for_combined_ci_without_laptop_tests(env, tmp_path, previous, configuration):
    log = _client(env, tmp_path, previous)
    env.repo.git("fetch", "-q", "origin", "main")
    if configuration == "local":
        _, setup = env.start("settings", "fix/settings", ".factory/fixes/settings.json",
                             {"kind": "fix", "done_when": "forge.toml uses laptop tests"}, {})
        config = (setup / "forge.toml").read_text("utf-8")
        env.commit(setup, "forge.toml", config.replace('test_place = "ci"', 'test_place = "local"'))
        env.repo.git("merge", "-q", "--ff-only", "fix/settings")
        remote = env.repo.git("remote", "get-url", "origin")
        env.repo.git("fetch", "-q", str(env.repo.path), "main:main", cwd=remote)
        env.repo.git("fetch", "-q", "origin", "main")
    check = "app-tests" if configuration == "rename" else "tests"
    env.checks([run(check), run("forge-pr-check")])
    item, where = env.start_fix({"app.py": "print('hello')\n",
                                 "README.md": "Branch greeting\n\nKeep this paragraph.\n\nOld closing\n"},
                                done_when="forge.toml runs tests in CI")
    if configuration != "same":
        config = (where / "forge.toml").read_text("utf-8")
        config = config.replace('test_place = "local"', 'test_place = "ci"')
        config = config.replace('checks = ["tests",', f'checks = ["{check}",')
        env.commit(where, "forge.toml", config)
    env.open_pr("")
    closed = env.close(item)
    if configuration == "rename":
        # Renaming a check removes the previous name. Product edits must now
        # wait until a separate check-removal fix merges.
        assert closed.returncode != 0
        assert "Removed checks: tests." in closed.stderr
        assert "land the removal in its own fix" in closed.stderr
        assert not env.review_calls()
        return
    assert closed.returncode == 0, closed.stdout + closed.stderr
    original = env.repo.git("rev-parse", "HEAD", cwd=where)
    remote = env.repo.git("remote", "get-url", "origin")
    other = tmp_path / "incoming"
    env.repo.git("clone", "-q", remote, str(other))
    env.commit(other, "README.md",
               "Original greeting\n\nKeep this paragraph.\n\nOther closing\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    advanced = env.repo.git("rev-parse", "HEAD", cwd=other)
    _github_moves_default(env, False, "CLEAN")
    (env.repo.bin / "default-moved").write_text(advanced, encoding="utf-8")
    waiting = (run(check, None, "queued") if configuration == "rename" else run(check, "failure"))
    env.checks([waiting, run("forge-pr-check")])
    env.gh.respond("api", "--paginate", "--jq", ".check_runs[]", "--include",
                   f"repos/{{owner}}/{{repo}}/commits/{original}/check-runs?per_page=100",
                   stdout="".join(json.dumps(check) + "\n" for check in
                                  [run(check), run("forge-pr-check")]))

    merged = env.repo.forge("merge", item)

    assert not log.exists(), merged.stdout + merged.stderr
    assert "Pull request CI runs the combined change's tests." in merged.stdout
    assert merged.returncode != 0, merged.stdout + merged.stderr
    reason = (f"{check} is still queued" if configuration == "rename" else
              f"Checks failed on the pull request: {check}.")
    assert reason in merged.stderr
    assert not env.gh_calls("pr", "merge")
    published = env.repo.git("rev-parse", "HEAD", cwd=where)
    assert published != original
    remote_branch = env.repo.git("ls-remote", "origin", "refs/heads/fix/tidy-readme")
    assert remote_branch.split()[0] == published
    env.repo.git("merge-base", "--is-ancestor", advanced, published, cwd=remote)
    assert env.gh_calls("api", path=f"/commits/{published}/")

    retried = env.repo.forge("merge", item)

    assert retried.returncode != 0, retried.stdout + retried.stderr
    assert reason in retried.stderr
    assert not env.gh_calls("pr", "merge")
    assert not log.exists()
    assert env.repo.git("rev-parse", "HEAD", cwd=where) == published
    assert "main moved;" not in retried.stdout
    commit_checks_path = f"/commits/{published}/"
    before_checks = len(env.gh_calls("api", path=commit_checks_path))
    env.checks([run(check), run("forge-pr-check")])

    finished = env.repo.forge("merge", item)

    assert finished.returncode == 0, finished.stdout + finished.stderr
    attempt, = env.gh_calls("pr", "merge")
    assert attempt[attempt.index("--match-head-commit") + 1] == published
    assert not log.exists()
    assert "main moved;" not in finished.stdout
    assert len(env.gh_calls("api", path=commit_checks_path)) > before_checks


# Audit: CI's public change-test command must select both sides of a merge.
# Existing tests fake CI results, so they miss an incoming test that names only
# an unchanged adapter. Real pytest decides failure; no test-only seam is used.
def test_2_ci_change_tests_include_incoming_tests_on_combined_code(env, tmp_path):
    _client(env, tmp_path, False, fast_test=False)
    env.repo.git("fetch", "-q", "origin", "main")
    _, setup = env.start("test-setup", "fix/test-setup", ".factory/fixes/test-setup.json",
                         {"kind": "fix", "done_when": "The client checks pricing"}, {})
    config = (setup / "forge.toml").read_text("utf-8")
    command = f'"{sys.executable}" -m pytest tests -q'
    config = re.sub(r'^test = .*$', lambda _: 'test = ' + json.dumps(command), config, flags=re.M)
    env.commit(setup, "forge.toml", config)
    env.commit(setup, "pricing.py", "PRICE = 1\n")
    env.commit(setup, "checkout.py", "from pricing import PRICE\ndef total():\n    return PRICE\n")
    env.commit(setup, "tests/test_pricing.py", "from pricing import PRICE\ndef test_price():\n    assert PRICE > 0\n")
    env.repo.git("merge", "-q", "--ff-only", "fix/test-setup")
    remote = env.repo.git("remote", "get-url", "origin")
    env.repo.git("fetch", "-q", str(env.repo.path), "main:main", cwd=remote)
    env.repo.git("fetch", "-q", "origin", "main")
    _, where = env.start_fix({"pricing.py": "PRICE = 2\n"})
    other = tmp_path / "incoming"
    env.repo.git("clone", "-q", remote, str(other))
    env.commit(other, "tests/test_checkout.py",
               "from checkout import total\ndef test_total():\n    assert total() == 1\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    env.repo.git("fetch", "-q", "origin", "main", cwd=where)
    env.repo.git("merge", "-q", "--no-edit", "origin/main", cwd=where)
    # Actions checks out a synthetic merge with main as its first parent.
    # The branch's earlier merge is on the synthetic commit's second-parent path.
    env.repo.git("checkout", "-q", "--detach", "origin/main", cwd=where)
    env.repo.git("merge", "-q", "--no-ff", "--no-edit", "fix/tidy-readme", cwd=where)

    tested = env.repo.forge("test", "--change", cwd=where)

    assert tested.returncode != 0, tested.stdout + tested.stderr
    assert "tests/test_checkout.py::test_total" in tested.stdout + tested.stderr


def test_3_merge_exits_and_cleans_up_when_pr_merged_outside_forge(env, tmp_path, monkeypatch):
    _client(env, tmp_path, False)
    env.repo.git("fetch", "-q", "origin", "main")
    env.checks([run("tests"), run("forge-pr-check")])
    item, where = env.start_fix({"app.py": "print('hello')\n",
                                 "README.md": "Branch greeting\n\nKeep this paragraph.\n\nOld closing\n"},
                                done_when="forge merge notices external merges")
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr

    # Advance main so forge merge combines main into the branch and waits on CI checks.
    remote = env.repo.git("remote", "get-url", "origin")
    other = tmp_path / "incoming"
    env.repo.git("clone", "-q", remote, str(other))
    env.commit(other, "README.md", "Original greeting\n\nKeep this paragraph.\n\nOther closing\n")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    advanced = env.repo.git("rev-parse", "HEAD", cwd=other)
    _github_moves_default(env, False, "CLEAN")
    (env.repo.bin / "default-moved").write_text(advanced, encoding="utf-8")

    # Keep the combined-commit checks running forever, and simulate the owner merging the PR
    # on GitHub once the wait starts polling the pull request.
    env.checks([run("tests", None, "in_progress"), run("forge-pr-check")])
    stub = env.repo.bin / "gh"
    intercept = '''
if args[:2] == ["pr", "view"]:
    merged_flag = here / "externally-merged"
    checks_seen = here / "saw-running-checks"
    if "--jq" in args and ".state" in args and merged_flag.exists():
        print("MERGED")
        sys.exit(0)
    if "--json" in args and "mergeable" in args[args.index("--json") + 1]:
        if checks_seen.exists():
            merged_flag.touch()
            head = subprocess.run(["git", "rev-parse", "origin/fix/tidy-readme"],
                                  capture_output=True, text=True).stdout.strip()
            print(json.dumps({"number": 7, "state": "MERGED", "mergedAt": "2026-12-24T00:00:00Z",
                              "headRefName": "fix/tidy-readme", "headRefOid": head,
                              "baseRefName": "main", "mergeable": "UNKNOWN"}))
            sys.exit(0)
        checks_seen.touch()
if args[:2] == ["pr", "list"] and (here / "externally-merged").exists():
    head = subprocess.run(["git", "rev-parse", "origin/fix/tidy-readme"],
                          capture_output=True, text=True).stdout.strip()
    print(json.dumps([{"number": 7, "title": "Tidy README", "state": "MERGED",
                       "mergedAt": "2026-12-24T00:00:00Z", "isDraft": False,
                       "headRefName": "fix/tidy-readme", "headRefOid": head,
                       "baseRefName": "main", "body": "<!-- forge:begin -->\\n<!-- forge:end -->",
                       "url": "https://github.com/acme/shop/pull/7"}]))
    sys.exit(0)
'''
    stub.write_text(stub.read_text("utf-8").replace(
        "args = sys.argv[1:]\n", "args = sys.argv[1:]\n" + intercept, 1), encoding="utf-8")

    monkeypatch.setenv("FORGE_CHECKS_WAIT", "2")
    monkeypatch.setenv("FORGE_CHECKS_POLL", "0.05")
    edits_before_merge = len(env.gh_calls("pr", "edit"))
    merged = env.repo.forge("merge", item)

    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert f"Merged {item}" in merged.stdout, merged.stdout
    assert not env.gh_calls("pr", "merge"), "must not call gh pr merge after external merge"
    edits_after_merge = env.gh_calls("pr", "edit")[edits_before_merge:]
    assert edits_after_merge, "must update the pull request record after external merge"
    assert not where.exists(), "must remove the merged fix worktree"
    assert not env.repo.git("branch", "--list", "fix/tidy-readme")
