"""Native agent usage collection for Claude Code SubagentStop and Codex replay."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from forge.workflows import codex_records as codex, repo_runtime as repo, run_usage

COMMANDS = [{
    "words": "hook usage",
    "run": "hook",
    "changes_state": False,
    "position": 265,
    "help": "Record native Claude Code subagent usage without blocking the agent",
    "args": [],
    "listing": "| `forge hook usage` | Records native Claude Code subagent usage in the background |",
}]

AMBIGUOUS_BILLING_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "ANTHROPIC_VERTEX_BASE_URL",
    "ANTHROPIC_FOUNDRY_BASE_URL",
)
BILLING_TIMEOUT_SECONDS = 5.0
CODEX_REPLAY_TIMEOUT_SECONDS = 15.0
CODEX_REPLAY_WAIT_SECONDS = 3.0
STOP_TTL_SECONDS = 24 * 60 * 60


def claude_host_session_id() -> str | None:
    """Return the coordinating Claude Code session id when exposed by the host."""
    return _clean_text(os.environ.get("CLAUDE_CODE_SESSION_ID"))


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _stops_dir(top: Path) -> Path:
    return repo.forge_dir(top) / "native-stops"


def _stops_lock(top: Path) -> Path:
    return _stops_dir(top) / ".lock"


def _stop_file(top: Path, agent_id: str) -> Path:
    digest = hashlib.sha256(agent_id.encode("utf-8")).hexdigest()
    return _stops_dir(top) / f"{digest}.json"


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _is_env_set(name: str) -> bool:
    return bool((os.environ.get(name) or "").strip())


def claude_billing(cwd: Path | None = None) -> str:
    """Query `claude auth status --json` and classify confirmed first-party billing only."""
    if any(_is_env_set(name) for name in AMBIGUOUS_BILLING_ENV):
        return "unknown"
    exe = shutil.which("claude")
    if not exe:
        return "unknown"
    try:
        done = subprocess.run(
            [exe, "auth", "status", "--json"],
            cwd=str(cwd) if cwd and cwd.is_dir() else None,
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=BILLING_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if done.returncode != 0:
        return "unknown"
    try:
        status = json.loads(done.stdout)
    except (ValueError, TypeError):
        return "unknown"
    if not isinstance(status, dict):
        return "unknown"
    if status.get("loggedIn") is not True or status.get("apiProvider") != "firstParty":
        return "unknown"
    method = status.get("authMethod")
    if method == "claude.ai":
        return "plan"
    if method == "api_key":
        return "api_key"
    return "unknown"


def _response_output(tokens: dict[str, int | None]) -> int:
    value = tokens.get("output_tokens")
    return value if type(value) is int else -1


def read_claude_transcript(
    agent_transcript_path: Any,
    *,
    parent_transcript_path: Any = None,
) -> dict[str, Any]:
    """Read a Claude Code subagent JSONL transcript, deduplicating by provider response id.

    Never returns raw transcript text or host file paths.
    """
    agent_path = _clean_text(agent_transcript_path)
    parent_path = _clean_text(parent_transcript_path)
    if not agent_path or (parent_path and agent_path == parent_path):
        return {"readable": False, "responses": {}, "model": None}
    path = Path(agent_path)
    try:
        resolved_agent = path.resolve()
        if parent_path and resolved_agent == Path(parent_path).resolve():
            return {"readable": False, "responses": {}, "model": None}
        if not resolved_agent.is_file():
            return {"readable": False, "responses": {}, "model": None}
        text = resolved_agent.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"readable": False, "responses": {}, "model": None}

    responses: dict[str, dict[str, int | None]] = {}
    last_model: str | None = None
    for idx, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("type") not in (None, "assistant"):
            continue
        message = entry.get("message")
        if not isinstance(message, dict):
            continue
        model = _clean_text(message.get("model"))
        if model and model != "<synthetic>":
            last_model = model
        usage = message.get("usage")
        if not isinstance(usage, dict) or not usage:
            continue
        normalized = run_usage.claude_tokens(usage)
        if not run_usage.has_usage(normalized):
            continue
        key = (
            _clean_text(message.get("id"))
            or _clean_text(entry.get("requestId"))
            or _clean_text(entry.get("uuid"))
            or f"line:{idx}"
        )
        previous = responses.get(key)
        if previous is None or _response_output(normalized) >= _response_output(previous):
            responses[key] = normalized
    return {"readable": True, "responses": responses, "model": last_model}


def _delta_from_responses(
    responses: dict[str, dict[str, int | None]],
    *,
    is_resumed: bool,
    baseline_ids: list[str] | None,
) -> tuple[dict[str, int | None], list[str] | None]:
    if not responses:
        return run_usage.empty_tokens(), None
    if is_resumed and baseline_ids is None:
        # Leave this resumed attempt unknown, but record current ids to baseline the next round.
        return run_usage.empty_tokens(), sorted(responses.keys())
    seen = set(baseline_ids or ())
    new_keys = [key for key in responses if key not in seen]
    tokens = run_usage._sum_tokens(responses[key] for key in new_keys) if new_keys else run_usage.empty_tokens()
    merged_ids = sorted(seen | set(responses.keys()))
    return tokens, merged_ids


def _item_records(top: Path) -> list[tuple[Path, str, str, dict[str, Any]]]:
    """Return (path, item_key, activity, record_dict) for existing native thread records."""
    found: list[tuple[Path, str, str, dict[str, Any]]] = []
    threads = repo.forge_dir(top) / "threads"
    for folder, activity in (("fix", "build"), ("task", "build"), ("read", "read")):
        directory = threads / folder
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.json")):
            data = _read_json(path)
            if not data:
                continue
            item_key = path.relative_to(directory).with_suffix("").as_posix()
            pending = data.get("pending")
            if isinstance(pending, dict):
                entry = pending.get("entry")
                if isinstance(entry, dict) and _clean_text(entry.get("item")):
                    item_key = str(entry["item"])
            found.append((path, item_key, activity, data))
    return found


def _is_claude_session(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("claude:")


def _is_codex_session(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("codex:")


def _offer_matches_session(pending: dict[str, Any], session_id: str | None) -> bool:
    """Match a SubagentStop session_id to the pending offer's recorded host session when known."""
    offer_session = _clean_text(pending.get("host_session_id"))
    if offer_session:
        return bool(session_id) and session_id == offer_session
    return True


