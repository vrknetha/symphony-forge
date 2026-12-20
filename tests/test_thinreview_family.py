"""Family selection at close/read and compatibility of shipped guidance and records."""
import shutil
import tomllib

import pytest

from test_close import CLEAN, ROOT, env  # noqa: F401
from test_close_waits_for_review_loop_choice import stopped
from test_codex_worker import sdk_data  # noqa: F401
from test_readloop_rounds import _no_codex, _setup
from test_setup import _fresh_client
from test_story import worktree

STORY = "FORGE-THINREVIEW-1"
pytestmark = pytest.mark.platform


@pytest.mark.parametrize("case", ["claude-task", "claude-fix", "antigravity-fix", "codex-fix",
                                  "missing", "explicit", "read-repair", "read-explicit", "read-missing"])
def test_5_review_and_first_read_select_the_family(repo, monkeypatch, tmp_path, request, case):
    if case.startswith("read-"):
        _read_family(repo, monkeypatch, tmp_path, request.getfixturevalue("sdk_data"), case.removeprefix("read-"))
    else:
        _review_family(request.getfixturevalue("env"), monkeypatch, tmp_path, case)


def _review_family(env, monkeypatch, tmp_path, case):
    # Close must route the external review, or refuse before calling it. The old
    # Claude-only close test covers a single tool, not mixed-tool selection.
    repo = env.repo
    config = (repo.path / "forge.toml").read_text("utf-8") + '\ntools = "both"\n'
    if case == "explicit":
        config += 'reviews = "claude"\n'
    config += '[models.review]\nmodel = "gpt-6.1-terra"\neffort = "max"\n'
    env.commit(repo.path, "forge.toml", config)
    repo.git("push", "-q", "origin", "main")
    worker = case.removesuffix("-fix") if case.endswith("-fix") else "claude"
    if case == "claude-task":
        item, _ = env.start("SHOP/T1", "task/SHOP-T1", ".factory/stories/SHOP/tasks/T1.json",
                            {"worker": worker}, {"app.py": "print('saved')\n"})
    else:
        item, _ = env.start_fix(worker=worker)
    env.open_pr("Change the greeting")
    if case == "missing":
        monkeypatch.setenv("CODEX_BIN", str(tmp_path / "uninstalled-codex"))
        monkeypatch.setenv("AGY_BIN", str(tmp_path / "uninstalled-agy"))
    closed = env.close(item)
    if case in ("missing", "explicit"):
        assert closed.returncode == 1, closed.stdout + closed.stderr
        expected = ("Codex, which isn't installed" if case == "missing" else
                    "Forge will not let Claude Code review it.")
        assert expected in closed.stderr
        assert ("forge doctor --fix" if case == "missing" else
                f"forge close {item} --reviewer <family>") in closed.stderr
        assert env.review_calls() == []
    else:
        assert closed.returncode == 0, closed.stdout + closed.stderr
        [call] = env.review_calls()
        args = call["args"]
        assert args[args.index("--engine") + 1] == "codex"
        assert args[args.index("--model") + 1] == "codex=gpt-6.1-terra"
        assert args[args.index("--thinking") + 1] == "codex=max"


def _read_family(repo, monkeypatch, tmp_path, sdk_data, case):
    # The existing continuation walk owns session mechanics. This checks first
    # read admission and the family called at the external command boundary.
    reader = _setup(repo, monkeypatch, tmp_path, sdk_data, "codex")
    if case == "repair":
        reader.ok("1. Saving needs sign-in first.\n")
        reader.dispose("Saving needs sign-in first.", "cut")
        reader.ok()
        assert reader.calls() == 2
        assert not (repo.bin / "claude-calls.jsonl").exists()
        return
    if case == "explicit":
        reader.coordinate("codex")
        # A conflict stops the read only when tools excludes every independent reader.
        (repo.path / "forge.local.toml").write_text('reviews = "codex"\ntools = "codex"\n', encoding="utf-8")
    else:
        _no_codex(monkeypatch, tmp_path)
    refused = repo.forge("read", "SHOP")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    expected = ("Codex wrote this plan" if case == "explicit" else
                "Codex SDK, which isn't installed")
    assert expected in refused.stderr
    assert ('tools = "codex"' if case == "explicit" else "forge doctor --fix") in refused.stderr
    assert reader.calls() == 0
    assert not (repo.bin / "claude-calls.jsonl").exists()


