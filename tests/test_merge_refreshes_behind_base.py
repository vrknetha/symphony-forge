"""Merge and land recover when the default branch advances after close.

Test-audit: the existing command cases own recovery, merged-head tests and status.
The old contract required a new review after a clean merge; the approved contract
reuses the earlier review. Keep its head as an ancestor of the combined head, and
retain all test-run, merge and conflict checks. No production test seam is needed.
"""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from conftest import FORGE_SHIM, GH_STUB, ROOT, _install, patient
from test_close import GREEN, env  # noqa: F401
from test_setup import _fresh_client
from test_running_commands_follow_changed_forge_pin import _earlier_release

STORY = "merge-behind-base"


def _client(env, tmp_path, previous, *, fast_test=True):
    if previous:
        patient(lambda: shutil.copytree(Path(__file__).parent / "fixtures/adopted-v1.2.2/client",
                                        env.repo.path, dirs_exist_ok=True))
        env.repo.git("add", "-A")
        env.repo.git("commit", "-qm", "Adopt earlier Forge")
        env.repo.git("push", "-q", "origin", "main")
    else:
        client, initialized = _fresh_client(env.repo, env.gh, tmp_path)
        assert initialized.returncode == 0, initialized.stderr
        env.repo.path = client
    _, prepared = env.start("prepare-client", "fix/prepare-client",
                            ".factory/fixes/prepare-client.json",
                            {"kind": "fix", "why": "Prepare the client",
                             "done_when": "The client runs its test command"}, {})
    config = (prepared / "forge.toml").read_text("utf-8")
    version = env.repo.forge("--version").stdout.split()[-1]
    config = config.replace('version = "v1.2.2"', f'version = "{version}"')
    config = config.replace('merge = "human"', 'merge = "agent"')
    config = re.sub(r'^test_place = .*\n', '', config, flags=re.M)
    config = 'test_place = "ci"\n' + config
    config = re.sub(r'^test = .*$', 'test = "python verify.py"', config, flags=re.M)
    config = re.sub(r'^fast_test = .*\n', '', config, flags=re.M)
    if fast_test:
        config = 'fast_test = "python verify.py"\n' + config
    env.commit(prepared, "forge.toml", config)
    synced = env.repo.forge("sync", cwd=prepared)
    assert synced.returncode == 0, synced.stderr
    log = tmp_path / "client-test-heads.jsonl"
    env.commit(prepared, "verify.py", (
        "import json, pathlib, subprocess\n"
        "assert pathlib.Path('app.py').read_text().startswith('print(')\n"
        "head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
        f"with pathlib.Path({json.dumps(log.as_posix())}).open('a', encoding='utf-8') as out:\n"
        "    out.write(json.dumps(head) + '\\n')\n"))
    env.commit(prepared, "README.md", "Original greeting\n\nKeep this paragraph.\n\nOld closing\n")
    env.repo.git("merge", "-q", "--ff-only", "fix/prepare-client")
    # The fixture's GitHub lands setup; installed client hooks rightly refuse a main push.
    remote = Path(env.repo.git("remote", "get-url", "origin"))
    env.repo.git("fetch", "-q", str(env.repo.path), "main:main", cwd=remote)
    env.checks(GREEN)
    return log


