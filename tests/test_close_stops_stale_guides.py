"""Close catches worker guide edits before review or publication."""
import shutil
import sys

import pytest

from conftest import ROOT, FORGE_SHIM
from test_close import env  # noqa: F401
from test_ci_waits_for_busy_runners import _client

STORY = "sync-before-close"


@pytest.mark.parametrize("history", ["source", "pre-move-source", "new"])
def test_1_close_stops_stale_branch_guides(env, history):
    # Audit: a worker forgets sync after a template edit. Sync delivery and merge
    # coverage do not close worker template edits. Real commands need no new seam.
    repo = env.repo
    if history == "new":
        # Init or a text fixture from the earlier release supplies the client.
        # With no Forge source in the client, close must use the installed package.
        _client(env, history, "ubuntu-latest")
        expected = (repo.path / ".codex/skills/forge/SKILL.md").read_text("utf-8")
        item, where = env.start_fix()
        env.commit(where, ".codex/skills/forge/SKILL.md", "An earlier guide.\n")
    else:
        item, where, expected = _source(env, pre_move=history == "pre-move-source")

    closed = env.close(item)  # The coordinator stays in the main checkout.

    assert closed.returncode == 1, closed.stdout + closed.stderr
    sync_cmd = "uv run --frozen forge sync" if history != "new" else "forge sync"
    assert closed.stderr.endswith(
        f"Next: in {where.as_posix()}, run {sync_cmd}, then commit the generated guides and run close again.\n")
    assert not env.review_calls()
    assert not env.gh_calls("pr", "checks")
    synced = repo.forge("sync", cwd=where)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    for host in (".claude", ".codex"):
        assert (where / host / "skills/forge/SKILL.md").read_text("utf-8") == expected


@pytest.mark.parametrize("history", ["new"])
def test_2_close_keeps_unrelated_work_moving_with_inherited_guides(env, history):
    # Audit: inherited drift must not block unrelated work. The positive cases
    # above change guides or their source on the branch; this case changes neither.
    # Real close owns the decision, with the existing client setup and no new seam.
    _client(env, history, "ubuntu-latest")
    guide = ".codex/skills/forge/SKILL.md"
    env.commit(env.repo.path, guide, "An inherited guide.\n")
    env.repo.git("push", "-q", "origin", "main")
    item, where = env.start_fix()

    closed = env.close(item)

    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
    assert len(env.review_calls()) == 1
    assert (where / guide).read_text("utf-8") == "An inherited guide.\n"


def _make_pre_move_source(repo):
    """Simulate a source checkout created before sync and setup modules moved to workflows/."""
    for name in ("sync", "app_baseline", "githooks", "init", "quicktest", "upgrade"):
        moved = repo.path / f"src/forge/workflows/{name}.py"
        text = moved.read_text(encoding="utf-8")
        text = (text.replace("from forge.workflows import githooks, pins, quicktest, sync",
                             "from forge import githooks, quicktest, sync\nfrom forge.workflows import pins")
                    .replace("from forge.workflows import pins, quicktest",
                             "from forge import quicktest\nfrom forge.workflows import pins")
                    .replace("from forge.workflows.quicktest import",
                             "from forge.quicktest import")
                    .replace("from forge.workflows import sync",
                             "from forge import sync"))
        (repo.path / f"src/forge/{name}.py").write_text(text, encoding="utf-8")
        moved.unlink()
    plan_scope = repo.path / "src/forge/workflows/plan_scope.py"
    plan_scope.write_text(
        plan_scope.read_text(encoding="utf-8").replace(
            "from forge.workflows import githooks, plan_records",
            "from forge import githooks\nfrom forge.workflows import plan_records",
        ),
        encoding="utf-8",
    )


def _source(env, *, pre_move=False):
    repo = env.repo
    repo.git("checkout", "-q", "-b", "fix/setup-guides")
    shutil.copytree(ROOT / "src/forge", repo.path / "src/forge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    if pre_move:
        _make_pre_move_source(repo)
    repo.write("forge.toml", (repo.path / "forge.toml").read_text("utf-8") + 'repo = "forge-source"\n')
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    hooks = env.tmp / "fixture-hooks"
    hooks.mkdir()
    repo.git("config", "core.hooksPath", hooks.as_posix())
    repo.git("add", "-A")
    repo.git("commit", "-q", "-m", "Keep generated guides")
    repo.git("checkout", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/setup-guides")
    repo.git("push", "-q", "origin", "main")
    rel = "src/forge/templates/skill.md"
    template = (repo.path / rel).read_text("utf-8")
    expected = template + "\nWorker guide instruction.\n"
    # The synced guide is the template plus the release's open known issues.
    guide = (repo.path / ".codex/skills/forge/SKILL.md").read_text("utf-8")
    item, where = env.start_fix({rel: expected, ".codex/skills/forge/SKILL.md": "An earlier guide.\n"})
    if not pre_move:
        (repo.bin / "forge").write_text(
            FORGE_SHIM.format(python=sys.executable, src=str(where / "src")), encoding="utf-8")
    return item, where, guide
