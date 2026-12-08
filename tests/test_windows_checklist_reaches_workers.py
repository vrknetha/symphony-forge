"""New clients receive Windows guidance without new settings."""

import pytest

from test_setup import _fresh_client
from test_worker import calls, install_claude

pytestmark = pytest.mark.platform

STORY = "workers-build-on-macos-or-linux-so-windo"


@pytest.mark.parametrize("setup", ["new"], ids=["new"])
def test_1_sync_and_worker_brief_carry_the_windows_checklist(repo, gh, tmp_path, monkeypatch, setup):
    # This guards delivery of the checklist, not whether a model follows it. The only fake
    # is Claude at its process boundary; Forge generates and sends the actual brief.
    log = install_claude(repo)
    client, made = _fresh_client(repo, gh, tmp_path)
    assert made.returncode == 0, made.stdout + made.stderr
    made = repo.forge("fix", "start", "Check Windows guidance", "--done",
                      "Workers receive the Windows checklist", "--kind", "mechanical", cwd=client)
    client = tmp_path / "client-fix-check-windows-guidance"
    item = "check-windows-guidance"
    assert made.returncode == 0, made.stdout + made.stderr
    config = client / "forge.toml"
    text = config.read_text(encoding="utf-8")
    text = text.replace('workers = "split"', 'workers = "claude"').replace(
        'workers = "codex"', 'workers = "claude"')
    config.write_text(text, encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert config.read_text(encoding="utf-8") == text
    repo.git("add", "-A", cwd=client)
    repo.git("commit", "--allow-empty", "-q", "-m", "Configure Windows guidance", cwd=client)
    built = repo.forge("work", item, cwd=client)
    assert built.returncode == 0, built.stdout + built.stderr
    brief = calls(log)[-1]["brief"].split("## Standards")[0]
    pages = [brief, *((client / host / "skills/forge/standards.md").read_text(
        encoding="utf-8") for host in (".claude", ".codex"))]
    for page in pages:
        flat = " ".join(page.split())
        for rule in (
            "Windows checklist",
            "A path written into a file or compared as text goes through `json.dumps` or `as_posix`",
            "Tests never assume a drive letter or a '/' separator",
            "File operations in tests use the repo's lock-safe helpers where it has them",
        ):
            assert rule in flat, rule