def _github_moves_default(env, conflict, merge_state, upgraded=None, failing_test=False):
    """GitHub advances main at the first merge attempt, then enforces head matching."""
    remote = env.repo.git("remote", "get-url", "origin")
    code = '''import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
remote = REMOTE
conflict = CONFLICT
merge_state = MERGE_STATE
upgraded = UPGRADED
failing_test = FAILING_TEST
marker = here / "default-moved"
merged = here / "github-merged"
def git(*words, cwd=None):
    return subprocess.check_output(["git", *words], cwd=cwd, text=True).strip()
if args[:2] in (["pr", "merge"], ["pr", "view"], ["pr", "list"]):
    with (here / "gh-calls.jsonl").open("a", encoding="utf-8") as calls:
        calls.write(json.dumps(args) + "\\n")
    head = git("ls-remote", remote, "refs/heads/fix/tidy-readme").split()[0]
    if args[:2] == ["pr", "list"]:
        # Close must see the up-to-date requirement or GitHub-only clash after main moves,
        # even when its own trial merge can resolve the changed lines.
        print(json.dumps([{"number": 7, "state": "OPEN", "body": "", "isDraft": False,
                           "mergeable": "CONFLICTING" if marker.exists() and merge_state == "DIRTY" else "MERGEABLE",
                           "mergeStateStatus": merge_state if marker.exists() else "CLEAN"}]))
        sys.exit(0)
    if args[:2] == ["pr", "view"]:
        state = "MERGED" if merged.exists() else "OPEN"
        if "--jq" in args:
            print(state)
        else:
            print(json.dumps({"number": 7, "state": state, "baseRefName": "main",
                              "headRefOid": head, "headRefName": "fix/tidy-readme",
                              "title": "Tidy readme", "isDraft": False, "body": "",
                              "mergeStateStatus": merge_state}))
        sys.exit(0)
    if not marker.exists():
        checkout = here / "other-merge"
        git("clone", "-q", remote, str(checkout))
        text = (checkout / "README.md").read_text(encoding="utf-8")
        text = text.replace("Original greeting", "Other greeting") if conflict else text.replace("Old closing", "Other closing")
        (checkout / "README.md").write_bytes(text.encode("utf-8"))  # Same bytes on Windows as on Linux.
        git("add", "README.md", cwd=checkout)
        if upgraded is not None:
            (checkout / "forge.toml").write_bytes(upgraded.encode("utf-8"))
            git("add", "forge.toml", cwd=checkout)
        if failing_test:
            (checkout / "verify.py").write_text("raise AssertionError('The upgraded client test fails')\\n", encoding="utf-8")
            git("add", "verify.py", cwd=checkout)
        git("commit", "-qm", "Another pull request merged", cwd=checkout)
        git("push", "-q", "origin", "main", cwd=checkout)
        marker.write_text(git("rev-parse", "HEAD", cwd=checkout), encoding="utf-8")
        sys.stderr.write("Pull request branch is not up to date with the base branch.\\n"
                         "gh pr checkout 7 && git fetch origin main && git merge origin/main\\n")
        sys.exit(1)
    assert args[args.index("--match-head-commit") + 1] == head
    checkout = here / "github-merge"
    git("clone", "-q", remote, str(checkout))
    git("fetch", "-q", "origin", "fix/tidy-readme", cwd=checkout)
    subprocess.run(["git", "merge-base", "--is-ancestor", marker.read_text(), "FETCH_HEAD"],
                   cwd=checkout, check=True)
    git("merge", "--squash", "FETCH_HEAD", cwd=checkout)
    git("commit", "-qm", args[args.index("--subject") + 1], cwd=checkout)
    git("push", "-q", "origin", "main", cwd=checkout)
    merged.write_text("merged", encoding="utf-8")
    sys.exit(0)
'''.replace("REMOTE", json.dumps(remote)).replace("conflict = CONFLICT", f"conflict = {conflict!r}").replace(
    "MERGE_STATE", json.dumps(merge_state)).replace("UPGRADED", repr(upgraded)).replace(
    "FAILING_TEST", repr(failing_test))
    fallback = GH_STUB.format(python=sys.executable).split("\n", 1)[1]
    _install(env.repo.bin, "gh", "#!" + sys.executable + "\n" + code + fallback)


