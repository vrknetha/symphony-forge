"""Close keeps clean review decisions across an unchanged branch diff.

Open findings require another review when reviewed files change. Dismissals follow the finding.

The real close command owns review reuse and dismissals; only Autoreview and GitHub are faked.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FORGE_SHIM, ROOT
from test_close import CLEAN, GREEN, STORY_DOC, blocked, body, env, finding, with_legacy_autoreview  # noqa: F401
from test_setup import _fresh_client
from test_story import DESIGN_IMAGE

STORY = "after-forge-close-merges-the-latest-defa"


def legacy_forge_source(tmp_path: Path) -> Path:
    """Copy the current CLI with the earlier close/check/review implementation."""
    source = tmp_path / "base-src"
    shutil.copytree(ROOT / "src/forge", source / "forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    fixture = ROOT / "tests/fixtures/pr-check-before-branch-diff"
    for name in ("close.py", "checks.py", "review.py", "prcheck.py"):
        shutil.copy(fixture / name, source / "forge" / name)
        stem = name[:-3]
        (source / "forge/workflows" / name).write_text(
            f"import sys\nfrom forge import {stem}\nsys.modules[__name__] = {stem}\n",
            encoding="utf-8",
        )
    shutil.copy(fixture / "templates/review.md", source / "forge/templates/review.md")
    # The fixture's older close parser has no --reviewer or --resolve. Keep the copied current
    # launcher compatible with that parser while retaining the actual older checker modules.
    cli = source / "forge/cli.py"
    current = cli.read_text(encoding="utf-8")
    cli.write_text(
        current.replace("args.reviewer", 'getattr(args, "reviewer", None)')
        .replace("args.resolve", 'getattr(args, "resolve", None)'),
        encoding="utf-8",
    )
    return source


def client(env, previous):
    if previous:
        shutil.copytree(Path(__file__).parent / "fixtures/adopted-v1.2.2/client",
                        env.repo.path, dirs_exist_ok=True)
        env.repo.git("switch", "-q", "-c", "fix/upgrade-client")
        env.repo.git("add", "-A")
        env.repo.git("commit", "-q", "-m", "Adopted on the previous release")
        version = env.repo.forge("--version").stdout.split()[-1]
        config = (env.repo.path / "forge.toml").read_text()
        env.repo.write("forge.toml", config.replace('"v1.2.2"', f'"{version}"'))
        env.repo.write(".factory/fixes/upgrade-client.json",
                       '{"kind":"fix","branch":"fix/upgrade-client","status":"working"}')
        synced = env.repo.forge("sync")
        assert synced.returncode == 0, synced.stderr
        env.repo.git("add", "-A")
        env.repo.git("commit", "-q", "-m", "Upgrade the adopted client")
        env.repo.git("switch", "-q", "main")
        env.repo.git("merge", "-q", "--ff-only", "fix/upgrade-client")
        # Seed the fixture remote without asking an installed client hook to push main.
        remote = env.repo.git("remote", "get-url", "origin")
        env.repo.git("fetch", "-q", str(env.repo.path), "main:main", cwd=Path(remote))
    else:
        folder, initialized = _fresh_client(env.repo, env.gh, env.tmp)
        assert initialized.returncode == 0, initialized.stderr
        env.repo.path = folder
    # A separate clone represents other work landing on main; its git hooks are local, as usual.
    writer = env.tmp / "main-writer"
    env.repo.git("clone", "-q", env.repo.git("remote", "get-url", "origin"), str(writer))
    env.repo.path = writer
    if not (writer / "plans/SHOP.md").exists():
        # The current plan names this committed design; earlier-adopted plans keep theirs.
        env.commit(writer, "docs/design/baskets/screen.svg", DESIGN_IMAGE)
        env.commit(writer, "plans/SHOP.md", STORY_DOC)
        env.repo.git("push", "-q", "origin", "main")
    # Init's generic GitHub API response must not mask the check responses.
    env.checks(GREEN)


@pytest.mark.parametrize("previous", [False], ids=["new"])
@pytest.mark.parametrize("dismiss_before_merge", [False, True], ids=["same-command", "saved"])
def test_1_close_keeps_review_and_dismissals_when_main_moves(env, previous, dismiss_before_merge):
    client(env, previous)
    env.use_local_tests()
    env.commit(env.repo.path, "NEWS.md", "Old news\n")
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_task()
    env.reviews(blocked(finding("P1", "Greeting is missing", "NEWS.md")))
    first = env.close(item)
    assert first.returncode == 1, first.stderr
    env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)
    dismissal = ("--dismiss", "1", "--because", "app.py:1 the greeting is here")
    if dismiss_before_merge:
        dismissed = env.close(item, *dismissal)
        assert dismissed.returncode == 0, dismissed.stderr
    before = env.repo.git("diff", "--raw", "--no-abbrev", "-z", "origin/main...HEAD",
                          "--", "app.py", cwd=where)
    # Changing display preferences cannot change what the branch itself changed.
    env.repo.git("config", "diff.noprefix", "true", cwd=where)
    moved = env.commit(env.repo.path, "NEWS.md", "New news\n")
    env.repo.git("push", "-q", "origin", "main")
    # Review invalidation still applies when GitHub requires main to be brought in. A clean
    # unrelated main move alone no longer changes a cited file on this branch.
    env.gh.respond("pr", "list", "--head", stdout='[{"number":7,"state":"OPEN",'
                   '"body":"","isDraft":false,"mergeStateStatus":"BEHIND"}]')
    closed = env.close(item, *(() if dismiss_before_merge else dismissal))
    # The old contract refused a pending dismissal after main changed a reviewed file.
    # Close now reviews again and applies that dismissal to the matching finding.
    assert closed.returncode == 0, closed.stdout + closed.stderr
    env.repo.git("merge-base", "--is-ancestor", moved, "HEAD", cwd=where)
    assert env.repo.git("diff", "--raw", "--no-abbrev", "-z", "origin/main...HEAD",
                        "--", "app.py", cwd=where) == before
    reviews = 1 if dismiss_before_merge else 2
    assert len(env.review_calls()) == reviews
    assert "dismissed because app.py:1 the greeting is here" in body(env.gh_calls("pr", "edit")[-1])
    # The persisted decision must also survive another close after the merge.
    again = env.close(item)
    assert again.returncode == 0, again.stderr
    assert len(env.review_calls()) == reviews


def test_2_close_keeps_review_when_main_absorbs_a_reviewed_change(env):
    base = "old\n" + "pass\n" * 20 + "tail\n"
    env.commit(env.repo.path, "app.py", base)
    env.repo.git("push", "-q", "origin", "main")
    changed = base.replace("old", "new").replace("tail", "branch")
    item, where = env.start_fix(changes={"app.py": changed})
    env.reviews(CLEAN)
    assert env.close(item).returncode == 0
    before = env.repo.git("diff", "origin/main...HEAD", "--", "app.py", cwd=where)
    # Main absorbs a reviewed change. The old contract reviewed the smaller diff again;
    # the new contract keeps the review after every clean merge.
    env.commit(env.repo.path, "app.py", base.replace("old", "new"))
    env.repo.git("push", "-q", "origin", "main")
    env.gh.respond("pr", "list", "--head", stdout='[{"number":7,"state":"OPEN",'
                   '"body":"","isDraft":false,"mergeStateStatus":"BEHIND"}]')
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert (where / "app.py").read_text() == changed
    assert env.repo.git("diff", "origin/main...HEAD", "--", "app.py", cwd=where) != before
    assert len(env.review_calls()) == 1


@pytest.mark.parametrize("review_before_fix", [False, True], ids=["new-review", "existing-review"])
def test_3_default_branch_checker_accepts_new_and_reused_reviews(env, review_before_fix):
    # CI installs Forge from the PR base. Pin its actual checker and fingerprint owner, so the
    # current close command cannot silently change the required check's record contract.
    source = legacy_forge_source(env.tmp)
    # This earlier close commits the shared list, so it also needs its earlier writer.
    shutil.copy(ROOT / "tests/fixtures/spotted-before-per-change.txt", source / "forge/spotted.py")
    command = env.tmp / "base-forge"
    launcher = FORGE_SHIM.format(python=sys.executable, src=str(source))
    command.write_text(with_legacy_autoreview(launcher, source), encoding="utf-8")

    def base_forge(*args):
        return subprocess.run([sys.executable, str(command), *args], cwd=env.repo.path,
                              input="", capture_output=True, text=True, timeout=60)

    close = (lambda item, *args: base_forge("close", item, *args)) if review_before_fix else env.close
    env.commit(env.repo.path, "NEWS.md", "Old news\n")
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_task()
    env.reviews(blocked(finding("P1", "Greeting is missing", "NEWS.md")))
    assert close(item).returncode == 1
    dismissed = close(item, "--dismiss", "1", "--because", "app.py:1 the greeting is here")
    assert dismissed.returncode == 0, dismissed.stderr
    for after_merge in (False, True):
        if after_merge:
            env.commit(env.repo.path, "NEWS.md", "New news\n")
            env.repo.git("push", "-q", "origin", "main")
            closed = env.close(item)
            assert closed.returncode == 0, closed.stderr
            assert len(env.review_calls()) == 1
        checked = base_forge(
             "hook", "pr-check", "--base",
             env.repo.git("rev-parse", "HEAD"), "--head",
             env.repo.git("rev-parse", "HEAD", cwd=where), "--branch", "task/SHOP-T1")
        assert checked.returncode == 0, checked.stdout + checked.stderr
        assert "forge-pr-check passed for task/SHOP-T1." in checked.stdout


def test_4_diff_order_preferences_do_not_invalidate_same_command_dismissals(env):
    env.use_local_tests()
    item, where = env.start_task(changes={"app.py": "print('hello')\n", "other.py": "pass\n"})
    env.reviews(blocked(finding("P1", "Greeting is missing")))
    assert env.close(item).returncode == 1
    env.open_pr(body(env.gh_calls("pr", "create")[-1]), draft=True)
    order = env.tmp / "diff-order"
    order.write_text("other.py\napp.py\n", encoding="utf-8")
    env.repo.git("config", "diff.orderFile", str(order), cwd=where)
    moved = env.commit(env.repo.path, "NEWS.md", "New news\n")
    env.repo.git("push", "-q", "origin", "main")
    closed = env.close(item, "--dismiss", "1", "--because", "app.py:1 the greeting is here")
    assert closed.returncode == 0, closed.stdout + closed.stderr
    # Unlike the old unconditional refresh, an unrelated main move stays outside this branch.
    assert env.repo.git("merge-base", moved, "HEAD", cwd=where) != moved
    assert len(env.review_calls()) == 1
    assert "dismissed because app.py:1 the greeting is here" in body(env.gh_calls("pr", "edit")[-1])
