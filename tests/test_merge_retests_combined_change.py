"""A clean Git merge must pass the client's tests before it can land."""
import json
import sys

import pytest

from conftest import _install
from test_close import env  # noqa: F401
from test_merge_refreshes_behind_base import _client, _github_moves_default

STORY = "FIX-MERGE-RETESTS-COMBINED-CHANGE"


# Audit: real merge admission owns this regression. Existing behind-base tests
# only exercise GitHub refusals, not incompatible changes that Git merges cleanly.
# Real client pytest assertions decide the result; only GitHub is faked.
# Round two audit: preserve committed-tree test evidence and refuse a changed
# base after tests or CI. Dirty edits can mask a broken committed combination;
# another merge can invalidate a green retest. Existing cases have neither.
# Extend this command boundary with real edits and remote commits, without seams.
# Review transport audit: separate hunks of one reviewed file change its blob.
# Existing green cases touch separate files and stub the review status as green.
# Run the real PR check at GitHub's check boundary; reuse the command cases and
# assert no extra model review. No production seam or second test owner is needed.
# Audit: every base move needs a fresh head after local combined tests.
# The old test required no wait for changes in separate files. Extend this
# command test with head/check observations at GitHub's edge, without new seams.
@pytest.mark.parametrize("previous,case,fast", [(False, "red", True), (False, "green", False), (False, "dirty-unstaged", True), (False, "dirty-staged", True), (False, "dirty-untracked", True), (False, "late-test", True), (False, "no-wait", True), (False, "review", True), (False, "proof-history", True)], ids=["new-red", "fallback-green", "dirty-unstaged", "dirty-staged", "dirty-untracked", "late-test", "no-wait", "review-new", "proof-history"])
def test_1_merge_retests_combined_change_and_names_failures(env, tmp_path, previous, case, fast):
    _client(env, tmp_path, previous, fast_test=False)
    env.repo.git("fetch", "-q", "origin", "main")
    _, setup = env.start("test-setup", "fix/test-setup", ".factory/fixes/test-setup.json",
                         {"kind": "fix", "why": "Add client tests",
                          "done_when": "The client checks its combined limits"}, {})
    log = tmp_path / "combined-tests.jsonl"
    other = tmp_path / "other-change"
    advance = (
        "import pathlib, subprocess\n"
        f"other = pathlib.Path({json.dumps(other.as_posix())})\n"
        "(other / 'right.txt').write_bytes(b'1\\n')\n"
        "subprocess.run(['git', 'add', 'right.txt'], cwd=other, check=True)\n"
        "subprocess.run(['git', 'commit', '-qm', 'Another change lands'], cwd=other, check=True)\n"
        "subprocess.run(['git', 'push', '-q', 'origin', 'main'], cwd=other, check=True)\n")
    advance_once = (
        f"if len(pathlib.Path({json.dumps(log.as_posix())}).read_text(encoding='utf-8').splitlines()) == 1:\n"
        + "".join(f"    {line}" for line in advance.splitlines(keepends=True))
        if case == "late-test" else "")
    command = f'"{sys.executable}" verify.py'
    config = (setup / "forge.toml").read_text("utf-8").replace(
        'test = "python verify.py"', 'test = ' + json.dumps(command))
    # A review-only CI check cannot run app tests. This retains the local
    # fallback contract; app-test CI routing is owned by test_merge_uses_ci_tests.
    config = config.replace('checks = ["tests", "forge-pr-check"]',
                            'checks = ["forge-pr-check"]')
    if case == "proof-history":
        config = config.replace('test_place = "ci"', 'test_place = "local"')
    if fast:
        config = 'fast_test = ' + json.dumps(command + ' {base}') + '\n' + config
    env.commit(setup, "forge.toml", config)
    env.commit(setup, "verify.py", (
        "import json, os, pathlib, subprocess, sys\n"
        "head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()\n"
        "base = sys.argv[1] if len(sys.argv) > 1 else subprocess.check_output(\n"
        "    ['git', 'merge-base', 'HEAD', 'origin/main'], text=True).strip()\n"
        f"with pathlib.Path({json.dumps(log.as_posix())}).open('a', encoding='utf-8') as out:\n"
        "    out.write(json.dumps([head, base, os.environ['FORGE_TEST_LANE']]) + '\\n')\n"
        "status = subprocess.call([sys.executable, '-m', 'pytest', 'tests', '-q'])\n"
        + advance_once + "sys.exit(status)\n"))
    env.commit(setup, "left.txt", "0\n")
    env.commit(setup, "right.txt", "0\n")
    if case == "review":
        env.commit(setup, "app.py", "print('original')\n\n\nLIMIT = 0\n")
    env.commit(setup, "tests/test_limits.py", (
        "from pathlib import Path\n"
        "def test_combined_limit():\n"
        "    assert int(Path('left.txt').read_text()) + int(Path('right.txt').read_text()) <= 1\n"))
    env.repo.git("merge", "-q", "--ff-only", "fix/test-setup")
    remote = env.repo.git("remote", "get-url", "origin")
    env.repo.git("fetch", "-q", str(env.repo.path), "main:main", cwd=remote)
    env.repo.git("fetch", "-q", "origin", "main")
    app = "print('hello')\n" + ("\n\nLIMIT = 0\n" if case == "review" else "")
    item, where = env.start_fix({"left.txt": "1\n", "app.py": app})
    if case == "proof-history":
        # The existing merge cases have synthetic check entries. This case needs
        # the fix's real pytest proof after the retest base becomes its old head.
        env.repo.git("commit", "--allow-empty", "-qm", "Name the combined-limit test",
                     "-m", "Proof list:\n- Done when: tests/test_limits.py::test_combined_limit (reuse)",
                     cwd=where)
    env.open_pr("")
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    reviews = len(env.review_calls())
    original = env.repo.git("rev-parse", "HEAD", cwd=where)
    if case == "proof-history":
        assert len(log.read_text("utf-8").splitlines()) == 1
        log.unlink()
    else:
        assert not log.exists()  # CI owns close; merge must explicitly enter the test lane.
    env.repo.git("clone", "-q", remote, str(other))
    if case == "review":
        env.commit(other, "app.py", "print('original')\n\n\nLIMIT = 1\n")
    else:
        env.commit(other, "right.txt" if case == "red" or case.startswith("dirty") else "other.txt", "1\n",
                   "Another task\n\nProof list:\n- 1: check: The incoming value is present."
                   if case == "proof-history" else "Another change lands")
    env.repo.git("push", "-q", "origin", "main", cwd=other)
    advanced = env.repo.git("rev-parse", "main", cwd=remote)
    _github_moves_default(env, False, "CLEAN")
    # GitHub allows an older head when the up-to-date branch rule is off.
    stub = (env.repo.bin / "gh").read_text("utf-8")
    stub = stub.replace('    subprocess.run(["git", "merge-base", "--is-ancestor", marker.read_text(), "FETCH_HEAD"],\n'
                        '                   cwd=checkout, check=True)\n', '')
    _install(env.repo.bin, "gh", stub)
    (env.repo.bin / "default-moved").write_text(advanced, encoding="utf-8")
    if case == "review":
        stub = (env.repo.bin / "gh").read_text("utf-8")
        gate = (
            "args = sys.argv[1:]\n"
            "if args[:2] == ['pr', 'merge']:\n"
            f"    top = {env.repo.path.as_posix()!r}\n"
            "    base = subprocess.check_output(['git', 'rev-parse', 'origin/main'], cwd=top, text=True).strip()\n"
            "    head = subprocess.check_output(['git', 'ls-remote', 'origin', 'refs/heads/fix/tidy-readme'], cwd=top, text=True).split()[0]\n"
            f"    checked = subprocess.run([sys.executable, {(env.repo.bin / 'forge').as_posix()!r}, 'hook', 'pr-check',\n"
            "        '--base', base, '--head', head, '--branch', 'fix/tidy-readme'],\n"
            "        cwd=top, capture_output=True, text=True)\n"
            "    (here / 'pr-gate.log').write_text(checked.stdout + checked.stderr, encoding='utf-8')\n"
            "    if checked.returncode:\n"
            "        sys.stderr.write(checked.stderr)\n"
            "        sys.exit(checked.returncode)\n")
        _install(env.repo.bin, "gh", stub.replace("args = sys.argv[1:]", gate, 1))
    if case == "no-wait":
        stub = (env.repo.bin / "gh").read_text("utf-8")
        _install(env.repo.bin, "gh", stub.replace("args = sys.argv[1:]", (
            "args = sys.argv[1:]\n"
            "if args[-1].endswith('/check-runs?per_page=100'):\n"
            "    (here / 'ci-polled').write_text('CI is still queued', encoding='utf-8')\n"
            "    sys.stderr.write('CI is still queued\\n')\n"
            "    sys.exit(1)"), 1))
    # These cases allow older heads. Make the rule explicit because Forge
    # requires an update when GitHub's up-to-date policy cannot be read.
    env.gh.respond("api", "repos/{owner}/{repo}/rules/branches/main", stdout=json.dumps([
        {"type": "required_status_checks",
         "parameters": {"strict_required_status_checks_policy": False}}
    ]))
    if case.startswith("dirty"):
        dirty = where / ("local notes.txt" if case == "dirty-untracked" else "left.txt")
        dirty.write_bytes(b"0\n")
        if case == "dirty-staged":
            env.repo.git("add", "left.txt", cwd=where)
        before = env.repo.git("rev-parse", "HEAD", cwd=where)

    original_check_runs_path = f"repos/{{owner}}/{{repo}}/commits/{original}/check-runs?per_page=100"
    original_status_path = f"repos/{{owner}}/{{repo}}/commits/{original}/status?per_page=100"
    before_original_check_runs = len(env.gh_calls("api", path=original_check_runs_path))
    before_original_status = len(env.gh_calls("api", path=original_status_path))
    merged = env.repo.forge("merge", item)

    if case.startswith("dirty"):
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "The worktree has uncommitted changes:\n" in merged.stderr
        assert dirty.name in merged.stderr
        assert f"Next: commit or set aside these changes, then forge merge {item}" in merged.stderr
        assert not log.exists()
        assert not env.gh_calls("pr", "merge")
        assert env.repo.git("rev-parse", "HEAD", cwd=where) == before
        assert dirty.read_bytes() == b"0\n"
        return
    assert log.exists(), merged.stdout + merged.stderr
    assert "main moved; Forge will merge it into this branch and run the related tests." in merged.stdout
    tested = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    assert tested
    head, base, lane = tested[0]
    # Configured selection excludes PR files already checked by CI. A full
    # command without {base} still discovers its own merge base as before.
    assert base == (original if fast else advanced) and lane
    assert all(row[2] for row in tested)
    if case == "late-test":
        assert len(tested) == 2
        assert len({row[0] for row in tested}) == 2
        assert [row[1] for row in tested] == [original, tested[0][0]]
    else:
        assert all(row[0] == head and row[1] == base for row in tested)
    for test_head, test_base, _ in tested:
        env.repo.git("merge-base", "--is-ancestor", test_base, test_head)
    env.repo.git("merge-base", "--is-ancestor", advanced, tested[-1][0])
    if case in ("red", "late-test"):
        assert merged.returncode != 0
        assert "The combined change failed its tests.\n" in merged.stderr
        assert "tests/test_limits.py::test_combined_limit" in merged.stdout + merged.stderr
        assert f"Next: forge work {item}" in merged.stderr
        assert not env.gh_calls("pr", "merge")
        published = env.repo.git("ls-remote", "origin", "refs/heads/fix/tidy-readme").split()[0]
        if case == "red":
            assert published == original
        else:
            env.repo.git("merge-base", "--is-ancestor", head, published)
            assert published != tested[-1][0]
    elif case == "no-wait":
        assert merged.returncode != 0, merged.stdout + merged.stderr
        assert "CI is still queued" in merged.stderr
        assert (env.repo.bin / "ci-polled").exists()
        assert not env.gh_calls("pr", "merge")
    else:
        assert merged.returncode == 0, merged.stdout + merged.stderr
        attempts = env.gh_calls("pr", "merge")
        assert len(attempts) == 1
        published = attempts[0][attempts[0].index("--match-head-commit") + 1]
        if case == "review":
            assert published != original
            check_runs_path = f"repos/{{owner}}/{{repo}}/commits/{published}/check-runs?per_page=100"
            assert ["api", "--paginate", "--jq", ".check_runs[]", check_runs_path
                    ] in env.gh_calls("api", path=check_runs_path)
            # A records-only commit carries the review over the tested merge.
            assert set(env.repo.git("diff", "--name-only", head, published).splitlines()) <= {
                ".factory/fixes/tidy-readme.json"}
            assert "forge-pr-check passed for fix/tidy-readme." in (env.repo.bin / "pr-gate.log").read_text("utf-8")
            assert len(env.review_calls()) == reviews
        else:
            assert published != original
            env.repo.git("merge-base", "--is-ancestor", advanced, published)
            assert len(env.gh_calls("api", path=original_check_runs_path)) == before_original_check_runs
            assert len(env.gh_calls("api", path=original_status_path)) == before_original_status
