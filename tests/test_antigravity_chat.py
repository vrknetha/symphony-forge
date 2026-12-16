"""Default Antigravity chat setup at the Forge command boundary."""
import json
import subprocess

import pytest

from conftest import ROOT
from test_antigravity_build import install_agy
from test_live_adopt import ANSWERS, BRANCH, _live_app
from test_setup import _fresh_client
from test_worker import calls, install_claude

STORY = "FORGE-AGYCHAT-1"


@pytest.mark.platform
def test_1_init_adopt_and_sync_install_antigravity_chat(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    # A teammate's clone has only the tracked attributes to protect Git's shell script.
    clone = tmp_path / "windows"
    repo.git("clone", "-q", "-c", "core.autocrlf=true", str(client), str(clone))
    assert b"\r\n" not in (clone / ".forge/hooks.sh").read_bytes()
    hooks = client / ".agents/hooks.json"
    skills = client / ".agents/skills.json"
    assert json.loads(skills.read_text("utf-8")) == {"entries": [{"path": ".codex/skills"}]}
    group = json.loads(hooks.read_text("utf-8"))["forge-chat"]
    assert len(group["SessionStart"]) == 1
    [approval] = group["PreInvocation"]
    assert "forge hook approval" in approval["command"]
    guide = (client / ".codex/skills/forge/plan-reference.md").read_text("utf-8")
    assert "ask_question" in guide and "Recorded the approval" in guide
    assert "approve <KEY> <code>" in guide and "forge story approve <KEY>" in guide
    assert [entry["matcher"] for entry in group["PreToolUse"]] == ["run_command", "manage_task"]

    repo.git("switch", "-c", "fix/antigravity-chat-setup", cwd=client)
    user_hook = {"type": "command", "command": "echo client"}
    original = {"forge": {"SessionStart": [user_hook]},
                "forge-chat": {"SessionStart": [user_hook], "PreInvocation": [user_hook]}}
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
        "PreInvocation": [user_hook, approval],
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
def test_2_start_from_antigravity_hooks_and_merge_enable(repo, gh, tmp_path, monkeypatch):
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
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)
    wrapped = {"injectSteps": [{"systemMessage": {"systemMessage": plain.stdout}}]}
    assert json.loads(run(start, payload)) == wrapped
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", payload["conversationId"])
    assert json.loads(run(start, {})) == wrapped
    native_payload = {"hook_event_name": "SessionStart", "session_id": "native-chat"}
    for host in ("CLAUDECODE", "CODEX_THREAD_ID"):
        with monkeypatch.context() as native:
            native.setenv(host, "native-chat")
            assert run(start, native_payload) == plain.stdout
            assert run(start, {}) == plain.stdout
    assert run(start, native_payload) == plain.stdout
    assert run(start, {**native_payload, "hook_event_name": "SessionEnd"}) == ""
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
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID")
    assert run(start, payload) == ""

    # The conversation marker admits the chat even though this command's parent is pytest's
    # Python process. Forge workers and the background runner must not inherit that admission.
    monkeypatch.delenv("FORGE_WORKER", raising=False)
    monkeypatch.delenv("FORGE_RUNNER", raising=False)
    monkeypatch.delenv("FORGE_RUNNER_AS", raising=False)
    for guard in ("FORGE_WORKER", "FORGE_RUNNER"):
        with monkeypatch.context() as worker:
            worker.setenv("ANTIGRAVITY_CONVERSATION_ID", "worker-chat")
            worker.setenv(guard, "1")
            refused = repo.forge("start", f"Do not start from {guard}", cwd=client)
            assert refused.returncode == 1
            assert "coordinating" in refused.stderr
            assert not repo.git("branch", "--list", "fix/*", "story/*", cwd=client)
            merge = repo.forge("merge", "enable", cwd=client)
            assert merge.returncode == 1
            assert "outside Claude Code or Codex" in merge.stderr

    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "owner-chat")
    merge = repo.forge("merge", "enable", cwd=client)
    assert merge.returncode == 1
    assert "outside Claude Code or Codex" in merge.stderr

    why = "Start AGYCHAT from an Antigravity chat"
    fix = ("Lane: fix\nReason: This is a small, mechanical fix to start an idea from chat.\n"
           f"Why: {why}\nDone: Forge starts the requested fix.\nKind: mechanical\n")
    started_fixes = []
    for family, key in (("antigravity", "AGYCHAT"), ("claude", "AGYCHAT2")):
        config = client / "forge.toml"
        settings = config.read_text(encoding="utf-8").splitlines()
        settings = [f'workers = "{family}"' if line.startswith("workers = ") else line
                    for line in settings]
        config.write_text("\n".join(settings) + "\n", encoding="utf-8")
        answer = fix.replace("AGYCHAT", key)
        if family == "antigravity":
            agy_log = install_agy(repo, monkeypatch)
            monkeypatch.setenv("AUTOREVIEW", str(
                ROOT / "tests/fixtures/autoreview-cde3fcb2/scripts/autoreview"))
            monkeypatch.setenv("STUB_AGY_REVIEW", answer)
        else:
            claude_log = install_claude(repo, worker=False)
            monkeypatch.setenv("STUB_CLAUDE_RESULT", answer)
        result = repo.forge("start", f"Coordinate idea {key}", cwd=client)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Forge chose a fix:" in result.stdout
        assert not result.stdout.lstrip().startswith("{")
        slug = why.replace("AGYCHAT", key).lower().replace(" ", "-")
        assert slug in result.stdout
        if family == "antigravity":
            assert any(call["argv"][:1] == ["acp"] for call in calls(agy_log) if "argv" in call)
        else:
            assert calls(claude_log)
        started_fixes.append(slug)

    # A restarted Antigravity chat and a Codex chat both see the fixes saved by start.
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "restarted-chat")
    restarted = repo.forge("next", cwd=client)
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr
    assert all(slug in restarted.stdout for slug in started_fixes)
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "codex-chat")
    codex = repo.forge("next", cwd=client)
    assert codex.returncode == 0, codex.stdout + codex.stderr
    assert all(slug in codex.stdout for slug in started_fixes)
