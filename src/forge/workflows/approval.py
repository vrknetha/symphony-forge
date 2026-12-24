"""v1 approval: one human approval binds a story doc's "What changes for you" and "Done when".

`forge hook approval` runs after Claude Code's plan and question tools, after Codex's question
tool or prompt submission and before Antigravity invocations. Each path checks the sender and event,
rejects replays, and matches one waiting story by its section hash.
The recorder also checks client sign-off and counts
answered questions as human touches.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import uuid
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any

from forge import __version__, agychat, owner_touches
from forge.workflows import repo_runtime as repo

from forge.workflows import lane_state as machine
from forge.workflows import ask_tool, design, story
from forge.workflows import plan_records as task

REFUSALS = {
    "agy_unproven": ("Forge cannot verify who sent this approval. Nothing was recorded. "
                     "Run forge next, then approve the plan in your own terminal.", ""),
    "dropped": ("{key} is dropped. Bring it back before approving it.", "forge story drop {key} --undo"),
    "bad_payload": ("The hook input is not a JSON object.", "forge doctor"),
    "bad_line": ("The approval line must read approve <KEY> <6-character code>.", "forge next"),
    "not_owner": ("Only the owner can type the approval line, so nothing was recorded.", "forge next"),
    "wrong_runtime": ("{tool} is not {runtime}'s approval tool, so nothing was recorded.", "forge next"),
    "not_completed": ("The approval question was cancelled or failed, so nothing was recorded.",
                      "forge next"),
    "unsupported": ("The approval doesn't match the approval contract, so nothing was recorded.",
                    "forge next"),
    "not_approved": ('The answer was "{answer}", not "Approve plan", so nothing was recorded.',
                     "forge next"),
    "no_identity": ("The approval has no session or event id to guard against a replay, so nothing "
                    "was recorded.", "forge next"),
    "replay": ("This approval was already recorded once; a replay records nothing.", "forge next"),
    "no_match": ("The approved plan matches no story doc waiting for approval; it may have changed "
                 "since it was shown.", "forge next"),
    "several": ("The approved plan matches {count} story docs, so nothing was recorded.",
                'give each a different "What changes for you" or "Done when", then forge next'),
    "no_signoff": ("This client's sign-off isn't recorded yet, so the approval was not recorded.",
                   'forge decision new client-signoff, then forge decision accept client-signoff '
                   '--by "<client name>"'),
}
OTHER_VERSION = ("{repo} pins Forge {pinned}, but {installed} is installed; the approval is recorded "
                 "anyway. {advice}")

TOOLS = {"claude": "ExitPlanMode", "codex": "request_user_input"}
QUESTIONS = ("AskUserQuestion", "request_user_input")
SUCCESS = {"success", "succeeded", "completed"}
CHOICES = ["Approve plan", "Request changes", "Stop"]


def codex_guidance(shown: str, key: str, digest: str) -> list[str]:
    return [
        f"Next: in Codex, show {shown}, then ask the owner to type approve {key} {digest[:6]}. "
        f"In Plan Mode, you can instead ask request_user_input with id approve_plan_{digest}, "
        'question "Approve this plan?", header "Approve plan" and choices "Approve plan", '
        '"Request changes", "Stop".',
        "After the owner types the line, run forge next. If the story still waits and Forge gives "
        "no reason, ask the owner to review and trust the new hook with /hooks in Codex. "
        "Check that the installed Forge version matches the version this repo pins.",
    ]


def guidance(top: Path, key: str, title: str, digest: str, text: str) -> list[str]:
    why = story._text(last_refusal(top)).strip().rstrip(".")  # pyright: ignore[reportPrivateUsage] -- shared file read helper
    shown = f"plans/{key}.md" + (" from its title down to ## For the builders"
                                 if story.BUILDERS.search(text) else "")
    waiting = f"{title} is waiting for approval" + (f" (the last answer was not recorded: {why})." if why else ".")
    terminal = (f"Next: Show {shown} in its story worktree. "
                f"Ask the owner to type in their terminal: forge story approve {key}")
    if agychat.here():
        return [
            waiting,
            f"Next: In Antigravity, show {shown} unchanged, alone in the same turn immediately "
            'before one single-choice ask_question call. Ask "Approve this plan?" with options '
            '"Approve plan", "Request changes", "Stop". '
            f"Or show the unchanged plan and ask the owner to type exactly: approve {key} {digest[:6]}",
            'Check for "Recorded the approval" and run forge next. If the plan changes, show it '
            "again with the new code. If Forge cannot verify the answer, use the terminal option.",
            terminal,
        ]
    return [waiting,
            f"Next: in Claude Code, show {shown} in Plan Mode and exit Plan Mode with it as the plan",
            *codex_guidance(shown, key, digest), terminal]


def handoff_path(top: Path, key: str) -> Path:
    return repo.forge_dir(top) / f"approval-offered-{key}.txt"


def _title(doc: str, key: str) -> str:
    heading = re.search(r"^# (.+)$", doc, re.M)
    return heading[1] if heading else key


def _changed_at(path: Path) -> str:
    changed = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
    today = datetime.now().astimezone().date()
    day = ("today" if changed.date() == today else "yesterday"
           if changed.date() == today - timedelta(days=1) else changed.strftime("%Y-%m-%d"))
    return f"{day} {changed:%H:%M}"


def terminal(args: Any) -> int:
    if (not sys.stdin.isatty() or not sys.stdout.isatty()
            or any(name in os.environ for name in ("ANTIGRAVITY_CONVERSATION_ID", "CLAUDECODE",
                                                  "CODEX_THREAD_ID", "FORGE_WORKER", "FORGE_RUNNER"))):
        raise repo.Refused("Only a person can approve, in their own terminal. Nothing changed.", "")
    top, key = repo.root(), args.item.upper()
    waiting = {}
    for name, folder in story.stories_here(top).items():
        if waiting_digest(name, folder):
            waiting[name] = folder
    if key not in waiting:
        titles = [_title(story._text(folder / "plans" / f"{name}.md"), name)  # pyright: ignore[reportPrivateUsage] -- shared file read helper
                  for name, folder in sorted(waiting.items())]
        raise repo.Refused(f"No plan waits for approval under {key}. Plans waiting: "
                           + (", ".join(titles) if titles else "none") + ".", "")
    path = waiting[key]
    plan = path / "plans" / f"{key}.md"
    doc = story._text(plan)  # pyright: ignore[reportPrivateUsage] -- shared file read helper
    digest = story.approval_hash(doc)
    stale = ("The plan changed while you were approving it. Nothing changed. "
             "Run the approval command again to read the current plan.")
    if digest is None or digest != waiting_digest(key, path):
        raise repo.Refused(stale, "")
    _, read = _eligible(key, path, doc)
    rounds = read["round"]
    changed = _changed_at(plan)
    offered = story._text(handoff_path(top, key)).strip()  # pyright: ignore[reportPrivateUsage] -- shared file read helper
    parts = len(story.parse(doc)["tasks"])
    print(f"{_title(doc, key)}\nRead cold {rounds} {'time' if rounds == 1 else 'times'} · last changed {changed}")
    sections = story.sections(doc)
    for name in story.APPROVED:
        print(f"\n{name}\n{sections[name].strip()}")
    if offered and offered != digest:
        print(f"\nThis plan changed at {changed}, after it was shown to you. Read it again above.")
    try:
        yes = input(f"\nApprove this plan? Forge then starts building its {parts} "
                    f"{'part' if parts == 1 else 'parts'}. [y/N] ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        yes = ""
    if yes not in ("y", "yes"):
        raise repo.Refused("Approval cancelled. Nothing changed.", "")
    with repo.command_cache():
        current = story._text(plan)  # pyright: ignore[reportPrivateUsage] -- shared file read helper
        if story.approval_hash(current) != digest or waiting_digest(key, path) != digest:
            raise repo.Refused(stale, "")
        folder, read = _eligible(key, path, current)
        state = repo.read_state(key, path) or {}
        if waiting_digest(key, path) != digest:
            raise repo.Refused(stale, "")
        event = uuid.uuid4().hex
        _save_approval(key, path, current, digest, state, folder, read,
                       "terminal", event, event, event)
    last_refusal(top).unlink(missing_ok=True)
    print("Approved. Forge builds in the background and tells you when something needs you.")
    return 0


from forge.workflows import approval_ships

ships = approval_ships.ships


def _antigravity_input(payload: dict[str, Any]) -> bool:
    return bool(os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "conversationId" in payload
                or "hookEventName" in payload)


def hook(args: Any) -> int:
    try:
        payload = json.loads(sys.stdin.read() or "null")
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        if os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
            return 0
        repo.refuse(REFUSALS["bad_payload"])
    if payload.get("hook_event_name") == "UserPromptSubmit":
        return _typed(payload)
    if payload.get("hookEventName") == "PreInvocation" and "hook_event_name" not in payload:
        return _antigravity(payload)
    tool, answered = payload.get("tool_name"), _answered(payload)
    approving = tool == "ExitPlanMode" or (tool == "request_user_input" and _asks_approval(payload))
    if not approving and not (tool in QUESTIONS and answered):
        return 0  # any other tool (forge doctor's sample among them) records nothing
    cwd = payload.get("cwd")
    top = repo.root(cwd if isinstance(cwd, str) and Path(cwd).is_dir() else None)
    if approving:
        try:
            _approve(top, payload, tool)
        except repo.Refused as refusal:
            last_refusal(top).write_text(str(refusal).partition("\nNext: ")[0], encoding="utf-8")
            raise
        last_refusal(top).unlink(missing_ok=True)
    elif not _antigravity_input(payload):
        tool_input = payload.get("tool_input")
        questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
        if isinstance(questions, list) and any(ask_tool.is_resolve_question(q) for q in questions):
            ask_tool.record_hook_exchange(top, payload, item=_item_here(top))
            if ask_tool.has_ordinary_answer(payload):
                _touch(top, payload)
        else:
            _touch(top, payload)
    return 0


def author(top: Path, key: str) -> dict[str, str] | None:
    """The approval commit's own author, independent of the plan's assignee."""
    def read():
        log = repo.git("log", "--all", "--format=%x00%aN%x00%aE%x00", "-F",
                       "--grep=Approve the plan: ", "--name-only", "--", ".factory/stories", cwd=top).split("\0")[1:]
        found = {}
        for name, email, paths in zip(log[::3], log[1::3], log[2::3]):
            for rel in paths.splitlines():
                found.setdefault(rel, {"name": name, "email": email})
        return found
    return repo.command_fact("board approval authors", top, read).get(repo.state_path(key))


def runner_is_approver(top: Path, key: str, approval: dict[str, Any]) -> bool:
    if login := approval.get("login"):
        return (task.github_login(top) or "").casefold() == login.casefold()
    if not approval or not (person := author(top, key)):
        return False
    # Earlier approvals have no GitHub login. Git already records who approved the plan.
    identity = repo.run("git", "var", "GIT_AUTHOR_IDENT", cwd=top)
    email = re.search(r"<([^<>]+)> \d+ [+-]\d+", identity.stdout)
    return bool(email and email[1].casefold() == person["email"].casefold())


waiting_digest = design.waiting_digest


def last_refusal(top: Path) -> Path:
    """Why the last approval recorded nothing, for `forge next`. Local, never committed."""
    return repo.forge_dir(top) / "approval-refused.txt"


def agy_diagnostic(top: Path) -> Path:
    """Why the last Antigravity PreInvocation failed validation. Local, never committed."""
    return repo.forge_dir(top) / "agy-approval-diag.txt"


def _record_agy_diagnostic(cwd: object, reason: str) -> None:
    if not reason:
        return
    try:
        top = repo.root(cwd if isinstance(cwd, str) and Path(cwd).is_dir() else None)
        agy_diagnostic(top).write_text(reason.strip() + "\n", encoding="utf-8")
    except (repo.Refused, OSError):
        return


def _typed_line(value: object, cwd: object) -> tuple[Path, str, str | None] | None:
    """Ignore prose. Keep a missing or malformed code so the host can explain the refusal."""
    prompt = _text(value)
    prefix = rf"approve[ \t]+({story.KEY.pattern})"
    start = re.match(prefix + r"(?=\s|$)", prompt, re.I | re.ASCII)
    if not start:
        return None
    line = re.fullmatch(prefix + r"[ \t]+([0-9a-f]{6})", prompt, re.I | re.ASCII)
    typed_key = start[1]
    key = typed_key.upper()
    top = repo.root(cwd if isinstance(cwd, str) and Path(cwd).is_dir() else None)
    # A bare lowercase word can be prose ("approve the plan") or a real short story key.
    if not line and typed_key.isalpha() and typed_key.islower() and not any(
            key in story.stories_here(checkout) for checkout in _checkouts(top)):
        return None
    return top, key, line[2].lower() if line else None


def _typed(payload: dict[str, Any]) -> int:
    if os.environ.get("FORGE_WORKER") == "1":
        return 0
    line = _typed_line(payload.get("prompt"), payload.get("cwd"))
    if not line:
        parsed = ask_tool.parse_codex_typed_resolve(payload.get("prompt"))
        if not parsed:
            return 0
        if (os.environ.get("FORGE_RUNNER") == "1" or "agent_id" in payload
                or "agentId" in payload or _antigravity_input(payload)):
            return 0
        cwd = payload.get("cwd")
        try:
            top = repo.root(cwd if isinstance(cwd, str) and Path(cwd).is_dir() else None)
        except repo.Refused:
            return 0
        if ask_tool.record_codex_typed_resolve(top, payload, item=_item_here(top)) is not None:
            tool = f" {parsed['tool']}" if parsed["tool"] else ""
            print(f"Recorded resolve confirmation: {parsed['target']} {parsed['choice']}{tool}.")
        return 0
    top, key, code = line
    try:
        if "agent_id" in payload:
            repo.refuse(REFUSALS["not_owner"])
        if not code:
            repo.refuse(REFUSALS["bad_line"])
        _record_approval(top, payload, "codex", code, "turn_id", key)
    except repo.Refused as refusal:
        reason = str(refusal).partition("\nNext: ")[0]
        last_refusal(top).write_text(reason, encoding="utf-8")
        print(str(refusal) if refusal.entry is REFUSALS["dropped"] else reason)
    else:
        last_refusal(top).unlink(missing_ok=True)
    return 0


def _approve(top: Path, payload: dict[str, Any], tool: str) -> None:
    runtime = "codex" if "turn_id" in payload else "claude"  # ponytail: only Codex payloads carry turn_id
    if tool != TOOLS[runtime]:
        repo.refuse(REFUSALS["wrong_runtime"], tool=tool, runtime=runtime.capitalize())
    if not _completed(payload):
        repo.refuse(REFUSALS["not_completed"])
    digest = _claude_digest(payload) if runtime == "claude" else _codex_digest(payload)
    _record_approval(top, payload, runtime, digest, "tool_use_id")


def _checkouts(top: Path) -> dict[Path, None]:
    return dict.fromkeys([machine.main_checkout(top), *machine.remembered()])


def _antigravity(payload: dict[str, Any]) -> int:
    from forge import agy_approval

    action, reason = agy_approval.inspect(payload, CHOICES)
    cwd = payload.get("cwd")
    if not action:
        _record_agy_diagnostic(cwd, reason)
        return 0
    if not isinstance(cwd, str) or not Path(cwd).is_dir():
        _record_agy_diagnostic(None, "invalid cwd")
        return 0
    typed_key = code = None
    try:
        if action.plan or action.ordinary:
            top = repo.root(cwd)
        else:
            line = _typed_line(action.prompt, cwd)
            if not line:
                return 0
            top, typed_key, code = line
    except repo.Refused:
        return 0
    runtime = "antigravity"
    marker = _marker(runtime, action.session, action.event)
    used = repo.forge_dir(top) / "approvals" / marker
    # A declined or refused action must not approve a later revision on replay.
    used.parent.mkdir(exist_ok=True)
    try:
        used.touch(exist_ok=False)
    except FileExistsError:
        return 0
    if action.ordinary:
        resolve_indices = {
            number
            for number, ex in zip(action.ordinary, action.exchanges)
            if ask_tool.is_resolve_question(ex)
        }
        if resolve_indices:
            ask_tool.record_antigravity_exchange(
                top, action.session, action.event, action.exchanges, item=_item_here(top)
            )
        for number in action.ordinary:
            if number not in resolve_indices:
                _touch(top, {"session_id": action.session, "tool_use_id": f"{action.event}:{number}"})
        agy_diagnostic(top).unlink(missing_ok=True)
        return 0
    output = StringIO()
    try:
        with redirect_stdout(output), redirect_stderr(output):
            if action.plan:
                digest = story.approval_hash(action.plan)
                if not digest:
                    return 0
                match = _match(top, digest, None)
            elif code:
                match = _match(top, code, typed_key)
            else:
                repo.refuse(REFUSALS["bad_line"])
            key, path, digest, state = match
            story_used = repo.forge_dir(path) / "approvals" / marker
            if story_used != used and story_used.exists():
                return 0
            doc = (path / "plans" / f"{key}.md").read_text(encoding="utf-8")
            if story.approval_hash(doc) != digest:
                repo.refuse(REFUSALS["no_match"])
            if action.plan:
                if action.plan.replace("\r\n", "\n").strip() != story.above_builders(doc).strip():
                    repo.refuse(REFUSALS["no_match"])
                if action.choice != CHOICES[0]:
                    if owner_touches.capture(path, key, state, f"approval:{marker}"):
                        repo.write_state(key, state, path)
                    agy_diagnostic(top).unlink(missing_ok=True)
                    return 0
            try:
                folder, read = _eligible(key, path, doc)
            except repo.Refused:
                if action.plan and owner_touches.capture(path, key, state, f"approval:{marker}"):
                    repo.write_state(key, state, path)
                raise
            _save_approval(key, path, doc, digest, state, folder, read, runtime,
                           action.session, action.event, marker, used, story_used)
    except repo.Refused as refusal:
        if action.plan and action.choice != CHOICES[0]:
            return 0
        message = str(refusal)
        last_refusal(top).write_text(message.partition("\nNext: ")[0], encoding="utf-8")
    else:
        last_refusal(top).unlink(missing_ok=True)
        agy_diagnostic(top).unlink(missing_ok=True)
        message = output.getvalue().strip()
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": message}}]}))
    return 0


def _marker(runtime: str, session: str, event: str) -> str:
    return hashlib.sha256(f"{runtime}\0{session}\0{event}".encode("utf-8")).hexdigest()


def _record_approval(top: Path, payload: dict[str, Any], runtime: str, code: str, event_field: str,
                     named_key: str | None = None) -> None:
    if _antigravity_input(payload):
        repo.refuse(REFUSALS["agy_unproven"])
    session, event = _text(payload.get("session_id")), _text(payload.get(event_field))
    if not session or not event:
        repo.refuse(REFUSALS["no_identity"])
    marker = _marker(runtime, session, event)
    chat_used = repo.forge_dir(top) / "approvals" / marker
    if chat_used.exists():
        repo.refuse(REFUSALS["replay"])
    key, path, digest, state = _match(top, code, named_key)
    story_used = repo.forge_dir(path) / "approvals" / marker
    if story_used.exists():
        repo.refuse(REFUSALS["replay"])
    doc = (path / "plans" / f"{key}.md").read_text(encoding="utf-8")
    folder, read = _eligible(key, path, doc)
    _save_approval(key, path, doc, digest, state, folder, read, runtime, session, event,
                   marker, chat_used, story_used)


def _match(top: Path, code: str, named_key: str | None) -> tuple[str, Path, str, dict[str, Any]]:
    matches = []
    dropped = []
    for checkout in _checkouts(top):
        for key, path in story.stories_here(checkout).items():
            if named_key is not None and key != named_key:
                continue
            digest = waiting_digest(key, path, include_dropped=True)
            if digest is None or digest[:len(code)] != code:
                continue
            state = repo.read_state(key, path) or {}
            if state.get("status") == "dropped":
                dropped.append(key)
            else:
                matches.append((key, path, digest, state))
    count = len(matches) + len(dropped)
    if count > 1:
        repo.refuse(REFUSALS["several"], count=count)
    if dropped:
        repo.refuse(REFUSALS["dropped"], key=dropped[0])
    if not matches:
        repo.refuse(REFUSALS["no_match"])
    return matches[0]


def _eligible(key: str, path: Path, doc: str) -> tuple[str | None, dict[str, Any]]:
    folder = design.check(path, doc)
    story.check_read(key, path)
    if repo.is_prototype(path):
        repo.refuse(REFUSALS["no_signoff"])
    notes = story._record(story._text(path / "plans" / f"{key}.read.md"))[0]  # pyright: ignore[reportPrivateUsage] -- shared read-notes parser
    # The round it passed, so the story keeps needing a passing round even if its notes go.
    read = {"round": int(notes.get("round") or 1), "plan_hash": notes["read_hash"]}
    if notes.get("read_at") and notes.get("doc_seen", notes["read_hash"]) == notes["read_hash"]:
        read["read_at"] = notes["read_at"]
    return folder, read


def _save_approval(key: str, path: Path, doc: str, digest: str, state: dict[str, Any],
                   folder: str | None, read: dict[str, Any], runtime: str, session: str, event: str,
                   marker: str, *markers: Path) -> None:
    pinned = repo.config(path)["version"]
    approval = {"by": f"human-via-{runtime.capitalize()}", "at": repo.now(), "hash": digest,
                "runtime": runtime, "session": session, "event": event,
                **read}
    if login := task.github_login(path, warn=False):
        approval["login"] = login
    state.update(status="approved", approval=approval)
    owner_touches.capture(path, key, state, f"approval:{marker}")
    rel = repo.write_state(key, repo.add_step(state, "approved"), path)
    from forge.workflows import read_notes
    _wait_for_claude_read_usage(path, key, read_notes)
    notes_path = path / "plans" / f"{key}.read.md"
    if notes_path.is_file():
        old_notes = story._text(notes_path)  # pyright: ignore[reportPrivateUsage] -- shared read-notes helper
        record, findings = story._record(old_notes)  # pyright: ignore[reportPrivateUsage] -- shared read-notes parser
        updated_record = read_notes.refresh_read_usage(path, key, record, is_story=True)
        if updated_record.get("usage") != record.get("usage"):
            story._write(notes_path, story._notes(updated_record, findings))  # pyright: ignore[reportPrivateUsage] -- shared read-notes writer
    title = _title(doc, key)
    repo.commit_state(f"Approve the plan: {title}", f"plans/{key}.md", f"plans/{key}.read.md", rel,
                      *([folder] if folder else []), top=path)
    for used in dict.fromkeys(markers):
        used.parent.mkdir(exist_ok=True)
        used.write_text(json.dumps(approval), encoding="utf-8")
    if runtime != "terminal":
        print(f"Recorded the approval of {title}.")
    # A version mismatch warns only after the approval is recorded.
    if pinned.removeprefix("v") != __version__:
        from forge.workflows import release_notes

        installed, checkout = f"v{__version__}", machine.main_checkout(path)
        advice = (f"Ask your agent to install Forge {pinned}."
                  if release_notes._key(pinned) > release_notes._key(installed)
                  else f"Ask your agent to upgrade {checkout} to {installed}.")
        print(OTHER_VERSION.format(repo=checkout, pinned=pinned, installed=installed,
                                   advice=advice), file=sys.stderr)
    # Tasks start from origin, so the approval must reach it; a failed push never undoes the approval.
    if repo.run("git", "remote", "get-url", "origin", cwd=path).returncode == 0 and repo.run(
            "git", "push", "-q", "origin", f"story/{key}", cwd=path).returncode:
        print(f"Forge couldn't push story/{key}; run git push origin story/{key} so tasks see "
              "this approval.")
    from forge import file_queue
    for wait in file_queue.check_story_approval(path, key, doc):
        print(wait.message)
    _to_promoted(key, path)


def _wait_for_claude_read_usage(top: Path, key: str, read_notes_mod: Any) -> None:
    """Wait up to six seconds if the final Claude Code native read's usage receipt has not arrived."""
    import time
    from forge.workflows import run_usage
    grill_path = repo._item_file(top, key, ".json", "Grill", create=False)  # pyright: ignore[reportPrivateUsage] -- shared run-record path helper
    if not grill_path.is_file():
        return
    try:
        native = json.loads(grill_path.read_text(encoding="utf-8")).get("native")
    except (OSError, ValueError, AttributeError):
        return
    if not isinstance(native, dict):
        return
    session = native.get("session")
    if not isinstance(session, str) or not session.startswith("claude:"):
        return
    attempt_id = native.get("last_attempt_id")
    if not isinstance(attempt_id, str) or not attempt_id.strip():
        return

    def _has_usage() -> bool:
        receipts = run_usage.attempts(read_notes_mod._raw_item_events(top, key), item=key)
        return any(r.get("attempt_id") == attempt_id and run_usage.has_usage(r) for r in receipts)

    if _has_usage():
        return
    deadline = time.monotonic() + read_notes_mod.READ_HOOK_WAIT_SECONDS
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(read_notes_mod.READ_HOOK_POLL_SECONDS, remaining))
        if _has_usage():
            return


