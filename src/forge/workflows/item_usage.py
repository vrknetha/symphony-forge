"""Group, fold, validate and render per-attempt usage totals for pull requests and the board."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
import json
from typing import Any

from forge.workflows import run_usage, usage_rates
from forge.workflows.event_log import when

TOKEN_FIELDS = run_usage.TOKEN_FIELDS
MAX_TOKENS = run_usage.MAX_TOKENS
MAX_DURATION_SECONDS = run_usage.MAX_DURATION_SECONDS


def _valid_token_int(value: Any) -> bool:
    return value is None or (type(value) is int and 0 <= value <= MAX_TOKENS)


def _valid_count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_TOKENS


def _valid_duration(value: Any) -> bool:
    return value is None or (type(value) in (int, float) and 0 <= value <= MAX_DURATION_SECONDS)


def _price_date(receipt: dict[str, Any]) -> str | None:
    for field in ("started_at", "ended_at", "at"):
        value = receipt.get(field)
        if isinstance(value, str) and len(value) >= 10:
            day = value[:10]
            if len(day) == 10 and day[4] == "-" and day[7] == "-":
                return day
    return None


def _is_terminal(receipt: dict[str, Any]) -> bool:
    return receipt.get("role") == "legacy" or receipt.get("status") in run_usage.TERMINAL_STATUSES


def _is_settled(row: dict[str, Any], number: int | None, until: datetime | None) -> bool:
    if number is not None:
        mark = row.get("round")
        if isinstance(mark, int) and not isinstance(mark, bool) and mark < number:
            return True
    if until is not None:
        at = when(row.get("started_at") or row.get("at") or row.get("start"))
        if at is not None and at < until:
            return True
    return False


def _merge_token_maps(target: dict[str, int | None], source: dict[str, Any]) -> None:
    for field in TOKEN_FIELDS:
        value = run_usage.valid_tokens(source.get(field))
        if value is not None:
            current = target.get(field)
            target[field] = value if current is None else current + value


def _receipt_to_group(receipt: dict[str, Any]) -> dict[str, Any]:
    tokens = run_usage.normalize_tokens(receipt)
    measured = run_usage.has_usage(receipt)
    duration = run_usage.valid_duration(receipt.get("duration_seconds"))
    return {
        "model": receipt.get("model"),
        "activity": receipt["activity"],
        "billing": run_usage.normalize_billing(receipt.get("billing")),
        "price_date": _price_date(receipt),
        "attempts": 1,
        "unknown_attempts": 0 if measured else 1,
        "duration_seconds": duration,
        "tokens": tokens,
    }


def merge_groups(*group_lists: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Combine usage groups with the same (model, activity, billing, price_date) key."""
    merged: dict[tuple[str | None, str, str, str | None], dict[str, Any]] = {}
    for groups in group_lists:
        for group in groups:
            model = group.get("model")
            activity = group.get("activity")
            billing = run_usage.normalize_billing(group.get("billing"))
            price_date = group.get("price_date")
            if activity not in run_usage.ACTIVITIES:
                continue
            key = (model, activity, billing, price_date)
            attempts = group.get("attempts") if _valid_count(group.get("attempts")) else 0
            unknown = group.get("unknown_attempts") if _valid_count(group.get("unknown_attempts")) else 0
            duration = run_usage.valid_duration(group.get("duration_seconds"))
            tokens = group.get("tokens") if isinstance(group.get("tokens"), dict) else {}
            entry = merged.get(key)
            if entry is None:
                entry = {
                    "model": model,
                    "activity": activity,
                    "billing": billing,
                    "price_date": price_date,
                    "attempts": 0,
                    "unknown_attempts": 0,
                    "duration_seconds": None,
                    "tokens": run_usage.empty_tokens(),
                }
                merged[key] = entry
            entry["attempts"] += attempts
            entry["unknown_attempts"] += unknown
            if duration is not None:
                entry["duration_seconds"] = round((entry["duration_seconds"] or 0.0) + duration, 3)
            _merge_token_maps(entry["tokens"], tokens)
    return sorted(
        merged.values(),
        key=lambda g: (
            g["activity"],
            g["model"] or "",
            g["billing"],
            g["price_date"] or "",
        ),
    )