def _eligible_fresh_offers(
    top: Path,
    session_id: str | None,
    records: list[tuple[Path, str, str, dict[str, Any]]] | None = None,
) -> list[tuple[Path, str, str, str]]:
    """Return (path, item, activity, attempt_id) for unbound Claude pending offers matching session_id."""
    found: list[tuple[Path, str, str, str]] = []
    for path, item, activity, data in (records if records is not None else _item_records(top)):
        pending = data.get("pending")
        if not isinstance(pending, dict) or pending.get("subagent"):
            continue
        if not _is_claude_session(pending.get("session")):
            continue
        if not _offer_matches_session(pending, session_id):
            continue
        attempt_id = _clean_text(pending.get("attempt_id"))
        if attempt_id:
            found.append((path, item, activity, attempt_id))
    return found


def _active_pending_attempt_ids(
    top: Path,
    records: list[tuple[Path, str, str, dict[str, Any]]] | None = None,
    *,
    exclude_attempt_id: str | None = None,
) -> set[str]:
    active: set[str] = set()
    for _path, _item, _activity, data in (records if records is not None else _item_records(top)):
        pending = data.get("pending")
        if not isinstance(pending, dict) or pending.get("subagent"):
            continue
        if not _is_claude_session(pending.get("session")):
            continue
        attempt_id = _clean_text(pending.get("attempt_id"))
        if attempt_id and attempt_id != exclude_attempt_id:
            active.add(attempt_id)
    return active


