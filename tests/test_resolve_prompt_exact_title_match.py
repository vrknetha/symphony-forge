"""Resolve verification accepts exact untruncated stop titles and ignores merged historical stops.

Test-audit:
1. Protects the contract that forge close --resolve uses the same untruncated stop title that
   forge next prints and _pending_stops matches, accepts an exact subject match against own_titles
   even when another open stop's identifier appears as a substring, and excludes already-merged
   items from _pending_stops so historical stops cannot cause false ambiguity.
2. Regressions: truncating a fix's why to the first sentence or 70 characters in close.py's
   verify_resolve/_refusal_message call, rejecting an exact own_titles subject match because
   another stop's identifier is a substring, or leaving merged items in _pending_stops.
3. Closest existing tests: test_ask_tool.py and test_close_resolve_names_real_next_step.py.
   Neither tests a follow-up fix with a long multi-sentence why containing another open stop's
   identifier, nor a merged historical stop sharing the same title.
4. Drives real forge CLI commands and the real Antigravity ask_question hook with no test seams.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_agy_chat_approval import _event as _agy_event
from test_close import blocked, env, finding  # noqa: F401 -- pytest fixture
from test_close_holds_after_three_blocked_reviews import client_item
from test_story import hook

STORY = "FORGE-RESOLVE-TITLE-1"

# First sentence ends before char 70 with <5 words so read_notes.plain keeps both sentences
# (normalizing ". K" to ": k") while first-sentence truncation drops the second sentence.
LONG_WHY = (
    "Left open by OTHER-1/WORK. Keep the full untruncated follow-up title "
    "beyond seventy characters so resolve accepts the suggested prompt"
)
EXPECTED_TITLE = (
    "Left open by OTHER-1/WORK: keep the full untruncated follow-up title "
    "beyond seventy characters so resolve accepts the suggested prompt"
)


def _set_agy(monkeypatch, conversation_id: str = "conv-resolve-title") -> None:
    for var in ("CLAUDECODE", "CODEX_THREAD_ID", "FORGE_RUNNER", "FORGE_RUNNER_AS", "FORGE_WORKER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", conversation_id)


def _record_agy_answer(repo, monkeypatch, home: Path, tree: Path, conversation_id: str, prompt: str,
                       options: list[str], choice: str, idx: int = 0) -> None:
    log = home / ".gemini/antigravity-cli/brain" / conversation_id / ".system_generated/logs/transcript_full.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    planner = {
        "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE", "content": "",
        "tool_calls": [{"name": "ask_question", "args": {"questions": [
            {"question": prompt, "options": options, "is_multi_select": False},
        ]}}],
    }
    now = datetime.now(timezone.utc)
    answer = {
        "type": "GENERIC", "source": "MODEL", "status": "DONE",
        "content": (f"Created At: {(now - timedelta(seconds=2)).isoformat()}\n"
                    f"Completed At: {now.isoformat()}\n"
                    f"A1: {choice}"),
    }
    ev = _agy_event(repo, log, idx, "review", planner, answer)
    ev["conversationId"] = conversation_id
    ev["rootConversationId"] = conversation_id
    ev["cwd"] = tree.as_posix()
    res = hook(repo, ev)
    assert res.returncode == 0, res.stderr
    common = Path(repo.git("rev-parse", "--git-common-dir", cwd=tree))
    if not common.is_absolute():
        common = tree / common
    store = common / "forge" / "resolve-exchanges"
    assert store.is_dir() and list(store.glob("*.json")), f"no resolve exchange recorded in {store}"


def _prompt_from(text: str) -> str:
    match = re.search(r'ask_question \(single-choice\), prompt "([^"]+)"', text)
    assert match, f"missing ask_question prompt in:\n{text}"
    return match.group(1)


def _stop_fix(env, item: str, where: Path) -> None:
    for number in (1, 2):
        env.commit(where, "app.py", f"print('round {number}')\n")
        env.reviews(blocked(finding("P0", "Defect", "app.py")))
        assert env.close(item).returncode == 1


def test_1_resolve_accepts_untruncated_followup_title_naming_another_stop(env, tmp_path, monkeypatch):
    client_item(env, tmp_path, False)
    item, where = env.start("followup-fix", "fix/followup-fix", ".factory/fixes/followup-fix.json",
                            {"kind": "fix", "why": LONG_WHY, "done_when": "The follow-up fix resolves cleanly."},
                            {"app.py": "print('hello')\n"})
    _stop_fix(env, item, where)

    # Competing open task stop whose identifier appears as a substring in LONG_WHY.
    other_state = where / ".factory" / "stories" / "OTHER-1" / "tasks" / "WORK.json"
    other_state.parent.mkdir(parents=True, exist_ok=True)
    other_state.write_text(json.dumps({
        "kind": "task",
        "status": "hotspot",
        "title": "Other task: Work",
        "stop": {"at": "2026-01-01T00:00:00+00:00", "reason": "round limit"},
    }) + "\n", encoding="utf-8")

    _set_agy(monkeypatch, "conv-resolve-title-1")
    nxt = env.repo.forge("next", cwd=where)
    assert nxt.returncode == 0, nxt.stderr
    next_prompt = _prompt_from(nxt.stdout)
    assert EXPECTED_TITLE in next_prompt

    # Refusal without a recorded answer suggests the exact same untruncated prompt.
    refused = env.close(item, "--resolve", "more", "--reason", "Try one more round", verify=False)
    assert refused.returncode == 1
    refusal_prompt = _prompt_from(refused.stderr)
    assert refusal_prompt == next_prompt
    assert EXPECTED_TITLE in refusal_prompt

    # Answering the exact suggested prompt must be accepted despite OTHER-1/WORK being open.
    _record_agy_answer(env.repo, monkeypatch, tmp_path / "agy-home-1", where, "conv-resolve-title-1",
                       refusal_prompt, ["One more round", "Split", "Accept"], "One more round")
    resolved = env.close(item, "--resolve", "more", "--reason", "Try one more round", verify=False)
    assert resolved.returncode == 0, resolved.stderr


def test_2_merged_historical_stop_is_excluded_from_pending_stops(env, tmp_path, monkeypatch):
    client_item(env, tmp_path, False)
    item, where = env.start("active-fix", "fix/active-fix", ".factory/fixes/active-fix.json",
                            {"kind": "fix", "why": LONG_WHY, "done_when": "The active fix resolves cleanly."},
                            {"app.py": "print('hello')\n"})
    _stop_fix(env, item, where)

    # Commit a historical merged fix on origin/main that still holds an unresolved stop
    # with the exact same title.
    hist_dir = tmp_path / "main-clone"
    origin_url = env.repo.git("remote", "get-url", "origin", cwd=where)
    env.repo.git("clone", "-q", origin_url, str(hist_dir))
    hist_state = hist_dir / ".factory" / "fixes" / "old-historical-fix.json"
    hist_state.parent.mkdir(parents=True, exist_ok=True)
    hist_state.write_text(json.dumps({
        "kind": "fix",
        "status": "hotspot",
        "why": LONG_WHY,
        "done_when": "Already merged long ago.",
        "stop": {"at": "2025-01-01T00:00:00+00:00", "reason": "round limit"},
    }) + "\n", encoding="utf-8")
    env.repo.git("add", "-A", cwd=hist_dir)
    env.repo.git("commit", "-q", "-m", "Historical merged stop", cwd=hist_dir)
    env.repo.git("push", "-q", "origin", "main", cwd=hist_dir)
    env.repo.git("fetch", "-q", "origin", cwd=where)

    # Also keep the historical file present in the main checkout to mirror stale copies.
    local_hist = env.repo.path / ".factory" / "fixes" / "old-historical-fix.json"
    local_hist.parent.mkdir(parents=True, exist_ok=True)
    local_hist.write_text(hist_state.read_text(encoding="utf-8"), encoding="utf-8")

    _set_agy(monkeypatch, "conv-resolve-title-2")
    nxt = env.repo.forge("next", cwd=env.repo.path)
    assert nxt.returncode == 0, nxt.stderr
    prompt = _prompt_from(nxt.stdout)
    _record_agy_answer(env.repo, monkeypatch, tmp_path / "agy-home-2", env.repo.path, "conv-resolve-title-2",
                       prompt, ["One more round", "Split", "Accept"], "One more round")
    resolved = env.close(item, "--resolve", "more", "--reason", "Try one more round", verify=False)
    assert resolved.returncode == 0, resolved.stderr