@pytest.mark.parametrize("previous,command,merge_state,conflict", [(False, "merge", "BEHIND", False), (False, "land", "BEHIND", False), (False, "merge", "DIRTY", True), (False, "land", "DIRTY", True)], ids=["new-merge-behind-clean", "new-land-behind-clean", "new-merge-conflict", "new-land-conflict"])
def test_1_merge_and_land_refresh_behind_base_or_preserve_conflict(
        env, tmp_path, previous, command, conflict, merge_state):
    test_log = _client(env, tmp_path, previous)
    item, where = env.start_fix({"app.py": "print('hello')\n",
                                 "README.md": "Branch greeting\n\nKeep this paragraph.\n\nOld closing\n"})
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    first_head = env.repo.git("rev-parse", "HEAD", cwd=where)
    before_reviews = len(env.review_calls())
    reviewed_head = env.review_calls()[-1]["head"]
    _github_moves_default(env, conflict, merge_state)

    result = env.repo.forge(command, item)

    attempts = env.gh_calls("pr", "merge")
    if conflict:
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stderr.splitlines()[-2] == (
            "Merging main into fix/tidy-readme conflicts in README.md.")
        assert result.stderr.splitlines()[-1] == (
            "Next: forge work tidy-readme to merge the default branch and continue this work, then forge close tidy-readme")
        assert len(attempts) == 1
        assert len(env.review_calls()) == before_reviews
        if command == "land":
            env.repo.git("merge-base", "--is-ancestor", first_head, "HEAD", cwd=where)
            env.repo.git("diff", "--exit-code", first_head, "HEAD", "--",
                         ".", f":(exclude).factory/fixes/{item}.json", cwd=where)
        else:
            assert env.repo.git("rev-parse", "HEAD", cwd=where) == first_head
        assert env.repo.git("status", "--porcelain", cwd=where) == ""
        assert (where / "README.md").read_text("utf-8") == (
            "Branch greeting\n\nKeep this paragraph.\n\nOld closing\n")
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert len(attempts) == 2
        heads = [call[call.index("--match-head-commit") + 1] for call in attempts]
        assert heads[0] == first_head and heads[1] != first_head
        advanced = (env.repo.bin / "default-moved").read_text("utf-8")
        env.repo.git("merge-base", "--is-ancestor", advanced, heads[1])
        assert len(env.review_calls()) == before_reviews
        assert env.review_calls()[-1]["head"] == reviewed_head
        env.repo.git("merge-base", "--is-ancestor", reviewed_head, heads[1])
        # CI owns the tests for this repo, so close does not run verify.py locally after refresh.
        assert not test_log.exists()
        # The check query below must use the refreshed head after main advances.
        assert any(f"/commits/{heads[1]}/" in call[-1] for call in env.gh_calls("api"))
        assert env.repo.git("show", "origin/main:app.py") == "print('hello')"
        assert env.repo.git("show", "origin/main:README.md") == (
            "Branch greeting\n\nKeep this paragraph.\n\nOther closing")
        assert not where.exists()
        assert any("main" in line and "close" in line.lower() and "again" in line.lower()
                   for line in result.stdout.splitlines()), result.stdout


@pytest.mark.platform
@pytest.mark.parametrize("previous", [False], ids=["new-repo"])
@pytest.mark.parametrize("command,failing_test", [("merge", False), ("land", False),
                                                ("merge", True)],
                         ids=["merge-green-close", "land-green-close", "merge-red-close"])