def _find_claude_matches(
    top: Path,
    agent_id: str,
    records: list[tuple[Path, str, str, dict[str, Any]]] | None = None,
) -> list[tuple[str, Path, str, str, dict[str, Any]]]:
    """Return matching pending or completed Forge items for agent_id."""
    all_records = records if records is not None else _item_records(top)
    pending_matches: list[tuple[str, Path, str, str, dict[str, Any]]] = []
    completed_matches: list[tuple[str, Path, str, str, dict[str, Any]]] = []
    for path, item, activity, data in all_records:
        pending = data.get("pending")
        if isinstance(pending, dict) and agent_id in (pending.get("subagent"), pending.get("expected_subagent")):
            pending_matches.append(("pending", path, item, activity, data))
            continue
        native = data.get("native")
        if isinstance(native, dict) and native.get("subagent") == agent_id and native.get("last_attempt_id"):
            completed_matches.append(("completed", path, item, activity, data))
    return pending_matches or completed_matches


def _emit_receipt(
    top: Path,
    *,
    item: str,
    activity: str,
    attempt_id: str,
    run_id: str | None = None,
    round_number: int | None = None,
    family: str | None = None,
    model: str | None = None,
    starter_name: str | None = None,
    billing: str = "unknown",
    started_at: str | None = None,
    ended_at: str | None = None,
    duration_seconds: float | None = None,
    status: str = "completed",
    role: str = "primary",
    thread_id: str | None = None,
    tokens: dict[str, int | None] | None = None,
) -> None:
    receipt = run_usage.build_receipt(
        item,
        activity,
        attempt_id=attempt_id,
        run_id=run_id,
        family=family,
        model=model,
        starter_name=starter_name,
        billing=billing,
        started_at=started_at,
        ended_at=ended_at,
        duration_seconds=duration_seconds,
        status=status,
        role=role,
        thread_id=thread_id,
        tokens=tokens,
    )
    run_usage.record_attempt(top, receipt, round_number=round_number)


def _baseline_for(
    data: dict[str, Any],
    key: str,
    agent_id: str,
    *,
    expected_attempt_id: str | None,
) -> list[str] | None:
    if not expected_attempt_id:
        return None
    stored = data.get(key)
    entry = stored.get(agent_id) if isinstance(stored, dict) else None
    if isinstance(entry, dict) and entry.get("attempt_id") == expected_attempt_id:
        ids = entry.get("ids")
        if isinstance(ids, list):
            return [item for item in ids if isinstance(item, str)]
    return None


def _codex_baseline_for(
    data: dict[str, Any],
    child_id: str,
    *,
    expected_attempt_id: str | None,
) -> dict[str, int] | None:
    if not expected_attempt_id:
        return None
    stored = data.get("codex_baselines")
    entry = stored.get(child_id) if isinstance(stored, dict) else None
    if isinstance(entry, dict) and entry.get("attempt_id") == expected_attempt_id:
        total = entry.get("total")
        if isinstance(total, dict):
            return {k: v for k, v in total.items() if type(v) is int and v >= 0}
    return None


def _prune_claude_stops_locked(top: Path, active_attempt_ids: set[str]) -> None:
    directory = _stops_dir(top)
    if not directory.is_dir():
        return
    now = time.time()
    for path in directory.glob("*.json"):
        data = _read_json(path)
        if data is None:
            path.unlink(missing_ok=True)
            continue
        created_at = data.get("created_at")
        if type(created_at) not in (int, float) or now - float(created_at) > STOP_TTL_SECONDS:
            path.unlink(missing_ok=True)
            continue
        offer_ids = data.get("offer_attempt_ids")
        if not isinstance(offer_ids, list) or not any(
            isinstance(oid, str) and oid in active_attempt_ids for oid in offer_ids
        ):
            path.unlink(missing_ok=True)


def _unlink_stop_file(top: Path, agent_id: str) -> None:
    stops_dir = _stops_dir(top)
    if not stops_dir.is_dir():
        return
    with codex._one_at_a_time(_stops_lock(top)):
        _stop_file(top, agent_id).unlink(missing_ok=True)