def _to_promoted(key: str, path: Path) -> None:
    """Merge the story branch into a task promoted from a fix, so the approved doc, its notes, the
    story's state and its roadmap entry reach that task's pull request. On any failure, leave the
    task as it was and name the merge to finish."""
    folder = story.worktrees(path).get(f"task/{key}-SPEC")
    state = repo.read_state(f"{key}/SPEC", folder) if folder else None
    if not state or "done_when" not in state:  # only a promoted fix's state has a done-when
        return
    if repo.run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=folder).returncode == 0:
        print(f"{key}/SPEC's folder has a merge in progress, so Forge left it untouched.\n"
              f"Next: in {folder}, finish that merge, then git merge story/{key}")
        return
    merged = repo.run("git", "merge", "-q", "--no-edit", "-m", "Bring in the approved plan",
                      f"story/{key}", cwd=folder)
    if merged.returncode:
        if repo.run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=folder).returncode == 0:
            repo.run("git", "merge", "--abort", cwd=folder)
        print(f"Forge couldn't bring the approved plan into {key}/SPEC's branch.\n"
              f"Next: in {folder}, git merge story/{key}, then forge close {key}/SPEC")


def _completed(payload: dict[str, Any]) -> bool:
    """The call finished: it didn't fail or get cancelled, and any status it gives is a success."""
    response = payload.get("tool_response")
    response = response if isinstance(response, dict) else {}
    if any(part.get("is_error") is True or part.get("cancelled") is True for part in (payload, response)):
        return False
    return response.get("status") is None or _text(response.get("status")).lower() in SUCCESS


