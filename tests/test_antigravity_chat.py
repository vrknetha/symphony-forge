"""Default Antigravity chat setup at the Forge command boundary."""
import json
import subprocess

import pytest

from test_live_adopt import ANSWERS, BRANCH, _live_app
from test_setup import _fresh_client

STORY = "FORGE-AGYCHAT-1"


def test_1_init_adopt_and_sync_install_antigravity_chat(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    hooks = client / ".agents/hooks.json"
    skills = client / ".agents/skills.json"
    assert json.loads(skills.read_text("utf-8")) == {"entries": [{"path": ".codex/skills"}]}
    group = json.loads(hooks.read_text("utf-8"))["forge-chat"]
    assert len(group["SessionStart"]) == 1
    assert [entry["matcher"] for entry in group["PreToolUse"]] == ["run_command", "manage_task"]

    repo.git("switch", "-c", "fix/antigravity-chat-setup", cwd=client)
    user_hook = {"type": "command", "command": "echo client"}
    original = {"forge": {"SessionStart": [user_hook]}, "forge-chat": {"SessionStart": [user_hook]}}
    original_skills = {"entries": [{"path": "tools/client-skills"}]}
    _live_app(repo)
    repo.write(".agents/hooks.json", json.dumps(original))
    repo.write(".agents/skills.json", json.dumps(original_skills))
    repo.git("add", ".agents")
    repo.git("commit", "-qm", "Add the team's Antigravity settings")
    repo.git("push", "-q", "origin", "main")
    adopted = repo.forge("init", *ANSWERS)
    assert adopted.returncode == 0, adopted.stdout + adopted.stderr
    assert json.loads(repo.git("show", f"{BRANCH}:.agents/skills.json")) == {
        "entries": [*original_skills["entries"], {"path": ".codex/skills"}],
    }
    expected_hooks = {**original, "forge-chat": {
        **group, "SessionStart": [user_hook, *group["SessionStart"]],
    }}
    assert json.loads(repo.git("show", f"{BRANCH}:.agents/hooks.json")) == expected_hooks

    hooks.write_text(json.dumps(original), encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert json.loads(hooks.read_text("utf-8")) == expected_hooks
    before = hooks.read_bytes(), skills.read_bytes()
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert (hooks.read_bytes(), skills.read_bytes()) == before

    for invalid in ("{", '{"forge-chat":{"PreToolUse":[{"matcher":"run_command","hooks":{}}]}}'):
        hooks.write_text(invalid, encoding="utf-8")
        refused = repo.forge("sync", cwd=client)
        assert refused.returncode == 1
        assert ".agents/hooks.json" in refused.stderr
        assert hooks.read_text("utf-8") == invalid


@pytest.mark.platform
def test_2_antigravity_workspace_hooks_use_the_shared_launcher(repo, gh, tmp_path, monkeypatch):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    group = json.loads((client / ".agents/hooks.json").read_text("utf-8"))["forge-chat"]
    start = group["SessionStart"][0]["command"]
    payload = {"hookEventName": "SessionStart", "conversationId": "test-chat",
               "cwd": client.as_posix(), "workspacePaths": [client.as_posix()]}

    def run(command, data):
        return subprocess.run(["sh", "-c", command], cwd=client, input=json.dumps(data),
                              text=True, capture_output=True, check=True).stdout

    plain = repo.forge("hook", "context", cwd=client)
    assert plain.returncode == 0, plain.stderr
    assert plain.stdout.rstrip().endswith("Run forge next for the full picture.")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", payload["conversationId"])
    assert json.loads(run(start, payload)) == {
        "injectSteps": [{"systemMessage": {"systemMessage": plain.stdout}}],
    }
    for entry in group["PreToolUse"]:
        tool = entry["matcher"]
        args = ({"CommandLine": "git reset --hard"} if tool == "run_command"
                else {"Action": "send_input", "Input": "echo example"})
        answer = json.loads(run(entry["hooks"][0]["command"], {
            **payload, "hookEventName": "PreToolUse", "stepIdx": 0,
            "toolCall": {"name": tool, "args": args},
        }))
        assert answer["decision"] == "deny"
        assert "Next:" in answer["reason"]
        if tool == "run_command":
            assert json.loads(run(entry["hooks"][0]["command"], {
                **payload, "hookEventName": "PreToolUse", "stepIdx": 0,
                "toolCall": {"name": tool, "args": {"CommandLine": "git status"}},
            })) == {"decision": "allow"}
    monkeypatch.setenv("FORGE_WORKER", "1")
    assert run(start, payload) == ""