def _reconcile_claude_stop_locked(
    top: Path,
    path: Path,
    item: str,
    activity: str,
    data: dict[str, Any],
    *,
    agent_id: str,
    parsed: dict[str, Any],
    billing: str,
    target_attempt_id: str | None = None,
) -> bool:
    """Apply a collected Claude SubagentStop to a specific pending or completed attempt under its item lock."""
    baselines = dict(data.get("native_seen_ids") or {})
    pending = data.get("pending")
    pending_attempt_id = _clean_text(pending.get("attempt_id")) if isinstance(pending, dict) else None
    if (
        isinstance(pending, dict)
        and agent_id in (pending.get("subagent"), pending.get("expected_subagent"))
        and (target_attempt_id is None or pending_attempt_id == target_attempt_id)
    ):
        expected_subagent = pending.get("expected_subagent")
        is_resumed = bool(pending.get("is_resumed")) and (
            not expected_subagent or expected_subagent == agent_id
        )
        baseline_ids = _baseline_for(
            data, "native_seen_ids", agent_id,
            expected_attempt_id=_clean_text(pending.get("previous_attempt_id")),
        )
        tokens, new_baseline = _delta_from_responses(
            parsed["responses"], is_resumed=is_resumed, baseline_ids=baseline_ids,
        )
        attempt_id = pending_attempt_id or run_usage.new_attempt_id()
        result = pending.get("result") or {}
        round_number = result.get("round") if type(result.get("round")) is int else None
        _emit_receipt(
            top,
            item=item,
            activity=activity,
            attempt_id=attempt_id,
            run_id=_clean_text(pending.get("run_id")),
            round_number=round_number,
            family="claude",
            model=parsed.get("model") or _clean_text((pending.get("model") or {}).get("model")),
            starter_name=run_usage.starter(top),
            billing=billing,
            started_at=_clean_text(pending.get("at") or result.get("run_started_at")),
            status="completed",
            role="primary",
            thread_id=agent_id,
            tokens=tokens,
        )
        if new_baseline is not None:
            baselines[agent_id] = {"attempt_id": attempt_id, "ids": new_baseline}
        pending_update = {**pending, "attempt_id": attempt_id, "usage_recorded": True}
        codex._record(path, pending=pending_update, native_seen_ids=baselines)
        return True

    # Completed: handback ran before SubagentStop finished (or while billing probe ran).
    native = data.get("native")
    if not isinstance(native, dict) or native.get("subagent") != agent_id:
        return False
    attempt_id = _clean_text(native.get("last_attempt_id"))
    if not attempt_id or (target_attempt_id is not None and attempt_id != target_attempt_id):
        return False
    is_resumed = bool(native.get("last_is_resumed"))
    baseline_ids = _baseline_for(
        data, "native_seen_ids", agent_id,
        expected_attempt_id=_clean_text(native.get("last_previous_attempt_id")),
    )
    tokens, new_baseline = _delta_from_responses(
        parsed["responses"], is_resumed=is_resumed, baseline_ids=baseline_ids,
    )
    round_number = native.get("last_round") if type(native.get("last_round")) is int else None
    _emit_receipt(
        top,
        item=item,
        activity=activity,
        attempt_id=attempt_id,
        run_id=_clean_text(native.get("last_run_id")),
        round_number=round_number,
        family="claude",
        model=parsed.get("model") or _clean_text(native.get("last_model")),
        starter_name=run_usage.starter(top),
        billing=billing,
        started_at=_clean_text(native.get("last_started_at")),
        ended_at=_clean_text(native.get("last_ended_at")),
        status=_clean_text(native.get("last_status")) or "completed",
        role="primary",
        thread_id=agent_id,
        tokens=tokens,
    )
    existing = baselines.get(agent_id)
    owned_by_newer_pending = (
        pending_attempt_id is not None
        and pending_attempt_id != attempt_id
        and isinstance(existing, dict)
        and existing.get("attempt_id") == pending_attempt_id
    )
    if new_baseline is not None and not owned_by_newer_pending:
        baselines[agent_id] = {"attempt_id": attempt_id, "ids": new_baseline}
    codex._record(path, native_seen_ids=baselines)
    return True


