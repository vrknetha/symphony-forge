"""Token and duration receipt contract stored in the Forge event log."""
from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from forge.workflows import repo_runtime as repo

EVENT = "usage attempt"
ACTIVITIES = ("build", "read", "review")
BILLING_MODES = ("plan", "api_key", "unknown")
CLAUDE_API_KEY_SOURCES = frozenset({"ANTHROPIC_API_KEY", "apiKeyHelper", "/login managed key"})
MAX_TOKENS = (1 << 53) - 1
MAX_DURATION_SECONDS = 315_360_000  # 10 years, matching Forge's duration bound.
TOKEN_FIELDS = (
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
)
TERMINAL_STATUSES = frozenset({"completed", "failed", "interrupted"})
LEGACY_RUN_ACTIVITIES = {"work": "build", "worker": "build", "review": "review", "read": "read"}


def valid_tokens(value: Any) -> int | None:
    """Return an exact non-negative integer within JS safe range, else None."""
    return value if type(value) is int and 0 <= value <= MAX_TOKENS else None


def valid_duration(value: Any) -> float | None:
    """Return a non-negative duration in seconds within Forge's limit, else None."""
    if type(value) not in (int, float) or value < 0 or value > MAX_DURATION_SECONDS:
        return None
    return round(float(value), 3)


def normalize_billing(value: Any) -> str:
    """Persist only the confirmed billing category: plan, api_key or unknown."""
    return value if isinstance(value, str) and value in BILLING_MODES else "unknown"


def normalize_codex_billing(account: Any = None, auth_mode: Any = None) -> str:
    """Classify Codex's provider-reported account or auth mode without storing secrets."""
    if isinstance(account, dict):
        kind = account.get("type")
        if kind == "chatgpt":
            return "plan"
        if kind == "apiKey":
            return "api_key"
    if isinstance(auth_mode, str):
        if auth_mode in ("chatgpt", "chatgptAuthTokens"):
            return "plan"
        if auth_mode == "apikey":
            return "api_key"
    return "unknown"


def normalize_claude_billing(api_key_source: Any) -> str:
    """Classify Claude SDK's SystemInitData.apiKeySource without guessing plan billing.

    apiKeySource == "none" can mean either a claude.ai login or a third-party cloud provider.
    """
    return "api_key" if isinstance(api_key_source, str) and api_key_source in CLAUDE_API_KEY_SOURCES else "unknown"


def empty_tokens() -> dict[str, None]:
    return dict.fromkeys(TOKEN_FIELDS)


def _sum_tokens(items: Iterable[dict[str, int | None]]) -> dict[str, int | None]:
    total: dict[str, int | None] = empty_tokens()
    for item in items:
        for field in TOKEN_FIELDS:
            if (count := valid_tokens(item.get(field))) is not None:
                total[field] = (total[field] or 0) + count
    return total


def normalize_tokens(raw: dict[str, Any] | None) -> dict[str, int | None]:
    source = raw if isinstance(raw, dict) else {}
    return {field: valid_tokens(source.get(field)) for field in TOKEN_FIELDS}


def codex_tokens(reported: dict[str, Any] | None) -> dict[str, int | None]:
    """Normalize a Codex delta TokenUsageBreakdown into the receipt token fields.

    Codex's inputTokens is total input (including cachedInputTokens and any cacheWriteInputTokens).
    """
    if not isinstance(reported, dict) or not reported:
        return empty_tokens()
    inp = valid_tokens(reported.get("inputTokens"))
    cached = valid_tokens(reported.get("cachedInputTokens"))
    write = valid_tokens(reported.get("cacheWriteInputTokens"))
    out = valid_tokens(reported.get("outputTokens"))
    reasoning = valid_tokens(reported.get("reasoningOutputTokens"))
    uncached = max(0, inp - (cached or 0) - (write or 0)) if inp is not None else None
    return {
        "uncached_input_tokens": uncached,
        "cache_read_tokens": cached,
        "cache_write_5m_tokens": None,
        "cache_write_1h_tokens": None,
        "cache_write_tokens": write,
        "output_tokens": out,
        "reasoning_tokens": reasoning,
    }


