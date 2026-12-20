"""Close records an SSH story part review against the fetched default branch."""
import json
import os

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
    item, part = close.start("SHOP/T1", "task/SHOP-T1", ".factory/stories/SHOP/tasks/T1.json",
                             {"worker": "codex"}, {"app.py": "print('save basket')\n"})
    stale = repo.git("rev-parse", "main")
    host, clone = setup_machine(repo, monkeypatch, sdk_data, claude=True)
    host.git("-C", str(clone), "fetch", "-q", str(repo.path), "refs/heads/main")
    host.git("-C", str(clone), "update-ref", "refs/heads/main", "FETCH_HEAD")
    skill = host.home / ".codex/skills/autoreview"
    helper = skill / "scripts/autoreview"
    helper.parent.mkdir(parents=True, exist_ok=True)
    stub = (ROOT / "tests/stubs/autoreview").read_text("utf-8")
    helper.write_text(
        stub.replace('Path(os.environ["AUTOREVIEW_STUB"])', 'Path.home() / "reviews.json"').replace(
            'print(answer.get',
            'base = args[args.index("--base") + 1]\n'
            'base_default = subprocess.run(["git", "show", f"{base}:default-only.txt"], capture_output=True, text=True).stdout.strip()\n'
            'local_default_rc = subprocess.run(["git", "show-ref", "--verify", "--quiet", "refs/heads/main"]).returncode\n'
            'Path.home().joinpath("snapshot-check.json").write_text(json.dumps('
            '{"base_default": base_default, "local_default_rc": local_default_rc}), "utf-8")\n'
            'print(answer.get',
        ),
        encoding="utf-8",
    )
    (skill / ".upstream-sha").write_text(PIN, encoding="utf-8")
    (host.home / "reviews.json").write_text(json.dumps([CLEAN]), encoding="utf-8")

    other = tmp_path / "other"
    repo.git("clone", "-q", repo.git("remote", "get-url", "origin"), str(other))
    advanced = close.commit(other, "default-only.txt", "Current default content\n")
    repo.git("push", "-q", "origin", "main", cwd=other)
    # Base the part on the new commit without refreshing the ref that close uses.
    repo.git("fetch", "-q", str(other), "main", cwd=part)
    repo.git("rebase", "-q", "FETCH_HEAD", cwd=part)
    assert repo.git("rev-parse", "origin/main", cwd=part) == stale

    done = close.close(item)
    assert done.returncode == 0, done.stdout + done.stderr
    state = json.loads((part / ".factory/stories/SHOP/tasks/T1.json").read_text("utf-8"))
    assert state["review"]["findings"] == []
    assert repo.git("rev-parse", "origin/main", cwd=part) == advanced
    assert not close.review_calls()
    [call] = [json.loads(line) for line in (host.home / "reviews.calls.jsonl").read_text("utf-8").splitlines()]
    assert "+print('save basket')" in call["diff"]
    assert "default-only.txt" not in call["diff"]
    # Completed reviews now remove their remote snapshot directory, so check the snapshot
    # recorded inside the review stub and confirm cleanup afterward.
    snapshot_check = json.loads((host.home / "snapshot-check.json").read_text("utf-8"))
    assert snapshot_check["base_default"] == "Current default content"
    assert snapshot_check["local_default_rc"] == 1
    assert list(host.home.glob("forge-host/*/runs/*/worktree")) == []
    assert host.git("-C", str(clone), "rev-parse", "refs/heads/main") == stale