def _match_target_attempt_id(kind: str, data: dict[str, Any]) -> str | None:
    if kind == "pending":
        pending = data.get("pending")
        return _clean_text(pending.get("attempt_id")) if isinstance(pending, dict) else None
    native = data.get("native")
    return _clean_text(native.get("last_attempt_id")) if isinstance(native, dict) else None


def record_claude_stop(payload: dict[str, Any]) -> None:
    """Process a Claude Code SubagentStop payload without failing the subagent."""
    agent_id = _clean_text(payload.get("agent_id"))
    session_id = _clean_text(payload.get("session_id"))
    if not agent_id or (session_id and agent_id == session_id):
        return
    cwd_text = _clean_text(payload.get("cwd"))
    cwd = Path(cwd_text) if cwd_text else None
    try:
        top = repo.root(cwd) if cwd and cwd.is_dir() else repo.root()
    except (repo.Refused, OSError, subprocess.SubprocessError):
        return

    records = _item_records(top)
    original_matches = [
        (path, item, activity, _match_target_attempt_id(kind, data))
        for kind, path, item, activity, data in _find_claude_matches(top, agent_id, records)
    ]
    original_eligible = _eligible_fresh_offers(top, session_id, records) if not original_matches else []
    if not original_matches and not original_eligible:
        if _stops_dir(top).is_dir():
            with codex._one_at_a_time(_stops_lock(top)):
                _prune_claude_stops_locked(top, _active_pending_attempt_ids(top, records))
        return

    parsed = read_claude_transcript(
        payload.get("agent_transcript_path"),
        parent_transcript_path=payload.get("transcript_path"),
    )
    billing = claude_billing(cwd if cwd and cwd.is_dir() else top)

    # Reconcile only against the attempt identities captured before collection so a round
    # handed back and resumed while the billing probe ran cannot steal this stop's receipt.
    if original_matches:
        for cand_path, cand_item, cand_activity, cand_attempt_id in original_matches:
            with codex._one_at_a_time(cand_path.with_suffix(".lock")):
                data = codex._json(cand_path)
                if _reconcile_claude_stop_locked(
                    top, cand_path, cand_item, cand_activity, data,
                    agent_id=agent_id, parsed=parsed, billing=billing,
                    target_attempt_id=cand_attempt_id,
                ):
                    _unlink_stop_file(top, agent_id)
                    return
        if _stops_dir(top).is_dir():
            with codex._one_at_a_time(_stops_lock(top)):
                _prune_claude_stops_locked(top, _active_pending_attempt_ids(top))
        return

    # Fresh pending subagent: stash compact parsed summary scoped to original eligible offers.
    offer_attempt_ids = sorted({attempt_id for _p, _i, _a, attempt_id in original_eligible})
    stops_dir = _stops_dir(top)
    stops_dir.mkdir(parents=True, exist_ok=True)
    with codex._one_at_a_time(_stops_lock(top)):
        _prune_claude_stops_locked(top, _active_pending_attempt_ids(top))
        _write_json_atomic(_stop_file(top, agent_id), {
            "agent_id": agent_id,
            "session_id": session_id,
            "offer_attempt_ids": offer_attempt_ids,
            "created_at": time.time(),
            "readable": parsed["readable"],
            "responses": parsed["responses"],
            "model": parsed["model"],
            "billing": billing,
        })

    # Re-check only the original eligible items under their own locks (preserving item -> stops
    # lock order) in case handback finished during collection or right before writing the stash.
    for cand_path, cand_item, cand_activity, cand_attempt_id in original_eligible:
        with codex._one_at_a_time(cand_path.with_suffix(".lock")):
            data = codex._json(cand_path)
            if _reconcile_claude_stop_locked(
                top, cand_path, cand_item, cand_activity, data,
                agent_id=agent_id, parsed=parsed, billing=billing,
                target_attempt_id=cand_attempt_id,
            ):
                _unlink_stop_file(top, agent_id)
                return
    with codex._one_at_a_time(_stops_lock(top)):
        _prune_claude_stops_locked(top, _active_pending_attempt_ids(top))