def claude_tokens(reported: dict[str, Any] | None) -> dict[str, int | None]:
    """Normalize Claude structured usage into receipt token fields, splitting 5m and 1h cache writes.

    When neither duration bucket is reported, cache_creation_input_tokens stays in cache_write_tokens.
    Any positive remainder above reported 5m + 1h buckets also stays in cache_write_tokens.
    """
    if not isinstance(reported, dict) or not reported:
        return empty_tokens()
    creation = reported.get("cache_creation")
    split = creation if isinstance(creation, dict) else {}
    write_5m = valid_tokens(split.get("ephemeral_5m_input_tokens"))
    write_1h = valid_tokens(split.get("ephemeral_1h_input_tokens"))
    write_total = valid_tokens(reported.get("cache_creation_input_tokens"))
    if write_5m is None and write_1h is None:
        write_unspecified = write_total
    elif write_total is not None:
        remainder = write_total - (write_5m or 0) - (write_1h or 0)
        write_unspecified = remainder if remainder > 0 else None
    else:
        write_unspecified = None
    return {
        "uncached_input_tokens": valid_tokens(reported.get("input_tokens")),
        "cache_read_tokens": valid_tokens(reported.get("cache_read_input_tokens")),
        "cache_write_5m_tokens": write_5m,
        "cache_write_1h_tokens": write_1h,
        "cache_write_tokens": write_unspecified,
        "output_tokens": valid_tokens(reported.get("output_tokens")),
        "reasoning_tokens": None,
    }


def antigravity_tokens(reported: dict[str, Any] | None) -> dict[str, int | None]:
    """Normalize Antigravity ACP session/prompt usage into receipt token fields."""
    if not isinstance(reported, dict) or not reported:
        return empty_tokens()
    return {
        "uncached_input_tokens": valid_tokens(reported.get("inputTokens")),
        "cache_read_tokens": valid_tokens(reported.get("cachedReadTokens")),
        "cache_write_5m_tokens": None,
        "cache_write_1h_tokens": None,
        "cache_write_tokens": valid_tokens(reported.get("cachedWriteTokens")),
        "output_tokens": valid_tokens(reported.get("outputTokens")),
        "reasoning_tokens": valid_tokens(reported.get("thoughtTokens")),
    }


def has_usage(receipt: dict[str, Any]) -> bool:
    """Whether at least one token category was measured (including zero)."""
    return any(valid_tokens(receipt.get(field)) is not None for field in TOKEN_FIELDS)


