import json

from test_started_branches_claim_the_work import client  # noqa: F401
from test_story import worktree

STORY = "forge-treats-its-own-rewrite-of-an-older"


def test_1_drop_commits_a_rewritten_older_record_after_user_edits_are_set_aside(client, gh, tmp_path,
                                                                               monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    gh.respond("pr", "list", stdout="[]")
    started = client.forge("fix", "start", "Show a greeting to readers", "--done",
                           "Readers see a greeting", "--slug", "greeting")
    assert started.returncode == 0, started.stdout + started.stderr
    branch = "fix/greeting"
    where = worktree(client, branch)
    rel = ".factory/fixes/greeting.json"
    record = where / rel
    state = json.loads(record.read_text(encoding="utf-8"))
    old = {**state, "status": "hotspot", "stop": {"size": True}}
    record.write_bytes((json.dumps(old) + "\n").encode("utf-8"))
    client.git("add", rel, cwd=where)
    client.git("commit", "-qm", "Save the older fix record", cwd=where)
    previous = client.git("rev-parse", "HEAD", cwd=where)

    # Model the saved legacy record after Forge removes its obsolete size stop.
    record.write_bytes((json.dumps({**state, "status": "working"}, indent=2, sort_keys=True)
                        + "\n").encode("utf-8"))
    user_file = where / "notes.txt"
    user_file.write_text("Keep this edit.\n", encoding="utf-8")
    command = ("fix", "drop", "greeting", "--because", "The greeting is no longer needed")
    refused = client.forge(*command)
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "uncommitted changes" in refused.stderr
    assert "Keep this edit." in user_file.read_text(encoding="utf-8")
    assert client.git("rev-parse", "HEAD", cwd=where) == previous

    client.git("stash", "push", "--include-untracked", "--", user_file.name, cwd=where)
    dropped = client.forge(*command)
    assert dropped.returncode == 0, dropped.stdout + dropped.stderr
    published = "origin/" + branch
    assert client.git("rev-parse", published + "^") == previous
    saved = json.loads(client.git("show", f"{published}:{rel}"))
    assert saved["status"] == "dropped"
    assert saved["drop"]["because"] == "The greeting is no longer needed"
    assert "stop" not in saved