def consume_claude_stop(
    top: Path,
    agent_id: str,
    *,
    attempt_id: str | None = None,
    exclude_attempt_id: str | None = None,
) -> dict[str, Any] | None:
    """Read and remove a stashed Claude Code SubagentStop snapshot for agent_id."""
    stops_dir = _stops_dir(top)
    if not stops_dir.is_dir():
        return None
    with codex._one_at_a_time(_stops_lock(top)):
        path = _stop_file(top, agent_id)
        data = _read_json(path)
        offer_ids = data.get("offer_attempt_ids") if isinstance(data, dict) else None
        if (
            data is not None
            and attempt_id
            and isinstance(offer_ids, list)
            and attempt_id not in offer_ids
        ):
            _prune_claude_stops_locked(
                top, _active_pending_attempt_ids(top, exclude_attempt_id=exclude_attempt_id),
            )
            return None
        if data is not None:
            path.unlink(missing_ok=True)
        _prune_claude_stops_locked(
            top, _active_pending_attempt_ids(top, exclude_attempt_id=exclude_attempt_id),
        )
        return data


def _codex_delta(
    snapshot: dict[str, int] | None,
    baseline: dict[str, int] | None,
    *,
    is_resumed: bool,
) -> dict[str, int | None]:
    if not snapshot:
        return run_usage.empty_tokens()
    if is_resumed and baseline is None:
        return run_usage.empty_tokens()
    base = baseline or {}
    delta: dict[str, int] = {}
    for key, value in snapshot.items():
        if type(value) is not int or value < 0:
            continue
        prior = base.get(key, 0)
        if type(prior) is not int or prior < 0 or value < prior:
            return run_usage.empty_tokens()
        delta[key] = value - prior
    return run_usage.codex_tokens(delta) if delta else run_usage.empty_tokens()


def _codex_app_server_cmd() -> list[str] | None:
    if configured := _clean_text(os.environ.get("CODEX_BIN")):
        return [configured]
    if exe := shutil.which("codex"):
        return [exe, "app-server"]
    return None


def codex_child_usage(
    top: Path,
    child_id: str,
    *,
    baseline: dict[str, int] | None,
    is_resumed: bool,
    model_hint: str | None = None,
) -> dict[str, Any]:
    """Read a Codex child thread's replayed usage via thread/resume with no turn/start."""
    empty = {
        "tokens": run_usage.empty_tokens(),
        "billing": "unknown",
        "model": model_hint,
        "snapshot": None,
    }
    parent_thread = _clean_text(os.environ.get("CODEX_THREAD_ID"))
    if not child_id or (parent_thread and child_id == parent_thread):
        return empty
    cmd = _codex_app_server_cmd()
    if not cmd:
        return empty
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(top),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=(os.name != "nt"),
        )
    except OSError:
        return empty

    state: dict[str, Any] = {
        "account": None,
        "auth_mode": None,
        "snapshot": {},
        "model": None,
        "replies": {},
    }
    reply_events = {1: threading.Event(), 2: threading.Event(), 3: threading.Event()}
    replay_done = threading.Event()

    def _read_stdout() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not isinstance(msg, dict):
                    continue
                if "id" in msg and msg["id"] in reply_events:
                    state["replies"][msg["id"]] = msg
                    reply_events[msg["id"]].set()
                    continue
                method = msg.get("method")
                params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
                if method == "thread/tokenUsage/updated" and params.get("threadId") == child_id:
                    total = (params.get("tokenUsage") or {}).get("total")
                    if isinstance(total, dict):
                        for key, value in total.items():
                            if type(value) is int and value >= 0:
                                state["snapshot"][key] = value
                        if state["snapshot"]:
                            replay_done.set()
                elif method == "account/updated":
                    mode = params.get("authMode")
                    if isinstance(mode, str):
                        state["auth_mode"] = mode
        finally:
            replay_done.set()

    reader = threading.Thread(target=_read_stdout, daemon=True)
    reader.start()

    def _send(payload: dict[str, Any]) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()

    deadline = time.monotonic() + CODEX_REPLAY_TIMEOUT_SECONDS
    try:
        _send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"clientInfo": {"name": "forge", "version": "1"}}})
        if not reply_events[1].wait(timeout=max(0.1, deadline - time.monotonic())):
            return empty
        _send({"jsonrpc": "2.0", "method": "initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": "account/read", "params": {"refreshToken": False}})
        if reply_events[2].wait(timeout=max(0.1, deadline - time.monotonic())):
            acct_reply = state["replies"].get(2) or {}
            if isinstance(acct_reply.get("result"), dict):
                state["account"] = acct_reply["result"].get("account")
        _send({"jsonrpc": "2.0", "id": 3, "method": "thread/resume", "params": {"threadId": child_id}})
        if reply_events[3].wait(timeout=max(0.1, deadline - time.monotonic())):
            resumed = (state["replies"].get(3) or {}).get("result")
            if isinstance(resumed, dict):
                model = resumed.get("model")
                if not model and isinstance(resumed.get("thread"), dict):
                    model = resumed["thread"].get("model")
                if isinstance(model, str) and model:
                    state["model"] = model
            # Codex sends thread/tokenUsage/updated after the thread/resume response.
            wait_budget = min(CODEX_REPLAY_WAIT_SECONDS, max(0.0, deadline - time.monotonic()))
            if wait_budget > 0 and not replay_done.is_set():
                replay_done.wait(timeout=wait_budget)
    except OSError:
        return empty
    finally:
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
            proc.wait(timeout=2.0)
        reader.join(timeout=1.0)

    snapshot = state["snapshot"] or None
    tokens = _codex_delta(snapshot, baseline, is_resumed=is_resumed)
    return {
        "tokens": tokens,
        "billing": run_usage.normalize_codex_billing(account=state["account"], auth_mode=state["auth_mode"]),
        "model": _clean_text(state["model"]) or model_hint,
        "snapshot": snapshot,
    }