def _answered(payload: dict[str, Any]) -> bool:
    """The human answered: the call completed with a response, and a question's response holds an
    answer. A plan that ExitPlanMode completed was accepted by the human."""
    response = payload.get("tool_response")
    if not _completed(payload) or not isinstance(response, dict):
        return False
    if payload.get("tool_name") == "ExitPlanMode":
        return True
    answers = response.get("answers")
    if not isinstance(answers, dict):
        return False
    for answer in answers.values():
        choices = answer.get("answers") if isinstance(answer, dict) else [answer]
        if isinstance(choices, list) and any(isinstance(choice, str) and choice.strip()
                                            for choice in choices):
            return True
    return False


def _claude_digest(payload: dict[str, Any]) -> str:
    """The section hash of the plan text a successful ExitPlanMode showed."""
    response, tool_input = payload.get("tool_response"), payload.get("tool_input")
    if not isinstance(response, dict):
        repo.refuse(REFUSALS["unsupported"])
    plan = tool_input.get("plan") if isinstance(tool_input, dict) else None
    if plan is None:  # a no-argument ExitPlanMode has the plan only in its response
        plan = response.get("plan")
    documented = response.get("plan") == plan and isinstance(response.get("isAgent"), bool)
    if not isinstance(plan, str) or not plan or (response.get("status") is None and not documented):
        repo.refuse(REFUSALS["unsupported"])
    digest = story.approval_hash(plan)
    if digest is None:
        repo.refuse(REFUSALS["no_match"])
    return digest