def _clean_text(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def starter(top: Path) -> str | None:
    """The person who started the run, from the repo's git user.name."""
    def _read() -> str | None:
        done = repo.run("git", "config", "user.name", cwd=top)
        name = _clean_text(done.stdout) if done.returncode == 0 else None
        # clean_git clears GIT_CONFIG_GLOBAL for Antigravity reads and keeps user.name in GIT_AUTHOR_NAME.
        return name or _clean_text(os.environ.get("GIT_AUTHOR_NAME"))
    return repo.command_fact("starter", top, _read)


def new_attempt_id() -> str:
    return str(uuid.uuid4())


def build_receipt(
    item: str,
    activity: str,
    *,
    attempt_id: str | None = None,
    run_id: str | None = None,
    family: str | None = None,
    model: str | None = None,
    starter_name: str | None = None,
    billing: str = "unknown",
    started_at: str | None = None,
    ended_at: str | None = None,
    duration_seconds: float | None = None,
    status: str = "started",
    role: str | None = None,
    thread_id: str | None = None,
    parent_attempt_id: str | None = None,
    tokens: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct a validated receipt matching the shared event-log contract."""
    if activity not in ACTIVITIES:
        raise ValueError(f"Unsupported usage activity: {activity!r}")
    return {
        "attempt_id": _clean_text(attempt_id) or new_attempt_id(),
        "run_id": _clean_text(run_id),
        "item": item,
        "activity": activity,
        "family": _clean_text(family),
        "model": _clean_text(model),
        "starter": _clean_text(starter_name),
        "billing": normalize_billing(billing),
        "started_at": _clean_text(started_at) or repo.now(),
        "ended_at": _clean_text(ended_at),
        "duration_seconds": valid_duration(duration_seconds),
        "status": _clean_text(status) or "unknown",
        "role": _clean_text(role),
        "thread_id": _clean_text(thread_id),
        "parent_attempt_id": _clean_text(parent_attempt_id),
        **normalize_tokens(tokens),
    }


def record_attempt(
    top: Path,
    receipt: dict[str, Any],
    *,
    round_number: int | None = None,
) -> str:
    """Append a usage attempt receipt to the existing Forge event log."""
    fields = {key: value for key, value in receipt.items() if key != "item"}
    if round_number is not None:
        fields["round"] = round_number
    return repo.record_event(top, receipt["item"], EVENT, **fields)


def _merge_receipt(base: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key in ("run_id", "family", "model", "starter", "role", "thread_id", "parent_attempt_id"):
        if value := _clean_text(update.get(key)):
            merged[key] = value
    if not merged.get("started_at") and (started := _clean_text(update.get("started_at"))):
        merged["started_at"] = started
    if ended := _clean_text(update.get("ended_at")):
        merged["ended_at"] = ended
    if (duration := valid_duration(update.get("duration_seconds"))) is not None:
        merged["duration_seconds"] = duration
    new_billing = normalize_billing(update.get("billing"))
    if new_billing != "unknown":
        merged["billing"] = new_billing
    new_status = _clean_text(update.get("status"))
    if new_status and (new_status in TERMINAL_STATUSES or merged.get("status") not in TERMINAL_STATUSES):
        merged["status"] = new_status
    if has_usage(update):
        for field in TOKEN_FIELDS:
            if (count := valid_tokens(update.get(field))) is not None:
                merged[field] = count
    if "round" in update and type(update["round"]) is int:
        merged["round"] = update["round"]
    return merged


def attempts(events: Iterable[dict[str, Any]], *, item: str | None = None) -> list[dict[str, Any]]:
    """Return one merged receipt per attempt_id from event log rows, preserving first-seen order."""
    by_id: dict[str, dict[str, Any]] = {}
    for row in events:
        if row.get("event") != EVENT:
            continue
        if item is not None and row.get("item") != item:
            continue
        attempt_id = _clean_text(row.get("attempt_id"))
        activity = row.get("activity")
        row_item = row.get("item")
        if not attempt_id or activity not in ACTIVITIES or not isinstance(row_item, str) or not row_item:
            continue
        normalized = build_receipt(
            row_item,
            activity,
            attempt_id=attempt_id,
            run_id=row.get("run_id"),
            family=row.get("family"),
            model=row.get("model"),
            starter_name=row.get("starter"),
            billing=row.get("billing") or "unknown",
            started_at=row.get("started_at") or row.get("at"),
            ended_at=row.get("ended_at"),
            duration_seconds=row.get("duration_seconds"),
            status=row.get("status") or "unknown",
            role=row.get("role"),
            thread_id=row.get("thread_id"),
            parent_attempt_id=row.get("parent_attempt_id"),
            tokens=row,
        )
        if type(row.get("round")) is int:
            normalized["round"] = row["round"]
        if attempt_id in by_id:
            by_id[attempt_id] = _merge_receipt(by_id[attempt_id], normalized)
        else:
            by_id[attempt_id] = normalized
    return list(by_id.values())


def _legacy_attempts(
    events: Iterable[dict[str, Any]],
    receipt_run_ids: set[str],
    *,
    item: str | None = None,
) -> list[dict[str, Any]]:
    """Read legacy run-end summaries only for runs that emitted no usage receipts."""
    seen: set[str] = set()
    found: list[dict[str, Any]] = []
    for row in events:
        if row.get("event") != "run end":
            continue
        if item is not None and row.get("item") != item:
            continue
        activity = LEGACY_RUN_ACTIVITIES.get(row.get("kind") or "")
        row_item = row.get("item")
        if not activity or not isinstance(row_item, str) or not row_item:
            continue
        run_id = _clean_text(row.get("run_id"))
        if run_id and run_id in receipt_run_ids:
            continue
        key = run_id or _clean_text(row.get("id"))
        if key:
            if key in seen:
                continue
            seen.add(key)
        inp = valid_tokens(row.get("input_tokens"))
        cached = valid_tokens(row.get("cached_input_tokens"))
        out = valid_tokens(row.get("output_tokens"))
        reasoning = valid_tokens(row.get("reasoning_output_tokens"))
        uncached = max(0, inp - (cached or 0)) if inp is not None else None
        found.append(build_receipt(
            row_item,
            activity,
            attempt_id=f"legacy:{key}" if key else new_attempt_id(),
            run_id=run_id,
            family=row.get("family"),
            model=row.get("model") if not row.get("requested") else None,
            billing="unknown",
            started_at=row.get("at"),
            ended_at=row.get("at"),
            status=_clean_text(row.get("outcome")) or "unknown",
            role="legacy",
            tokens={
                "uncached_input_tokens": uncached,
                "cache_read_tokens": cached,
                "output_tokens": out,
                "reasoning_tokens": reasoning,
            },
        ))
    return found


def totals(
    events: Iterable[dict[str, Any]],
    *,
    item: str | None = None,
    include_legacy: bool = True,
) -> dict[str, Any]:
    """Sum token counts and coverage across deduplicated attempt receipts."""
    rows = list(events)
    receipts = attempts(rows, item=item)
    if include_legacy:
        receipt_runs = {r["run_id"] for r in receipts if r.get("run_id")}
        receipts.extend(_legacy_attempts(rows, receipt_runs, item=item))
    token_totals: dict[str, int | None] = empty_tokens()
    with_usage = 0
    for receipt in receipts:
        if has_usage(receipt):
            with_usage += 1
        for field in TOKEN_FIELDS:
            if (count := valid_tokens(receipt.get(field))) is not None:
                token_totals[field] = (token_totals[field] or 0) + count
    return {
        "attempts": len(receipts),
        "with_usage": with_usage,
        "unknown": len(receipts) - with_usage,
        "tokens": token_totals,
    }


class CodexTracker:
    """Record per-attempt Codex receipts (turns, retries, nudges and helper threads)."""

    def __init__(self, top: Path, item: str, activity: str, *,
                 role: str = "primary", starter_name: str | None = None) -> None:
        self.top = top
        self.item = item
        self.activity = activity
        self.default_role = role
        self.starter_name = starter_name
        self.run_id: str | None = None
        self.round_number: int | None = None
        self.billing = "unknown"
        self.model: str | None = None
        self.thread_id: str | None = None
        self.current: dict[str, Any] | None = None
        self.active_helpers: dict[str, dict[str, Any]] = {}

    def set_run(self, run_id: str | None, round_number: int | None) -> None:
        self.run_id = _clean_text(run_id)
        self.round_number = round_number if type(round_number) is int else None

    def set_billing(self, billing: Any) -> None:
        self.billing = normalize_billing(billing)

    def set_model(self, model: Any) -> None:
        if cleaned := _clean_text(model):
            self.model = cleaned
            if self.current and not self.current["closed"]:
                self.current["model"] = cleaned

    def set_thread(self, thread_id: Any) -> None:
        if cleaned := _clean_text(thread_id):
            self.thread_id = cleaned

    def start(self, *, is_retry: bool = False, model: Any = None) -> None:
        if self.current and not self.current["closed"]:
            self._close("interrupted")
        chosen_model = _clean_text(model) or self.model
        self.current = {
            "attempt_id": new_attempt_id(),
            "started_at": repo.now(),
            "clock": time.monotonic(),
            "role": "retry" if is_retry else self.default_role,
            "model": chosen_model,
            "raw_usage": None,
            "closed": False,
        }
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=self.current["attempt_id"],
            run_id=self.run_id,
            family="codex",
            model=chosen_model,
            starter_name=self.starter_name,
            billing=self.billing,
            started_at=self.current["started_at"],
            status="started",
            role=self.current["role"],
            thread_id=self.thread_id,
        )
        record_attempt(self.top, receipt, round_number=self.round_number)

    def update_usage(self, raw: dict[str, Any]) -> None:
        if self.current and not self.current["closed"] and isinstance(raw, dict):
            self.current["raw_usage"] = dict(raw)

    def _close(self, status: str) -> None:
        if not self.current or self.current["closed"]:
            return
        self.current["closed"] = True
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=self.current["attempt_id"],
            run_id=self.run_id,
            family="codex",
            model=self.current["model"] or self.model,
            starter_name=self.starter_name,
            billing=self.billing,
            started_at=self.current["started_at"],
            ended_at=repo.now(),
            duration_seconds=time.monotonic() - self.current["clock"],
            status=status,
            role=self.current["role"],
            thread_id=self.thread_id,
            tokens=codex_tokens(self.current["raw_usage"]),
        )
        record_attempt(self.top, receipt, round_number=self.round_number)

    def fail(self) -> None:
        self._close("failed")

    def finish(self, status: str) -> None:
        self._close(_clean_text(status) or "completed")

    def interrupt(self) -> None:
        for entry in list(self.active_helpers.values()):
            self._close_helper_entry(entry, "interrupted", None)
        self.active_helpers.clear()
        self._close("interrupted")

    def start_helper(self, helper: dict[str, Any]) -> None:
        if not isinstance(helper, dict):
            return
        key = _clean_text(helper.get("key"))
        thread_id = _clean_text(helper.get("thread_id"))
        if not key or not thread_id:
            return
        entry = {
            "key": key,
            "attempt_id": new_attempt_id(),
            "started_at": repo.now(),
            "clock": time.monotonic(),
            "thread_id": thread_id,
            "model": _clean_text(helper.get("model")),
            "parent_attempt_id": self.current["attempt_id"] if self.current else None,
            "raw_usage": None,
            "last_written_tokens": None,
        }
        self.active_helpers[key] = entry
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=entry["attempt_id"],
            run_id=self.run_id,
            family="codex",
            model=entry["model"],
            starter_name=self.starter_name,
            billing=self.billing,
            started_at=entry["started_at"],
            status="started",
            role="helper",
            thread_id=thread_id,
            parent_attempt_id=entry["parent_attempt_id"],
        )
        record_attempt(self.top, receipt, round_number=self.round_number)

    def update_helper(self, helper: dict[str, Any]) -> None:
        if not isinstance(helper, dict):
            return
        key = _clean_text(helper.get("key"))
        entry = self.active_helpers.get(key) if key else None
        if entry is None:
            return
        if model := _clean_text(helper.get("model")):
            entry["model"] = model
        if "usage" in helper:
            entry["raw_usage"] = dict(helper["usage"]) if isinstance(helper["usage"], dict) else None
        tokens = codex_tokens(entry["raw_usage"])
        if has_usage(tokens) and tokens != entry["last_written_tokens"]:
            entry["last_written_tokens"] = tokens
            receipt = build_receipt(
                self.item,
                self.activity,
                attempt_id=entry["attempt_id"],
                run_id=self.run_id,
                family="codex",
                model=entry["model"],
                starter_name=self.starter_name,
                billing=self.billing,
                started_at=entry["started_at"],
                status="started",
                role="helper",
                thread_id=entry["thread_id"],
                parent_attempt_id=entry["parent_attempt_id"],
                tokens=tokens,
            )
            record_attempt(self.top, receipt, round_number=self.round_number)

    def _close_helper_entry(self, entry: dict[str, Any], status: str, duration: Any) -> None:
        measured = duration if duration is not None else time.monotonic() - entry["clock"]
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=entry["attempt_id"],
            run_id=self.run_id,
            family="codex",
            model=entry["model"],
            starter_name=self.starter_name,
            billing=self.billing,
            started_at=entry["started_at"],
            ended_at=repo.now(),
            duration_seconds=measured,
            status=status,
            role="helper",
            thread_id=entry["thread_id"],
            parent_attempt_id=entry["parent_attempt_id"],
            tokens=codex_tokens(entry["raw_usage"]),
        )
        record_attempt(self.top, receipt, round_number=self.round_number)

    def finish_helper(self, helper: dict[str, Any]) -> None:
        if not isinstance(helper, dict):
            return
        key = _clean_text(helper.get("key"))
        entry = self.active_helpers.pop(key, None) if key else None
        if entry is None:
            return
        if model := _clean_text(helper.get("model")):
            entry["model"] = model
        if "usage" in helper:
            entry["raw_usage"] = dict(helper["usage"]) if isinstance(helper["usage"], dict) else None
        status = _clean_text(helper.get("status")) or "completed"
        self._close_helper_entry(entry, status, helper.get("duration_seconds"))


class AttemptTracker:
    """Record one provider attempt receipt from start through terminal status."""

    def __init__(
        self,
        top: Path,
        item: str,
        activity: str,
        *,
        family: str,
        role: str = "primary",
        run_id: str | None = None,
        round_number: int | None = None,
        model: str | None = None,
        starter_name: str | None = None,
        billing: str = "unknown",
        thread_id: str | None = None,
    ) -> None:
        self.top = top
        self.item = item
        self.activity = activity
        self.family = family
        self.role = _clean_text(role) or "primary"
        self.run_id = _clean_text(run_id)
        self.round_number = round_number if type(round_number) is int else None
        self.model = _clean_text(model)
        self.starter_name = starter_name if starter_name is not None else starter(top)
        self.billing = normalize_billing(billing)
        self.thread_id = _clean_text(thread_id)
        self.attempt_id = new_attempt_id()
        self.started_at = repo.now()
        self._clock = time.monotonic()
        self.tokens: dict[str, int | None] = empty_tokens()
        self._results: dict[str, dict[str, int | None]] = {}
        self._helpers: dict[str, dict[str, Any]] = {}
        self._task_helpers: dict[str, str] = {}
        self._closed = False

    def start(self) -> AttemptTracker:
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=self.attempt_id,
            run_id=self.run_id,
            family=self.family,
            model=self.model,
            starter_name=self.starter_name,
            billing=self.billing,
            started_at=self.started_at,
            status="started",
            role=self.role,
            thread_id=self.thread_id,
        )
        record_attempt(self.top, receipt, round_number=self.round_number)
        return self

    def update(
        self,
        *,
        model: Any = None,
        billing: Any = None,
        thread_id: Any = None,
        tokens: dict[str, int | None] | None = None,
    ) -> None:
        if self._closed:
            return
        if cleaned := _clean_text(model):
            self.model = cleaned
        if billing is not None:
            new_billing = normalize_billing(billing)
            if new_billing != "unknown":
                self.billing = new_billing
        if cleaned := _clean_text(thread_id):
            self.thread_id = cleaned
        if isinstance(tokens, dict):
            self.tokens = normalize_tokens(tokens)

    def _helper_entry(self, key: str, *, model: Any = None, thread_id: Any = None) -> dict[str, Any]:
        entry = self._helpers.get(key)
        if entry is None:
            entry = {
                "key": key,
                "attempt_id": new_attempt_id(),
                "started_at": repo.now(),
                "ended_at": None,
                "duration_seconds": None,
                "clock": time.monotonic(),
                "model": _clean_text(model),
                "thread_id": _clean_text(thread_id) or self.thread_id,
                "billing": self.billing,
                "status": "started",
                "messages": {},
                "result_tokens": None,
                "closed": False,
            }
            self._helpers[key] = entry
            self._write_helper(entry, status="started")
        else:
            if cleaned := _clean_text(model):
                entry["model"] = cleaned
            if cleaned := _clean_text(thread_id):
                entry["thread_id"] = cleaned
        return entry

    @staticmethod
    def _helper_tokens(entry: dict[str, Any]) -> dict[str, int | None]:
        if entry["result_tokens"] is not None:
            return normalize_tokens(entry["result_tokens"])
        return _sum_tokens(entry["messages"].values())

    def _write_helper(self, entry: dict[str, Any], *, status: str) -> None:
        ended_at = entry["ended_at"]
        duration = entry["duration_seconds"]
        if status in TERMINAL_STATUSES:
            if not ended_at:
                ended_at = repo.now()
                entry["ended_at"] = ended_at
            if duration is None:
                duration = time.monotonic() - entry["clock"]
                entry["duration_seconds"] = duration
        if self.billing != "unknown":
            entry["billing"] = self.billing
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=entry["attempt_id"],
            run_id=self.run_id,
            family=self.family,
            model=entry["model"],
            starter_name=self.starter_name,
            billing=entry["billing"],
            started_at=entry["started_at"],
            ended_at=ended_at,
            duration_seconds=duration,
            status=status,
            role="helper",
            thread_id=entry["thread_id"],
            parent_attempt_id=self.attempt_id,
            tokens=self._helper_tokens(entry),
        )
        record_attempt(self.top, receipt, round_number=self.round_number)

    @staticmethod
    def _claude_task_status(raw: Any) -> str:
        return {
            "stopped": "interrupted",
            "killed": "interrupted",
            "failed": "failed",
            "completed": "completed",
        }.get(_clean_text(raw) or "", "completed")

    def _close_claude_helper(self, event: dict[str, Any], raw_status: Any) -> None:
        task_id = _clean_text(event.get("task_id"))
        key = ((self._task_helpers.get(task_id) if task_id else None)
               or _clean_text(event.get("tool_use_id"))
               or _clean_text(event.get("parent_tool_use_id")))
        entry = self._helpers.get(key) if key else None
        if entry is None:
            return
        usage = event.get("usage")
        if (not entry["closed"] and isinstance(usage, dict)
                and type(usage.get("duration_ms")) in (int, float) and usage["duration_ms"] >= 0):
            entry["duration_seconds"] = usage["duration_ms"] / 1000.0
        if cleaned := _clean_text(event.get("session_id")):
            entry["thread_id"] = cleaned
        entry["closed"] = True
        entry["status"] = self._claude_task_status(raw_status)
        self._write_helper(entry, status=entry["status"])

    def record_claude_event(self, event: dict[str, Any]) -> None:
        """Capture provider-reported model, session, billing, helper and token split from a Claude event."""
        kind = event.get("type")
        if kind == "system":
            subtype = event.get("subtype")
            if subtype == "init":
                self.update(
                    model=event.get("model"),
                    billing=normalize_claude_billing(event.get("apiKeySource")),
                )
            elif subtype == "task_started":
                task_type = _clean_text(event.get("task_type"))
                if task_type is None or "agent" in task_type or "teammate" in task_type:
                    key = _clean_text(event.get("tool_use_id")) or _clean_text(event.get("parent_tool_use_id"))
                    if key:
                        if task_id := _clean_text(event.get("task_id")):
                            self._task_helpers[task_id] = key
                        self._helper_entry(key, model=event.get("model"), thread_id=event.get("session_id"))
            elif subtype == "task_notification":
                self._close_claude_helper(event, event.get("status"))
            elif subtype == "task_updated":
                patch = event.get("patch") if isinstance(event.get("patch"), dict) else {}
                raw_status = _clean_text(patch.get("status")) or _clean_text(event.get("status"))
                if raw_status in ("completed", "failed", "stopped", "killed"):
                    self._close_claude_helper(event, raw_status)
        elif kind == "control_response":
            response = event.get("response")
            if isinstance(response, dict) and response.get("request_id") == "forge-live-settings":
                inner = response.get("response")
                applied = inner.get("applied") if isinstance(inner, dict) else None
                if isinstance(applied, dict):
                    self.update(model=applied.get("model"))
        elif kind == "assistant":
            parent_id = _clean_text(event.get("parent_tool_use_id"))
            if not parent_id:
                return
            msg = event.get("message") if isinstance(event.get("message"), dict) else {}
            entry = self._helper_entry(
                parent_id, model=msg.get("model") or event.get("model"), thread_id=event.get("session_id"))
            usage = msg.get("usage") if isinstance(msg.get("usage"), dict) else event.get("usage")
            if not isinstance(usage, dict):
                return
            tokens = claude_tokens(usage)
            # AssistantMessage.usage.output_tokens is a message_start placeholder, not final output.
            tokens["output_tokens"] = None
            if not has_usage(tokens):
                return
            msg_id = (_clean_text(msg.get("id")) or _clean_text(event.get("message_id"))
                      or _clean_text(event.get("uuid")) or f"anon:{len(entry['messages'])}")
            if entry["messages"].get(msg_id) != tokens:
                entry["messages"][msg_id] = tokens
                self._write_helper(entry, status=entry["status"])
        elif kind == "result":
            model = _clean_text(event.get("model"))
            model_usage = event.get("modelUsage") or event.get("model_usage")
            if not model and isinstance(model_usage, dict) and len(model_usage) == 1:
                model = _clean_text(next(iter(model_usage)))
            usage = event.get("usage")
            parent_id = _clean_text(event.get("parent_tool_use_id"))
            if parent_id:
                entry = self._helper_entry(parent_id, model=model, thread_id=event.get("session_id"))
                if isinstance(usage, dict):
                    entry["result_tokens"] = claude_tokens(usage)
                entry["closed"] = True
                entry["status"] = "failed" if event.get("is_error") else "completed"
                self._write_helper(entry, status=entry["status"])
                return
            result_tokens = None
            if isinstance(usage, dict):
                normalized = claude_tokens(usage)
                if has_usage(normalized):
                    key = _clean_text(event.get("uuid")) or f"anon:{len(self._results)}"
                    self._results[key] = normalized
                    result_tokens = _sum_tokens(self._results.values())
            self.update(
                model=model,
                thread_id=event.get("session_id"),
                tokens=result_tokens,
            )

    def finish(self, status: str) -> None:
        if self._closed:
            return
        self._closed = True
        final_status = _clean_text(status) or "completed"
        for entry in self._helpers.values():
            if not entry["closed"]:
                entry["closed"] = True
                entry["status"] = final_status
                self._write_helper(entry, status=final_status)
            elif self.billing != "unknown" and entry["billing"] != self.billing:
                self._write_helper(entry, status=entry["status"])
        receipt = build_receipt(
            self.item,
            self.activity,
            attempt_id=self.attempt_id,
            run_id=self.run_id,
            family=self.family,
            model=self.model,
            starter_name=self.starter_name,
            billing=self.billing,
            started_at=self.started_at,
            ended_at=repo.now(),
            duration_seconds=time.monotonic() - self._clock,
            status=final_status,
            role=self.role,
            thread_id=self.thread_id,
            tokens=self.tokens,
        )
        record_attempt(self.top, receipt, round_number=self.round_number)


@contextmanager
def track(
    top: Path,
    item: str,
    activity: str | None,
    *,
    family: str,
    role: str = "primary",
    ran: dict[str, Any] | None = None,
) -> Iterator[AttemptTracker | None]:
    """Emit start and terminal receipts for an attempt when activity is set."""
    if activity is None:
        yield None
        return
    meta = ran if isinstance(ran, dict) else {}
    tracker = AttemptTracker(
        top,
        item,
        activity,
        family=family,
        role=role,
        run_id=meta.get("run_id"),
        round_number=meta.get("round"),
    ).start()
    try:
        yield tracker
    except KeyboardInterrupt:
        tracker.finish("interrupted")
        raise
    except BaseException:
        tracker.finish("failed")
        raise
    else:
        tracker.finish(_clean_text(meta.get("outcome")) or "completed")