def record_handback_usage(
    top: Path,
    path: Path,
    item: str,
    activity: str,
    pending: dict[str, Any],
    *,
    subagent: str,
    outcome: str,
    model_hint: str | None = None,
    started_at: str | None = None,
    ended_at: str | None = None,
) -> dict[str, Any]:
    """Record a native attempt receipt during forge handback, returning metadata for data['native']."""
    session = _clean_text(pending.get("session")) or ""
    result = pending.get("result") or {}
    round_number = result.get("round") if type(result.get("round")) is int else None
    attempt_id = _clean_text(pending.get("attempt_id")) or run_usage.new_attempt_id()
    run_id = _clean_text(pending.get("run_id"))
    expected_subagent = pending.get("expected_subagent")
    previous_attempt_id = _clean_text(pending.get("previous_attempt_id")) if (
        not expected_subagent or expected_subagent == subagent
    ) else None
    is_resumed = bool(pending.get("is_resumed")) and (
        not expected_subagent or expected_subagent == subagent
    )
    now_ended = ended_at or repo.now()
    started = started_at or _clean_text(pending.get("at") or result.get("run_started_at"))
    data = codex._json(path)
    tokens: dict[str, int | None] = run_usage.empty_tokens()
    billing = "unknown"
    model = _clean_text(model_hint)
    family = "codex" if _is_codex_session(session) else "claude" if _is_claude_session(session) else None

    if _is_claude_session(session):
        stashed = consume_claude_stop(
            top, subagent, attempt_id=attempt_id, exclude_attempt_id=attempt_id,
        )
        if stashed is not None:
            baselines = dict(data.get("native_seen_ids") or {})
            baseline_ids = _baseline_for(
                data, "native_seen_ids", subagent, expected_attempt_id=previous_attempt_id,
            )
            responses = stashed.get("responses") if isinstance(stashed.get("responses"), dict) else {}
            tokens, new_baseline = _delta_from_responses(
                responses, is_resumed=is_resumed, baseline_ids=baseline_ids,
            )
            billing = run_usage.normalize_billing(stashed.get("billing"))
            model = _clean_text(stashed.get("model")) or model
            if new_baseline is not None:
                baselines[subagent] = {"attempt_id": attempt_id, "ids": new_baseline}
                codex._record(path, native_seen_ids=baselines)
    elif _is_codex_session(session):
        baselines = dict(data.get("codex_baselines") or {})
        baseline = _codex_baseline_for(
            data, subagent, expected_attempt_id=previous_attempt_id,
        )
        replayed = codex_child_usage(
            top, subagent, baseline=baseline, is_resumed=is_resumed, model_hint=model,
        )
        tokens = replayed["tokens"]
        billing = replayed["billing"]
        model = replayed["model"] or model
        if replayed["snapshot"] is not None:
            baselines[subagent] = {"attempt_id": attempt_id, "total": replayed["snapshot"]}
            codex._record(path, codex_baselines=baselines)

    _emit_receipt(
        top,
        item=item,
        activity=activity,
        attempt_id=attempt_id,
        run_id=run_id,
        round_number=round_number,
        family=family,
        model=model,
        starter_name=run_usage.starter(top),
        billing=billing,
        started_at=started,
        ended_at=now_ended,
        status=outcome,
        role="primary",
        thread_id=subagent,
        tokens=tokens,
    )
    return {
        "last_attempt_id": attempt_id,
        "last_previous_attempt_id": previous_attempt_id,
        "last_run_id": run_id,
        "last_round": round_number,
        "last_model": model,
        "last_started_at": started,
        "last_ended_at": now_ended,
        "last_status": outcome,
        "last_is_resumed": is_resumed,
    }