def test_2_behind_recovery_finishes_close_under_the_upgraded_pin_before_retrying_merge(
        env, tmp_path, monkeypatch, previous, command, failing_test):
    test_log = _client(env, tmp_path, previous, fast_test=False)
    current = env.repo.forge("--version").stdout.split()[-1]
    prefix, patch = current.rsplit(".", 1)
    following = f"{prefix}.{int(patch) + 1}"
    # Reuse the release-acquisition harness, but run this checkout's actual CLI
    # as the parent. Only the selected future release gets a different version.
    _earlier_release(env)
    selected = env.tmp / "earlier-source"
    for name in ("state/settings.py", "workflows/review.py", "__init__.py"):
        shutil.copy2(ROOT / "src/forge" / name, selected / "forge" / name)
    version = selected / "forge" / "__init__.py"
    version.write_text(version.read_text("utf-8").replace(
        current.removeprefix("v"), following.removeprefix("v")), encoding="utf-8")
    _install(env.repo.bin, "forge", FORGE_SHIM.format(
        python=sys.executable, src=(ROOT / "src").as_posix()))
    _install(env.tmp / "current-bin", "forge", FORGE_SHIM.format(
        python=sys.executable, src=selected.as_posix()))
    # Windows can retain the removed checkout's empty folder while a parent waits
    # there. Reproduce that filesystem state on other hosts at the release edge.
    # The real merge still decides the result and removes the Git registration.
    launcher = env.repo.bin / "uv"
    launcher.write_text(launcher.read_text("utf-8").replace(
        json.dumps((ROOT / "src").as_posix()), json.dumps(selected.as_posix())).replace(
        "sys.exit(main())", """checkout = pathlib.Path.cwd()
status = main()
if status == 0 and args[5] in {"merge", "land"}:
    checkout.mkdir(exist_ok=True)
sys.exit(status)"""), encoding="utf-8")
    monkeypatch.setenv("FORGE_PINNED_RUN", current)
    _, prepared = env.start("repin-client", "fix/repin-client",
                            ".factory/fixes/repin-client.json",
                            {"kind": "fix", "why": "Run the earlier release",
                             "done_when": "The client uses its earlier Forge pin"}, {})
    config = (prepared / "forge.toml").read_text("utf-8")
    config = re.sub(r'^test_place = .*\n', '', config, flags=re.M)
    config = 'test_place = "local"\n' + config
    config = re.sub(r'version = "[^"]+"', f'version = "{current}"', config)
    config = re.sub(r'^fast_test = .*\n', '', config, flags=re.M)
    env.commit(prepared, "forge.toml", config)
    env.repo.git("merge", "-q", "--ff-only", "fix/repin-client")
    remote = Path(env.repo.git("remote", "get-url", "origin"))
    env.repo.git("fetch", "-q", str(env.repo.path), "main:main", cwd=remote)
    item, where = env.start_fix({"app.py": "print('hello')\n",
                                 "README.md": "Branch greeting\n\nKeep this paragraph.\n\nOld closing\n"})
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    first_head = env.repo.git("rev-parse", "HEAD", cwd=where)
    before_reviews = len(env.review_calls())
    reviewed_head = env.review_calls()[-1]["head"]
    upgraded = config.replace(f'version = "{current}"',
                              f'version = "{following}"\nfast_test = "python verify.py"')
    _github_moves_default(env, False, "BEHIND", upgraded, failing_test)

    done = env.repo.forge(command, item, cwd=where)

    assert f"Forge pin changed from {current} to {following}" in done.stdout

    attempts = env.gh_calls("pr", "merge")
    resumed = [entry["args"][5:] for line in
               (env.repo.bin / "uv-calls.jsonl").read_text("utf-8").splitlines()
               if (entry := json.loads(line))["args"][5] in {"close", "merge", "land"}]
    # Merge must finish the selected release's close first; land resumes its existing close loop.
    expected = [["land", item]] if command == "land" else (
        [["close", item]] if failing_test else [["close", item], ["merge", item]])
    assert resumed == expected
    if failing_test:
        assert done.returncode == 1, done.stdout + done.stderr
        assert "`python verify.py` failed on this machine; the next worker round gets its output." in done.stderr
        # Close reports the test output and keeps it for the next worker.
        logs = Path(env.repo.git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "forge"
        assert any("The upgraded client test fails" in log.read_text("utf-8")
                   for log in logs.glob("test-*.log"))
        assert len(attempts) == 1
        assert len(env.review_calls()) == before_reviews
        assert env.review_calls()[-1]["head"] == reviewed_head
        assert where.is_dir()
        assert not (env.repo.bin / "github-merged").exists()
        return
    assert done.returncode == 0, done.stdout + done.stderr
    # Standalone fix recovery does not retarget story-part pull requests.
    assert not env.gh_calls("pr", "list", "--base")
    assert len(attempts) == 2
    heads = [call[call.index("--match-head-commit") + 1] for call in attempts]
    assert heads[0] == first_head and heads[1] != first_head
    advanced = (env.repo.bin / "default-moved").read_text("utf-8")
    env.repo.git("merge-base", "--is-ancestor", advanced, heads[1])
    assert len(env.review_calls()) == before_reviews
    assert env.review_calls()[-1]["head"] == reviewed_head
    env.repo.git("merge-base", "--is-ancestor", reviewed_head, heads[1])
    tested = [json.loads(line) for line in test_log.read_text("utf-8").splitlines()]
    assert len(tested) == 2
    env.repo.git("merge-base", "--is-ancestor", advanced, tested[-1])
    assert env.repo.git("show", "origin/main:forge.toml") == upgraded.strip()
    assert env.repo.git("show", "origin/main:README.md") == (
        "Branch greeting\n\nKeep this paragraph.\n\nOther closing")
    if sys.platform == "win32" and "Forge could not fully remove its worktree at " in done.stdout:
        # Windows keeps a folder a waiting process is in; the merge still finishes and says so.
        assert f"Merged {item}. Forge could not fully remove its worktree at " in done.stdout
    else:
        # The release launcher recreates only the empty folder, never a checkout.
        assert where.is_dir()
        assert not list(where.iterdir())
