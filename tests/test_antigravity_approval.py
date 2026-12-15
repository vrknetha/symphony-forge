"""Only verified Antigravity submissions can replace terminal approval."""

import re

from test_story import DOC, claude_plan, codex_question, hook, ready, setup

STORY = "FORGE-AGYCHAT-1"


def test_4_antigravity_approval_follows_verified_submission(
    repo, monkeypatch, claude_payload, codex_payload,
):
    """Rule: Antigravity input cannot record approval through another host's hook."""
    setup(repo)
    ready(repo, "SHOP")
    digest = re.search(r"approve_plan_([0-9a-f]{64})", repo.forge("next").stdout)[1]
    line = f"approve SHOP {digest[:6]}"
    head = repo.git("rev-parse", "story/SHOP")
    typed = {"hook_event_name": "UserPromptSubmit", "prompt": line,
             "session_id": "chat", "turn_id": "submission", "cwd": repo.path.as_posix()}
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "chat")
    refused = hook(repo, typed)
    assert refused.returncode == 0, refused.stderr
    assert "Forge cannot verify who sent this approval" in refused.stdout
    for payload in (claude_plan(claude_payload, DOC), codex_question(codex_payload, digest)):
        refused = hook(repo, payload)
        assert refused.returncode == 1
        assert "approve the plan in your own terminal" in refused.stderr
    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID")
    assert "forge story approve SHOP" in repo.forge("next").stdout
    refused = hook(repo, {**typed, "hookEventName": "PreInvocation", "conversationId": "chat"})
    assert "Forge cannot verify who sent this approval" in refused.stdout
    assert repo.git("rev-parse", "story/SHOP") == head


def test_5_unverified_antigravity_prompts_leave_approval_pending_and_name_the_fallback(
    repo, monkeypatch,
):
    """Rule: Offer both verified actions before the former terminal-only fallback."""
    setup(repo, kind="client")
    ready(repo, "SHOP")
    digest = re.search(r"approve_plan_([0-9a-f]{64})", repo.forge("next").stdout)[1]
    head = repo.git("rev-parse", "story/SHOP")
    monkeypatch.delenv("CODEX_THREAD_ID")
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "chat")
    payload = {"hookEventName": "PreInvocation", "conversationId": "chat", "invocationNum": 0,
               "lastUserInput": f"approve SHOP {digest[:6]}", "cwd": repo.path.as_posix()}
    for invocation in (0, 1):
        answer = hook(repo, {**payload, "invocationNum": invocation})
        assert answer.returncode == 0, answer.stderr
        assert answer.stdout == ""
    with monkeypatch.context() as worker:
        worker.setenv("FORGE_WORKER", "1")
        answer = hook(repo, payload)
        assert answer.returncode == 0, answer.stderr
        assert answer.stdout == ""
    shown = repo.forge("next").stdout
    assert "is waiting for approval" in shown
    assert "Ask the owner to type in their terminal: forge story approve SHOP" in shown
    assert f"approve SHOP {digest[:6]}" in shown
    assert 'ask_question' in shown and '"Approve this plan?"' in shown
    assert '"Approve plan", "Request changes", "Stop"' in shown
    assert "unchanged" in shown and "Recorded the approval" in shown
    assert "forge next" in shown and "new code" in shown
    assert "approve_plan_" not in shown and "ExitPlanMode" not in shown
    refused = repo.forge("story", "approve", "SHOP", input="y\n")
    assert refused.returncode != 0
    assert "Only a person can approve, in their own terminal. Nothing changed." in refused.stderr
    assert repo.git("rev-parse", "story/SHOP") == head