def _codex_digest(payload: dict[str, Any]) -> str:
    """The digest a completed Codex approval question carries in its id, when it follows the contract."""
    tool_input, response = payload.get("tool_input"), payload.get("tool_response")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    answers = response.get("answers") if isinstance(response, dict) else None
    if (payload.get("async") is True or not isinstance(questions, list) or len(questions) != 1
            or not isinstance(questions[0], dict) or not isinstance(answers, dict)):
        repo.refuse(REFUSALS["unsupported"])
    question = questions[0]
    qid = _text(question.get("id"))
    match = re.fullmatch(r"approve_plan_([0-9a-f]{64})", qid)
    options = question.get("options")
    labels = ([option.get("label") if isinstance(option, dict) else option for option in options]
              if isinstance(options, list) else None)
    if (match is None or labels != CHOICES or _text(question.get("question")) != "Approve this plan?"
            or _text(question.get("header")) != "Approve plan" or set(answers) != {qid}):
        repo.refuse(REFUSALS["unsupported"])
    chosen = answers[qid].get("answers") if isinstance(answers[qid], dict) else None
    if not isinstance(chosen, list) or len(chosen) != 1 or not isinstance(chosen[0], str):
        repo.refuse(REFUSALS["unsupported"])
    if chosen[0] != "Approve plan":
        repo.refuse(REFUSALS["not_approved"], answer=chosen[0])
    return match[1]