@pytest.mark.parametrize("client_age", ["new", "earlier-adopted"])
def test_6_clients_get_the_rules_and_keep_old_choices(repo, gh, tmp_path, request, client_age):
    if client_age == "earlier-adopted":
        _earlier_adopted(request.getfixturevalue("env"), tmp_path)
        return
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    settings = tomllib.loads((client / "forge.toml").read_text("utf-8"))
    assert settings["models"]["review"]["codex"] == {"model": "gpt-6.3-astra", "effort": "high"}
    for host in (".claude", ".codex"):
        guide = " ".join((client / host / "skills/forge/SKILL.md").read_text("utf-8").split())
        assert "open story notes become checks the builders must prove" in guide
        closing = (client / host / "skills/forge/close-reference.md").read_text("utf-8")
        assert "A fix gets one full code review and a story part gets up to two." in closing
        assert "until Claude passes the recorded cases" in guide


def _earlier_adopted(env, tmp_path):
    repo = env.repo
    item, task = stopped(env)
    story = worktree(repo, "story/SHOP")
    digest = repo.git("hash-object", "plans/SHOP.md", cwd=story)
    notes = (
        f"---\nreader: claude (opus)\nread_hash: {digest}\nround: 2\npassed: no\nloop_choice:\n---\n"
        "\n## Round 1\n\n1. An export might omit a basket.\n"
        "   Gain 4, Work 1, Harm 3\n   Disposition: keep - The owner accepts the risk\n"
        "\n## Round 2\n\n2. A printed basket takes an extra page.\n   Gain 4, Work 1, Harm 3\n"
    )
    env.commit(story, "plans/SHOP.read.md", notes)
    calls = len(env.review_calls())

    repo.git("switch", "-qc", "fix/upgrade")
    shutil.copytree(ROOT / "tests/fixtures/adopted-v1.2.2/client", repo.path, dirs_exist_ok=True)
    config = (repo.path / "forge.toml").read_text("utf-8")
    models = tomllib.loads(config)["models"]["review"]
    no_hooks = f"core.hooksPath={tmp_path / 'no-hooks'}"
    repo.git("add", "-A")
    repo.git("-c", no_hooks, "commit", "-qm", "Adopt the earlier release")
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", config.replace('version = "v1.2.2"', f'version = "{version}"'))
    synced = repo.forge("sync")
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert tomllib.loads((repo.path / "forge.toml").read_text("utf-8"))["models"]["review"] == models
    repo.git("add", "-A")
    repo.git("-c", no_hooks, "commit", "-qm", "Move to this release")
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--ff-only", "fix/upgrade")
    repo.git("-c", no_hooks, "push", "-q", "origin", "main")

    read = repo.forge("read", "SHOP", cwd=story)
    assert read.returncode == 0, read.stdout + read.stderr
    assert "The cold read has no blocking notes." in read.stdout
    _, header, findings = (story / "plans/SHOP.read.md").read_text("utf-8").split("---\n", 2)
    assert "loop_choice:" in header.splitlines()
    assert findings == notes.split("---\n", 2)[2]
    closed = env.close(item)
    assert closed.returncode == 1, closed.stdout + closed.stderr
    assert "One more round, split or accept?" in closed.stderr
    assert "--resolve <more|split|accept>" in closed.stderr
    assert len(env.review_calls()) == calls
    resolved = env.close(item, "--resolve", "more", "--reason", "The owner wants the defect fixed")
    assert resolved.returncode == 0, resolved.stdout + resolved.stderr
    env.commit(task, "src/a.py", "pass  # the defect is fixed\n")
    env.reviews(CLEAN)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert len(env.review_calls()) == calls + 1
    prompt = env.prompt()
    assert "An export might omit a basket." in prompt
    assert "Disposition: keep - The owner accepts the risk" in prompt
    assert "## Checks the plan owes\n- none" in prompt
