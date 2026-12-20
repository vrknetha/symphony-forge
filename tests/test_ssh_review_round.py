"""Close uses a pinned reviewer on the SSH machine and keeps the decision locally."""
import json
import os

import pytest

from conftest import ROOT
from ssh_host import setup_machine
from test_close import PIN, blocked, env as close_env, finding
from test_run_records import records

STORY = "REMOTE-2"


@pytest.mark.platform
@pytest.mark.skipif(os.name == "nt", reason="SSH fixture runs a POSIX login shell")
def test_7_a_host_review_blocks_close_on_the_current_change(repo, gh, monkeypatch, tmp_path, sdk_data):
    close = close_env.__wrapped__(repo, gh, tmp_path, monkeypatch)
    settings = (repo.path / "forge.toml").read_text("utf-8")
    close.commit(repo.path, "forge.toml", settings + 'boxes = "ssh"\nreviews = "codex"\n')
    retired = close.commit(repo.path, "retired.txt", "retired content\n")
    repo.git("push", "-q", "origin", "main")
    other = tmp_path / "other"
    repo.git("worktree", "add", "-q", "--detach", str(other), "origin/main")
    advanced = close.commit(other, "elsewhere.txt", "Another change\n")
    host, _ = setup_machine(repo, monkeypatch, sdk_data)
    host.program("codex", '''if [ "$1 $2" = "login status" ]; then exit 0; fi
printf '%s\n' '{"type":"thread.started","thread_id":"host-review"}' \\
    '{"type":"turn.completed","usage":{"input_tokens":23,"output_tokens":7}}'
''')
    skill = host.home / ".codex/skills/autoreview"
    helper = skill / "scripts/autoreview"
    helper.parent.mkdir(parents=True, exist_ok=True)
    stub = (ROOT / "tests/stubs/autoreview").read_text("utf-8")
    helper.write_text(stub.replace('Path(os.environ["AUTOREVIEW_STUB"])', 'Path.home() / "reviews.json"')
                      .replace('print(answer.get',
                               'Path("app.py").write_text("reviewer edit")\n'
                               f'retired_rc = subprocess.run(["git", "cat-file", "-e", {retired!r}]).returncode\n'
                               'Path.home().joinpath("snapshot-check.json").write_text(json.dumps('
                               '{"retired_rc": retired_rc, "app": Path("app.py").read_text("utf-8")}), "utf-8")\n'
                               f'subprocess.run(["git", "-C", {str(other)!r}, "push", "-q", '
                               '"origin", "HEAD:main"], check=True)\nprint(answer.get'),
                      encoding="utf-8")
    pin = skill / ".upstream-sha"
    pin.write_text(PIN, encoding="utf-8")
    issue = finding("P0", "The new greeting is broken")
    (host.home / "reviews.json").write_text(json.dumps([blocked(issue)]), encoding="utf-8")
    item, fix = close.start_fix({"app.py": "print('new greeting')\n"}, worker="claude")
    (fix / "retired.txt").unlink()
    repo.git("commit", "-qam", "Remove the old text", cwd=fix)
    with monkeypatch.context() as local:
        local.setenv("CODEX_BIN", str(tmp_path / "missing-local-codex"))
        local.setenv("AUTOREVIEW", str(tmp_path / "missing-local-autoreview"))
        reviewed = close.close(item)
    output = reviewed.stdout + reviewed.stderr
    assert repo.git("rev-parse", "origin/main", cwd=fix) == advanced, output
    assert issue["title"] in output, output
    assert "autoreview done" in output
    log = host.home / "reviews.calls.jsonl"
    [call] = [json.loads(line) for line in log.read_text("utf-8").splitlines()]
    assert "+print('new greeting')" in call["diff"]
    assert "retired.txt" not in call["diff"]
    assert "retired.txt" in call["prompt_files"]["forge-standards.md"]
    # Completed reviews now remove their remote snapshot directory, so check isolation
    # recorded inside the review stub and confirm cleanup afterward.
    snapshot_check = json.loads((host.home / "snapshot-check.json").read_text("utf-8"))
    assert snapshot_check["retired_rc"] != 0
    assert snapshot_check["app"] == "reviewer edit"
    assert list(host.home.glob("forge-host/*/runs/*/worktree")) == []
    assert (fix / "app.py").read_text("utf-8") == "print('new greeting')\n"
    assert not repo.git("status", "--porcelain", cwd=fix)
    assert not close.review_calls()
    assert not close.gh_calls("pr", "ready")
    [run] = [row for row in records(repo, "events.jsonl") if row.get("chat") == "host-review"]
    assert (run["input_tokens"], run["output_tokens"]) == (23, 7)

    # A different head needs a new review. A wrong pin must use the laptop before launch.
    pin.write_text("wrong pin", encoding="utf-8")
    close.commit(fix, "app.py", "print('hello, reader')\n")
    close.open_pr("Review the new greeting")
    before = log.read_bytes()
    fallback = close.close(item)
    output = fallback.stdout + fallback.stderr
    assert fallback.returncode == 0, output
    assert "run this review on this laptop" in output and "pinned Autoreview" in output
    assert PIN in output
    assert log.read_bytes() == before
    assert len(close.review_calls()) == 1
