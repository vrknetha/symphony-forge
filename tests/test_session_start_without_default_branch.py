"""SessionStart uses fetched startup context and can run without default-branch history."""
import json

STORY = "FIX-IN-A-FRESH-CLIENT-CLONE-WITH-NO-USABLE-C"


def test_1_session_start_offline_without_local_default(repo, tmp_path, claude_payload):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\nrepo = "client"\n')
    repo.write("docs/handover.md", "## Decisions and lessons\nKeep the fetched handover.\n")
    repo.git("add", ".")
    repo.git("commit", "-qm", "Record client handover")
    repo.git("push", "-q", "origin", "main")
    repo.git("checkout", "-qb", "work")
    repo.write("docs/handover.md", "## Decisions and lessons\nDraft handover.\n")
    repo.git("commit", "-qam", "Draft another handover")
    repo.git("branch", "-D", "main")
    repo.git("remote", "set-url", "origin", str(tmp_path / "offline"))
    payload = json.dumps(claude_payload("SessionStart", cwd=repo.path))

    fetched = repo.forge("hook", "context", input=payload)
    assert fetched.returncode == 0, fetched.stderr
    assert "Keep the fetched handover." in fetched.stdout
    assert "Draft handover." not in fetched.stdout

    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    missing = repo.forge("hook", "context", input=payload)
    assert missing.returncode == 0, missing.stderr
    assert "No local or fetched copy of the default branch" in missing.stdout
    assert "Skipped hotspot checks, the ideas summary and handover notes." in missing.stdout
    assert "Draft handover." not in missing.stdout