def all_receipts(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return deduplicated usage attempt receipts plus legacy run-end entries without receipts."""
    rows = list(events)
    receipts = run_usage.attempts(rows)
    receipt_runs = {r["run_id"] for r in receipts if r.get("run_id")}
    # Published PR time records normalize per-row item to ""; restore a sentinel so legacy
    # run-end rows from older releases remain readable on refresh from a fresh clone.
    legacy_rows = [{**row, "item": row.get("item") or "_"} if row.get("event") == "run end" else row for row in rows]
    legacy = run_usage._legacy_attempts(legacy_rows, receipt_runs)
    return [*receipts, *legacy]


def from_receipts(receipts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return merge_groups([_receipt_to_group(r) for r in receipts])


def validate_usage(usage: Any) -> None:
    """Validate folded usage payload inside a PR time record."""
    if usage is None:
        return
    if not isinstance(usage, dict):
        raise ValueError("Invalid usage record")
    groups = usage.get("groups", [])
    if not isinstance(groups, list):
        raise ValueError("Invalid usage groups")
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("Invalid usage group")
        if group.get("activity") not in run_usage.ACTIVITIES:
            raise ValueError("Invalid usage activity")
        if group.get("billing") not in run_usage.BILLING_MODES:
            raise ValueError("Invalid usage billing")
        if group.get("model") is not None and not isinstance(group.get("model"), str):
            raise ValueError("Invalid usage model")
        if group.get("price_date") is not None and not isinstance(group.get("price_date"), str):
            raise ValueError("Invalid usage price date")
        if not _valid_count(group.get("attempts")):
            raise ValueError("Invalid usage attempt count")
        if not _valid_count(group.get("unknown_attempts")) or group["unknown_attempts"] > group["attempts"]:
            raise ValueError("Invalid usage unknown attempt count")
        if not _valid_duration(group.get("duration_seconds")):
            raise ValueError("Invalid usage duration")
        tokens = group.get("tokens")
        if not isinstance(tokens, dict):
            raise ValueError("Invalid usage tokens")
        for field, value in tokens.items():
            if field in TOKEN_FIELDS and not _valid_token_int(value):
                raise ValueError(f"Invalid usage token count for {field}")
    if "incomplete_history" in usage and type(usage["incomplete_history"]) is not bool:
        raise ValueError("Invalid incomplete_history flag")
    open_attempts = usage.get("open_attempts", [])
    if not isinstance(open_attempts, list):
        raise ValueError("Invalid open_attempts")
    for attempt in open_attempts:
        if not isinstance(attempt, dict):
            raise ValueError("Invalid open attempt")
        validate_event_tokens(attempt)
    for field in ("settled_runs", "settled_attempts"):
        if field in usage:
            values = usage[field]
            if not isinstance(values, list) or not all(isinstance(r, str) and r for r in values):
                raise ValueError(f"Invalid {field}")
    if "settled_before" in usage:
        if not isinstance(usage["settled_before"], str) or when(usage["settled_before"]) is None:
            raise ValueError("Invalid settled_before")


def check_non_token_bounds(value: Any, limit: int, *, _in_tokens: bool = False) -> None:
    """Enforce the existing non-token numeric limit (TEN_YEARS) everywhere outside token maps."""
    if isinstance(value, dict):
        is_usage_attempt = value.get("event") in ("usage attempt", "run end")
        for key, item in value.items():
            if _in_tokens or (is_usage_attempt and key in (*TOKEN_FIELDS, "input_tokens", "cached_input_tokens", "reasoning_output_tokens")):
                continue
            check_non_token_bounds(item, limit, _in_tokens=(key == "tokens"))
    elif isinstance(value, list):
        for item in value:
            check_non_token_bounds(item, limit, _in_tokens=_in_tokens)
    elif type(value) is int and not _in_tokens and value > limit:
        raise ValueError(f"{value} is outside the record's range")
def validate_event_tokens(row: dict[str, Any]) -> None:
    """Validate token and duration fields on a usage attempt or run end event."""
    for field in (*TOKEN_FIELDS, "input_tokens", "cached_input_tokens", "reasoning_output_tokens"):
        if field in row and not _valid_token_int(row.get(field)):
            raise ValueError(f"Invalid token count for {field}")
    if "duration_seconds" in row and not _valid_duration(row.get("duration_seconds")):
        raise ValueError("Invalid attempt duration")


def compact_usage(
    all_events: Iterable[dict[str, Any]],
    *,
    published_usage: dict[str, Any] | None = None,
    settled_round: int | None = None,
    settled_until: datetime | None = None,
    has_legacy_summary: bool = False,
) -> dict[str, Any]:
    """Build the compact usage record stored in a pull request's time-record comment."""
    events_list = list(all_events)
    receipts = all_receipts(events_list)
    pub_groups = (published_usage or {}).get("groups") or []
    pub_open_rows = (published_usage or {}).get("open_attempts") or []
    pub_open_ids = {r.get("attempt_id") for r in pub_open_rows if isinstance(r, dict) and r.get("attempt_id")}
    pub_settled_runs = {r for r in ((published_usage or {}).get("settled_runs") or []) if isinstance(r, str) and r}
    local_by_id = {r["attempt_id"]: r for r in receipts if r.get("attempt_id")}

    settled_receipts: list[dict[str, Any]] = []
    open_receipts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for pub_open in pub_open_rows:
        aid = pub_open.get("attempt_id")
        if not aid:
            continue
        seen_ids.add(aid)
        merged = run_usage._merge_receipt(pub_open, local_by_id[aid]) if aid in local_by_id else pub_open
        if _is_terminal(merged):
            settled_receipts.append(merged)
        else:
            open_receipts.append(merged)

    for receipt in receipts:
        aid = receipt.get("attempt_id")
        if aid in seen_ids:
            continue
        run_id = receipt.get("run_id")
        if aid not in pub_open_ids:
            if run_id and run_id in pub_settled_runs:
                continue
            if _is_settled(receipt, settled_round, settled_until):
                continue
        if _is_terminal(receipt):
            settled_receipts.append(receipt)
        else:
            open_receipts.append(receipt)

    groups = merge_groups(pub_groups, from_receipts(settled_receipts))
    incomplete_history = bool((published_usage or {}).get("incomplete_history")) or (
        has_legacy_summary and published_usage is None
    )
    compact_open = [
        {
            key: r.get(key)
            for key in (
                "attempt_id", "run_id", "activity", "model", "billing",
                "started_at", "ended_at", "duration_seconds", "status", "round", *TOKEN_FIELDS,
            )
            if r.get(key) is not None
        }
        for r in open_receipts
    ]
    settled_runs = sorted(pub_settled_runs | {r["run_id"] for r in settled_receipts if isinstance(r.get("run_id"), str) and r["run_id"]})
    out: dict[str, Any] = {
        "groups": groups,
        "incomplete_history": incomplete_history,
        **({"open_attempts": compact_open} if compact_open else {}),
        **({"settled_runs": settled_runs} if settled_runs else {}),
    }
    settled_times = [
        at for r in settled_receipts
        for field in ("started_at", "ended_at", "at")
        if (at := when(r.get(field))) is not None
    ]
    prev_until = when((published_usage or {}).get("until"))
    if settled_times:
        candidate = max(settled_times) + timedelta(microseconds=1)
        out["until"] = (max(prev_until, candidate) if prev_until else candidate).isoformat()
    elif prev_until:
        out["until"] = prev_until.isoformat()
    return out


def prune_settled_runs(usage: dict[str, Any], kept_events: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Retain settled_runs only for run-end rows still present in the unfolded PR record."""
    if not usage.get("settled_runs"):
        return usage
    live = {e.get("run_id") for e in kept_events if e.get("event") == "run end" and isinstance(e.get("run_id"), str)}
    kept = [rid for rid in usage["settled_runs"] if rid in live]
    if kept:
        return {**usage, "settled_runs": kept}
    return {k: v for k, v in usage.items() if k != "settled_runs"}


def stage_totals(usage: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Aggregate grouped usage into build / review / read stage summaries."""
    stages: dict[str, dict[str, Any]] = {
        name: {
            "runs": 0,
            "reported": 0,
            "unknown_runs": 0,
            "billings": set(),
            "uncached_input_tokens": None,
            "cache_read_tokens": None,
            "cache_write_5m_tokens": None,
            "cache_write_1h_tokens": None,
            "cache_write_tokens": None,
            "output_tokens": None,
            "reasoning_tokens": None,
            "duration_seconds": None,
        }
        for name in ("build", "review", "read")
    }
    for group in usage.get("groups") or []:
        entry = stages.get(group.get("activity"))
        if entry is None:
            continue
        attempts = group.get("attempts") or 0
        unknown = group.get("unknown_attempts") or 0
        entry["runs"] += attempts
        entry["unknown_runs"] += unknown
        entry["reported"] += max(0, attempts - unknown)
        if attempts:
            entry["billings"].add(group.get("billing") or "unknown")
        if (dur := run_usage.valid_duration(group.get("duration_seconds"))) is not None:
            entry["duration_seconds"] = round((entry["duration_seconds"] or 0.0) + dur, 3)
        tokens = group.get("tokens") or {}
        for field in TOKEN_FIELDS:
            val = run_usage.valid_tokens(tokens.get(field))
            if val is not None:
                entry[field] = (entry[field] or 0) + val
    return stages


def _total_input(entry: dict[str, Any]) -> int | None:
    uncached = entry.get("uncached_input_tokens")
    if uncached is None:
        return None
    parts = [
        uncached,
        entry.get("cache_read_tokens"),
        entry.get("cache_write_5m_tokens"),
        entry.get("cache_write_1h_tokens"),
        entry.get("cache_write_tokens"),
    ]
    return sum(v for v in parts if v is not None)


def render_lines(
    events: list[dict[str, Any]],
    ready: dict[str, Any] | None,
    shortened: bool,
    *,
    usage: dict[str, Any],
) -> list[str]:
    """Render the Build, token, Size and Cost lines inside PR 'How it went'."""
    starts = {e.get("id"): e for e in events if e.get("event") == "run start" and e.get("id")}
    builds: list[str] = []
    seen_runs: set[str] = set()
    for event in events:
        if event.get("event") != "run end" or event.get("kind") not in ("work", "worker"):
            continue
        run_id = event.get("run_id")
        if run_id:
            if run_id in seen_runs:
                continue
            seen_runs.add(run_id)
        start = starts.get(run_id) or {}
        if event.get("model"):
            model = event["model"]
            effort = event.get("effort") or start.get("effort")
            requested = bool(event.get("requested"))
        else:
            model = start.get("model")
            effort = event.get("effort") or start.get("effort")
            requested = bool(model)
        if not model:
            continue
        label = f"{model} at {effort}" if effort else str(model)
        if requested:
            label += " requested"
        if label not in builds:
            builds.append(label)

    lines: list[str] = []
    if builds:
        lines.append("Build: " + ", ".join(builds))

    stages = stage_totals(usage)
    for key, label in (("build", "Build tokens"), ("review", "Review tokens"), ("read", "Plan read tokens")):
        entry = stages[key]
        if not entry["runs"]:
            continue
        billings = entry["billings"]
        on_plan_suffix = "; on plan" if billings == {"plan"} else ""
        if not entry["reported"]:
            lines.append(
                f"{label}: no tokens recorded (input unknown, cached input unknown, output unknown){on_plan_suffix}"
            )
            continue
        total_in = _total_input(entry)
        cached = entry.get("cache_read_tokens")
        out = entry.get("output_tokens")
        inp_text = f"{total_in:,}" if total_in is not None else "unknown"
        cached_text = f"{cached:,}" if cached is not None else "unknown"
        out_text = f"{out:,}" if out is not None else "unknown"
        line = f"{label}: input {inp_text} (cached {cached_text}), output {out_text}"
        if entry["reported"] < entry["runs"]:
            line += f"; {entry['reported']} of {entry['runs']} runs reported tokens"
        if on_plan_suffix:
            line += on_plan_suffix
        if total_in is None or out is None:
            line += ". Some counts are unknown."
        lines.append(line)

    size = (ready or {}).get("size")
    if isinstance(size, dict) and type(size.get("lines")) is int and type(size.get("files")) is int:
        if size["lines"] == 0:
            lines.append("Size: no product lines")
        else:
            grade = "S" if size["lines"] <= 100 else "M" if size["lines"] <= 400 else "L"
            line_word = "line" if size["lines"] == 1 else "lines"
            file_word = "file" if size["files"] == 1 else "files"
            lines.append(f"Size: {grade} ({size['lines']} {line_word} in {size['files']} {file_word})")

    estimate = usage_rates.estimate_cost(
        usage.get("groups") or [],
        has_legacy_unknown=bool(usage.get("incomplete_history")),
    )
    lines.append(f"Cost: {estimate['display']}")
    if shortened:
        lines.append("Earlier history was shortened; its earlier models are not shown.")
    return lines


def _compact_open(receipts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = (
        "attempt_id", "run_id", "activity", "model", "billing",
        "started_at", "ended_at", "duration_seconds", "status", "round", *TOKEN_FIELDS,
    )
    return [{key: r.get(key) for key in keys if r.get(key) is not None} for r in receipts]


def parse_read_usage(raw: str | None) -> dict[str, Any] | None:
    """Parse and validate a compact usage snapshot stored in read-notes frontmatter."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        data = json.loads(raw)
        validate_usage(data)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def format_read_usage(usage: dict[str, Any] | None) -> str:
    """Serialize a compact usage snapshot as single-line JSON for read-notes frontmatter."""
    if not usage:
        return ""
    if not usage.get("groups") and not usage.get("open_attempts") and not usage.get("incomplete_history"):
        return ""
    return json.dumps(usage, sort_keys=True, separators=(",", ":"))


def all_groups(usage: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Return merged usage groups covering both settled groups and still-open attempts."""
    if not isinstance(usage, dict):
        return []
    open_rows = [r for r in (usage.get("open_attempts") or []) if isinstance(r, dict) and r.get("activity") in run_usage.ACTIVITIES]
    return merge_groups(usage.get("groups") or [], from_receipts(open_rows))


def read_usage_snapshot(
    events: Iterable[dict[str, Any]],
    previous: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Update a story read-notes usage snapshot from local events.

    Terminal attempts with measured usage are folded into `groups`. Still-open attempts and
    terminal attempts whose usage has not arrived yet stay in `open_attempts` so a late hook
    receipt matches by attempt_id and completes the attempt once.
    """
    receipts = all_receipts(events)
    if not previous and not receipts:
        return None
    prev = previous or {}
    pub_groups = prev.get("groups") or []
    pub_open_rows = [r for r in (prev.get("open_attempts") or []) if isinstance(r, dict)]
    pub_open_ids = {r.get("attempt_id") for r in pub_open_rows if r.get("attempt_id")}
    pub_settled_runs = {r for r in (prev.get("settled_runs") or []) if isinstance(r, str) and r}
    pub_settled_attempts = {a for a in (prev.get("settled_attempts") or []) if isinstance(a, str) and a}
    has_settled_attempts = "settled_attempts" in prev
    prev_until = when(prev.get("until"))
    settled_before = when(prev.get("settled_before"))
    if settled_before is None and not has_settled_attempts and pub_groups and prev_until is not None:
        settled_before = prev_until
    local_by_id = {r["attempt_id"]: r for r in receipts if r.get("attempt_id")}

    settled_receipts: list[dict[str, Any]] = []
    open_receipts: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    skipped_attempts: set[str] = set()
    skipped_runs: set[str] = set()

    for pub_open in pub_open_rows:
        aid = pub_open.get("attempt_id")
        if not aid:
            continue
        seen_ids.add(aid)
        merged = run_usage._merge_receipt(pub_open, local_by_id[aid]) if aid in local_by_id else pub_open
        if _is_terminal(merged) and run_usage.has_usage(merged):
            settled_receipts.append(merged)
        else:
            open_receipts.append(merged)

    for receipt in receipts:
        aid = receipt.get("attempt_id")
        if aid in seen_ids:
            continue
        run_id = receipt.get("run_id")
        if aid not in pub_open_ids:
            if aid and aid in pub_settled_attempts:
                continue
            if receipt.get("role") == "legacy" and run_id and run_id in pub_settled_runs:
                continue
            if settled_before is not None and _is_settled(receipt, None, settled_before):
                if isinstance(aid, str) and aid:
                    skipped_attempts.add(aid)
                if isinstance(run_id, str) and run_id:
                    skipped_runs.add(run_id)
                continue
        if _is_terminal(receipt) and run_usage.has_usage(receipt):
            settled_receipts.append(receipt)
        else:
            open_receipts.append(receipt)

    groups = merge_groups(pub_groups, from_receipts(settled_receipts))
    compact_open = _compact_open(open_receipts)
    settled_runs = sorted(
        pub_settled_runs | skipped_runs
        | {r["run_id"] for r in settled_receipts if isinstance(r.get("run_id"), str) and r["run_id"]}
    )
    settled_attempts = sorted(
        pub_settled_attempts | skipped_attempts
        | {r["attempt_id"] for r in settled_receipts if isinstance(r.get("attempt_id"), str) and r["attempt_id"]}
    )
    out: dict[str, Any] = {
        "groups": groups,
        "incomplete_history": bool(prev.get("incomplete_history")),
        **({"open_attempts": compact_open} if compact_open else {}),
        **({"settled_runs": settled_runs} if settled_runs else {}),
        **({"settled_attempts": settled_attempts} if settled_attempts else {}),
        **({"settled_before": settled_before.isoformat()} if settled_before is not None else {}),
    }
    settled_times = [
        at for r in settled_receipts
        for field in ("started_at", "ended_at", "at")
        if (at := when(r.get(field))) is not None
    ]
    if settled_times:
        candidate = max(settled_times) + timedelta(microseconds=1)
        out["until"] = (max(prev_until, candidate) if prev_until else candidate).isoformat()
    elif prev_until:
        out["until"] = prev_until.isoformat()
    if not groups and not compact_open and not out["incomplete_history"]:
        return None
    return out


def board_item_usage(
    events: Iterable[dict[str, Any]],
    published_usage: dict[str, Any] | None = None,
    *,
    is_read_snapshot: bool = False,
) -> dict[str, Any] | None:
    """Combine published/saved usage with local events for one item without double-counting."""
    if is_read_snapshot:
        return read_usage_snapshot(events, previous=published_usage)
    rows = list(events)
    if not published_usage and not all_receipts(rows):
        return None
    prev_until = when((published_usage or {}).get("until"))
    return compact_usage(rows, published_usage=published_usage, settled_until=prev_until)


def combine_usages(
    *usages: dict[str, Any] | None,
    incomplete_history: bool = False,
) -> dict[str, Any]:
    """Merge usage records (e.g. a story's reads, visible parts, and older parts) once."""
    groups = merge_groups(*(all_groups(u) for u in usages if isinstance(u, dict)))
    incomplete = incomplete_history or any(bool(u.get("incomplete_history")) for u in usages if isinstance(u, dict))
    return {"groups": groups, "incomplete_history": incomplete}


def _coverage_display(attempts: int, unknown: int, incomplete_history: bool) -> str:
    if attempts == 0:
        return "earlier history is incomplete" if incomplete_history else "no runs recorded"
    run_word = "run" if attempts == 1 else "runs"
    if unknown == 0:
        base = f"all {attempts} {run_word} reported tokens"
    else:
        base = f"{unknown} of {attempts} {run_word} missing tokens"
    return f"{base}; earlier history is incomplete" if incomplete_history else base


def _rollup_by(groups: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    for group in groups:
        key = group.get(field) or "unknown"
        entry = buckets.get(key)
        if entry is None:
            entry = {
                field: None if key == "unknown" and field == "model" else key,
                "attempts": 0,
                "reported_attempts": 0,
                "unknown_attempts": 0,
                "duration_seconds": None,
                "tokens": run_usage.empty_tokens(),
            }
            buckets[key] = entry
        attempts = group.get("attempts") or 0
        unknown = group.get("unknown_attempts") or 0
        entry["attempts"] += attempts
        entry["unknown_attempts"] += unknown
        entry["reported_attempts"] += max(0, attempts - unknown)
        if (dur := run_usage.valid_duration(group.get("duration_seconds"))) is not None:
            entry["duration_seconds"] = round((entry["duration_seconds"] or 0.0) + dur, 3)
        if isinstance(group.get("tokens"), dict):
            _merge_token_maps(entry["tokens"], group["tokens"])
    return sorted(buckets.values(), key=lambda item: item.get(field) or "")


def summarize(usage: dict[str, Any] | None, *, incomplete_history: bool = False) -> dict[str, Any]:
    """Build the structured usage, coverage, automation time and cost dict for the board."""
    groups = all_groups(usage)
    incomplete = incomplete_history or bool((usage or {}).get("incomplete_history"))
    total_attempts = 0
    unknown_attempts = 0
    automation_seconds: float | None = None
    tokens: dict[str, int | None] = run_usage.empty_tokens()
    for group in groups:
        attempts = group.get("attempts") or 0
        unknown = group.get("unknown_attempts") or 0
        total_attempts += attempts
        unknown_attempts += unknown
        if (dur := run_usage.valid_duration(group.get("duration_seconds"))) is not None:
            automation_seconds = round((automation_seconds or 0.0) + dur, 3)
        if isinstance(group.get("tokens"), dict):
            _merge_token_maps(tokens, group["tokens"])
    reported = max(0, total_attempts - unknown_attempts)
    cost = usage_rates.estimate_cost(groups, has_legacy_unknown=incomplete)
    return {
        "groups": groups,
        "by_model": _rollup_by(groups, "model"),
        "by_activity": _rollup_by(groups, "activity"),
        "tokens": tokens,
        "attempts": total_attempts,
        "reported_attempts": reported,
        "unknown_attempts": unknown_attempts,
        "missing_share": round(unknown_attempts / total_attempts, 4) if total_attempts > 0 else None,
        "incomplete_history": incomplete,
        "coverage_display": _coverage_display(total_attempts, unknown_attempts, incomplete),
        "automation_seconds": automation_seconds,
        "cost": cost,
    }
