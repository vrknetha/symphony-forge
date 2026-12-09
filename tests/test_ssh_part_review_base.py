"""Close records an SSH story part review against the fetched default branch."""
import json
import os
import shlex

import pytest

from conftest import ROOT
from ssh_host import setup_machine
from test_close import CLEAN, PIN, env as close_env

STORY = "FIX-SSH-REVIEWS-OF-STORY-PARTS-TRY-TO-READ-A"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="SSH fixture runs a POSIX login shell")
def test_1_close_records_a_codex_part_review_against_the_fetched_default(
        repo, gh, monkeypatch, tmp_path, sdk_data):
    close = close_env.__wrapped__(repo, gh, tmp_path, monkeypatch)
    settings = (repo.path / "forge.toml").read_text("utf-8").replace('workers = "claude"', 'workers = "codex"')
    close.commit(repo.path, "forge.toml", settings + 'boxes = "ssh"\nreviews = "claude"\n')
    repo.git("push", "-q", "origin", "main")
    stale = repo.git("rev-parse", "main")
    host, clone = setup_machine(repo, monkeypatch, sdk_data, claude=True)
    host.git("-C", str(clone), "update-ref", "refs/heads/main", stale)
    skill = host.home / ".codex/skills/autoreview"
    helper = skill / "scripts/autoreview"
    helper.parent.mkdir(parents=True)
    stub = (ROOT / "tests/stubs/autoreview").read_text("utf-8")
    helper.write_text(stub.replace('Path(os.environ["AUTOREVIEW_STUB"])', 'Path.home() / "reviews.json"'),
                      encoding="utf-8")
    (skill / ".upstream-sha").write_text(PIN, encoding="utf-8")
    (host.home / "reviews.json").write_text(json.dumps([CLEAN]), encoding="utf-8")

    item, part = close.start("SHOP/T1", "task/SHOP-T1", ".factory/stories/SHOP/tasks/T1.json",
                             {"worker": "codex"}, {"app.py": "print('save basket')\n"})
    other = tmp_path / "other"
    repo.git("worktree", "add", "-q", "--detach", str(other), "origin/main")
    advanced = close.commit(other, "default-only.txt", "Current default content\n")
    repo.git("push", "-q", "origin", "HEAD:main", cwd=other)

    done = close.close(item)
    assert done.returncode == 0, done.stdout + done.stderr
    state = json.loads((part / ".factory/stories/SHOP/tasks/T1.json").read_text("utf-8"))
    assert state["review"]["findings"] == []
    assert repo.git("rev-parse", "origin/main", cwd=part) == advanced
    assert not close.review_calls()
    [call] = [json.loads(line) for line in (host.home / "reviews.calls.jsonl").read_text("utf-8").splitlines()]
    assert "+print('save basket')" in call["diff"]
    assert "default-only.txt" not in call["diff"]
    [snapshot] = list(host.home.glob("forge-host/*/runs/*/worktree"))
    base = call["args"][call["args"].index("--base") + 1]
    assert host.git("-C", str(snapshot), "show", f"{base}:default-only.txt") == "Current default content"
    local_default = host.run(f"git -C {shlex.quote(str(snapshot))} show-ref --verify --quiet refs/heads/main")
    assert local_default.returncode == 1, local_default.stderr
    assert host.git("-C", str(clone), "rev-parse", "refs/heads/main") == stale