def record_cancel_usage(
    top: Path,
    item: str,
    activity: str,
    pending: dict[str, Any],
    *,
    path: Path | None = None,
) -> None:
    """Keep a receipt with unknown usage when a native run is cancelled."""
    session = _clean_text(pending.get("session")) or ""
    family = "codex" if _is_codex_session(session) else "claude" if _is_claude_session(session) else None
    result = pending.get("result") or {}
    attempt_id = _clean_text(pending.get("attempt_id")) or run_usage.new_attempt_id()
    round_number = result.get("round") if type(result.get("round")) is int else None
    model_info = pending.get("model")
    model = _clean_text(model_info.get("model")) if isinstance(model_info, dict) else None
    _emit_receipt(
        top,
        item=item,
        activity=activity,
        attempt_id=attempt_id,
        run_id=_clean_text(pending.get("run_id")),
        round_number=round_number,
        family=family,
        model=model,
        starter_name=run_usage.starter(top),
        billing="unknown",
        started_at=_clean_text(pending.get("at") or result.get("run_started_at")),
        ended_at=repo.now(),
        status="interrupted",
        role="primary",
        thread_id=_clean_text(pending.get("subagent")),
        tokens=run_usage.empty_tokens(),
    )
    if path is not None and pending.get("is_resumed"):
        agent = _clean_text(pending.get("subagent")) or _clean_text(pending.get("expected_subagent"))
        if agent:
            data = codex._json(path)
            updates: dict[str, Any] = {}
            seen = dict(data.get("native_seen_ids") or {})
            if seen.pop(agent, None) is not None:
                updates["native_seen_ids"] = seen
            cb = dict(data.get("codex_baselines") or {})
            if cb.pop(agent, None) is not None:
                updates["codex_baselines"] = cb
            if updates:
                codex._record(path, **updates)
    if _stops_dir(top).is_dir():
        with codex._one_at_a_time(_stops_lock(top)):
            _prune_claude_stops_locked(top, _active_pending_attempt_ids(top, exclude_attempt_id=attempt_id))


def hook(_args: Any) -> int:
    """Entry point for `forge hook usage`: always exits 0 with empty stdout."""
    try:
        raw = sys.stdin.read()
    except (OSError, UnicodeDecodeError):
        return 0
    if not raw or not raw.strip():
        return 0
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        return 0
    if not isinstance(payload, dict):
        return 0
    if payload.get("session_id") == "forge-doctor":
        return 0
    if payload.get("hook_event_name") not in (None, "SubagentStop"):
        return 0
    try:
        record_claude_stop(payload)
    except Exception:
        return 0
    return 0
