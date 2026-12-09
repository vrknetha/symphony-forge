"""Each item can keep its own eligible reviewer."""
import pytest

from test_close import env  # noqa: F401
from test_worker import install_claude

STORY = "FORGE-ITEMREVIEW-1"
pytestmark = pytest.mark.platform


def test_1_two_items_close_with_their_own_reviewers(env):
    repo = env.repo
    install_claude(repo)
    config = 'tools = "both"\n' + (repo.path / "forge.toml").read_text("utf-8")
    env.commit(repo.path, "forge.toml", config)
    repo.git("push", "-q", "origin", "main")
    repo.write("forge.local.toml", 'reviews = "claude"\n')
    settings = [repo.path / name for name in ("forge.toml", "forge.local.toml")]
    original = [path.read_bytes() for path in settings]
    task, folder = env.start("SHOP/T1", "task/SHOP-T1", ".factory/stories/SHOP/tasks/T1.json",
                             {"worker": "claude"}, {"app.py": "print('saved')\n"})
    fix, _ = env.start_fix(worker="codex")
    env.open_pr("The change is ready for review")

    def ready(item, *args):
        closed = env.close(item, *args)
        assert closed.returncode == 0, closed.stdout + closed.stderr
        assert f"Ready: {item}" in closed.stdout

    def families():
        return [args[args.index("--engine") + 1] for args in
                (call["args"] for call in env.review_calls())]

    ready(task, "--reviewer", "codex")
    ready(fix, "--reviewer", "claude")
    assert families() == ["codex", "claude"]

    refused = env.close(task, "--reviewer", "claude")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "Claude Code built" in refused.stderr
    assert f"forge close {task} --reviewer" in refused.stderr
    assert families() == ["codex", "claude"]

    for extra in (("--show",), ("--no-review",), ("--resolve", "more")):
        refused = env.close(task, "--reviewer", "codex", *extra)
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert "--reviewer cannot be used" in refused.stderr
    assert families() == ["codex", "claude"]

    env.commit(folder, "app.py", "print('basket saved')\n")
    ready(task)
    assert families() == ["codex", "claude", "codex"]
    assert [path.read_bytes() for path in settings] == original