def _asks_approval(payload: dict[str, Any]) -> bool:
    tool_input = payload.get("tool_input")
    questions = tool_input.get("questions") if isinstance(tool_input, dict) else None
    return isinstance(questions, list) and any(
        isinstance(question, dict) and _text(question.get("id")).startswith("approve_plan_")
        for question in questions)


def _touch(top: Path, payload: dict[str, Any]) -> None:
    """Add a human touch to the story, task or fix this checkout works on; elsewhere, nothing."""
    item = _item_here(top)
    state = repo.read_state(item, top) if item else None
    if state is None or (story.KEY.fullmatch(item) and state.get("status") == "dropped"):
        return
    session, event = _text(payload.get("session_id")), _text(payload.get("tool_use_id"))
    if not session or not event:
        return
    owner_touches.capture(top, item, state, f"question:{session}:{event}")
    repo.write_state(item, state, top)


def _item_here(top: Path) -> str:
    kind, _, name = repo.current_branch(top).partition("/")
    if kind == "task":  # KEY and TASK both hold hyphens, so match the task state files here
        return next((f"{path.parent.parent.name}/{path.stem}"
                     for path in (top / ".factory" / "stories").glob("*/tasks/*.json")
                     if f"{path.parent.parent.name}-{path.stem}" == name), "")
    ok = {"story": story.KEY, "fix": re.compile(r"[a-z0-9][a-z0-9-]*")}.get(kind)
    return name if ok and ok.fullmatch(name) else ""


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


COMMANDS = [{
    "words": "story approve", "run": "terminal", "changes_state": True,
    "help": "Read and approve the current story plan in your own terminal",
    "args": [(["item"], {"metavar": "KEY"})], "position": 71,
    "listing": "| `forge story approve <KEY>` | Read and approve the current story plan in your own terminal |",
}, {
    "words": "hook approval", "run": "hook", "changes_state": True,
    "help": "After a plan or question tool: record approvals and count human touches",
    "args": [], "position": 250,
    "listing": "| `forge hook approval` | After the plan and question tools: records approvals and counts human touches |",
}]
