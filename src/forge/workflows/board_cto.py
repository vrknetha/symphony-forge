"""Executive CTO summary and deterministic quality retrospective for the board."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
import statistics
from typing import Any

from forge.workflows import backfill, board_facts, board_reads, owner_touches, repo_runtime as repo, time_records

Item = dict[str, Any]

CATEGORIES: tuple[str, ...] = (
    "Test / proof",
    "Not done / scope",
    "Simpler / over-engineering",
    "Correctness / bug",
    "Docs / sync",
    "Other",
)

_CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Test / proof", re.compile(r"\b(test\w*|unproven|proof|fixture\w*|assert\w*|coverage|flak\w*|mock\w*|stub\w*)\b", re.I)),
    ("Not done / scope", re.compile(r"\b(not done|scope\w*|missing|omit\w*|incomplete|unimplemented|criteri(?:on|a)|done when|out of scope|remaining)\b", re.I)),
    ("Simpler / over-engineering", re.compile(r"\b(simpl\w*|over-?engineer\w*|unneeded|unnecessary|dead code|unused|duplicat\w*|bloat\w*|complex\w*|cleanup|redundant\w*)\b", re.I)),
    ("Docs / sync", re.compile(r"\b(docs?|documentation|readme|skill\.md|brief\.md|sync\w*|release notes|changelog|comment\w*|wording|copy)\b", re.I)),
    ("Correctness / bug", re.compile(r"\b(bugs?|broken|wrong|fail\w*|error\w*|crash\w*|deadlock\w*|races?|leak\w*|corrupt\w*|invalid|regress\w*|stale|double|overflow\w*|null|none|mismatch\w*|incorrect|trap\w*)\b", re.I)),
)

_HASH_RE = re.compile(r"\b[0-9a-f]{7,40}\b")
_BACKTICK_RE = re.compile(r"`[^`]*`")
_FORGE_CMD_RE = re.compile(
    r"\bforge[ \t]+(?:start|work|close|merge|land|read|next|board|fix|task|story|sync|init|doctor|"
    r"upgrade|release|status|test|stop|lanes|ask|spec|decision|roadmap|adopt|setup|handback|hook)\b"
    r"(?:[ \t]+--?[a-z0-9_-]+)*"
)
_FLAG_RE = re.compile(r"(?:^|\s)--[a-z][a-z0-9_-]*", re.I)
_RANK_RE = re.compile(r"\b(rank|ranked|top|best|worst)\b", re.I)


def _clean_title(text: str) -> str:
    """Strip commit hashes, CLI commands, flags, and forbidden ranking words while preserving prose."""
    cleaned = _BACKTICK_RE.sub("", text or "")
    cleaned = _FORGE_CMD_RE.sub("", cleaned)
    cleaned = _FLAG_RE.sub(" ", cleaned)
    cleaned = _HASH_RE.sub("", cleaned)
    cleaned = _RANK_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip(" -–—:·")
    return cleaned or "Merged change"


def _categorize(title: str) -> str:
    for bucket, pattern in _CATEGORY_RULES:
        if pattern.search(title or ""):
            return bucket
    return "Other"


def _merged_rows(view: Item) -> list[Item]:
    rows = [row for parent in view.get("items") or [] for row in (parent, *(parent.get("children") or []))]
    merged = [
        row for row in rows
        if row.get("kind") in ("task", "fix")
        and (row.get("stage") == "merged" or bool(row.get("merged_at")))
    ]
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(
        merged,
        key=lambda row: (board_reads._when(row.get("merged_at")) or epoch, str(row.get("id") or "")),
        reverse=True,
    )


def _throughput(view: Item) -> tuple[int | None, float | None]:
    trends = (view.get("team") or {}).get("trends")
    weeks = trends.get("team") if isinstance(trends, dict) else None
    if not isinstance(weeks, list):
        return None, None
    complete = [week for week in weeks if isinstance(week, dict)]
    if not complete:
        return None, None
    through = sum(int(week.get("through") or 0) for week in complete)
    around = sum(int(week.get("around") or 0) for week in complete)
    total = through + around
    return total, (round(100.0 * through / total, 1) if total > 0 else None)


def _pr_bodies(top: Path, branches: set[str]) -> dict[str, str]:
    """Read merged PR bodies from the same stale-tolerant sources board rows use, plus older-week fallback."""
    bodies: dict[str, str] = {}
    for pr in backfill.people(top):
        branch, body = pr.get("headRefName"), pr.get("body")
        if isinstance(branch, str) and isinstance(body, str) and body:
            bodies[branch] = body
    inventory = board_facts.prs(top, people=True)
    for pr in board_facts.merged_prs(inventory):
        branch, body = pr.get("headRefName"), pr.get("body")
        if isinstance(branch, str) and isinstance(body, str) and body:
            bodies[branch] = body
    missing = {branch for branch in branches if branch and branch not in bodies}
    if missing:
        for branch, pr in board_facts.merged_before_weeks(top, missing).items():
            body = pr.get("body")
            if isinstance(branch, str) and isinstance(body, str) and body:
                bodies[branch] = body
    return bodies


def _is_non_ai_review(event: Item) -> bool:
    """True for mechanical, explicitly skipped, or failed-to-finish review results."""
    return bool(
        event.get("mechanical")
        or event.get("skipped")
        or event.get("mechanical_reason")
        or event.get("outcome") == "failed"
    )


def _single_review_outcome(events: list[Item], timings: list[Item]) -> str | None:
    """Resolve the finalized outcome of a single completed AI review round."""
    results = [e for e in events if e.get("event") == "review result" and not _is_non_ai_review(e)]
    dispositions = [e for e in events if e.get("event") == "review disposition" and not _is_non_ai_review(e)]
    by_id: dict[str, str] = {}
    for event in dispositions:
        rid, outcome = event.get("review_id"), event.get("outcome")
        if isinstance(rid, str) and outcome in ("clean", "blocked"):
            by_id[rid] = outcome
    if results:
        last = results[-1]
        rid = last.get("id")
        if isinstance(rid, str) and rid in by_id:
            return by_id[rid]
        if last.get("outcome") in ("clean", "blocked"):
            return str(last["outcome"])
    if dispositions:
        outcome = dispositions[-1].get("outcome")
        if outcome in ("clean", "blocked"):
            return str(outcome)
    review_timings = [t for t in timings if t.get("step") == "review" and t.get("outcome") in ("clean", "blocked")]
    if review_timings:
        return str(review_timings[-1]["outcome"])
    return None


def _count_ci_failures(events: list[Item], timings: list[Item]) -> int:
    """Count each failed CI wait once across CI result events and CI wait timings."""
    seen: set[tuple[Any, Any]] = set()
    rounds_without_start: set[Any] = set()
    failures = 0
    for event in events:
        if event.get("event") == "CI result" and event.get("outcome") == "failed":
            start = event.get("start")
            rnd = event.get("round")
            if start is not None:
                key = (rnd, start)
                if key in seen:
                    continue
                seen.add(key)
            else:
                rounds_without_start.add(rnd)
            failures += 1
    for timing in timings:
        if timing.get("step") == "CI wait" and timing.get("outcome") == "failed":
            start = timing.get("start")
            rnd = timing.get("round")
            if start is not None:
                key = (rnd, start)
                if key in seen:
                    continue
                seen.add(key)
            elif rnd in rounds_without_start:
                continue
            else:
                rounds_without_start.add(rnd)
            failures += 1
    return failures


def _human_touch_count(top: Path, key: str, state: Item, events: list[Item]) -> int | None:
    """Match time_records.how_it_went() using the combined item state (including published touch_merge)."""
    tracked, touches = owner_touches.evidence(top, key, state, events=events)
    merge = state.get("touch_merge")
    if merge and merge != "automated":
        touches.add(merge)
    if tracked and merge:
        return len(touches)
    return None


def _is_folded_round(entry: Item) -> bool:
    return (entry.get("first") is not None or entry.get("reviews") is not None) and entry.get("findings") is None


def summary(top: Path, view: Item, *, last: int = 30) -> Item:
    """Build the CTO executive summary and deterministic quality retrospective."""
    shipped_total, gated_pct = _throughput(view)
    ordered = _merged_rows(view)
    selected = ordered[:last]

    history = board_reads._machine_history(top)
    states = history.get("states") or {}
    best = history.get("best") or {}
    events_by_item = board_reads._event_history(top)[1]
    timings_by_item: dict[str, list[Item]] = {}
    for timing in time_records.read(top, "timings"):
        item_key = timing.get("item")
        if isinstance(item_key, str):
            timings_by_item.setdefault(item_key, []).append(timing)

    selected_meta: list[tuple[Item, str, Item, str]] = []
    for row in selected:
        key = str(row["id"])
        rel = repo.state_path(key)
        state = dict(states.get(rel) or best.get(rel) or {})
        state["status"] = "merged"
        branch = str(
            state.get("branch")
            or (f"fix/{key}" if row.get("kind") == "fix" else f"task/{key.replace('/', '-')}")
        )
        selected_meta.append((row, key, state, branch))

    bodies = _pr_bodies(top, {branch for _, _, _, branch in selected_meta})
    selected_data: dict[str, Item] = {}
    for row, key, state, branch in selected_meta:
        selected_data[key] = time_records.combined(
            top,
            key,
            state,
            bodies.get(branch) or "",
            events=events_by_item.get(key, []),
            timings=timings_by_item.get(key, []),
            ended_at=row.get("merged_at"),
        )

    cycle_values: list[float] = []
    for row in ordered:
        seconds = row.get("total_seconds")
        if seconds is None and isinstance(row.get("item_time"), dict):
            seconds = row["item_time"].get("total_seconds")
        if seconds is None and str(row["id"]) in selected_data:
            seconds = selected_data[str(row["id"])].get("total_seconds")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and seconds >= 0:
            cycle_values.append(float(seconds))
    median_cycle_seconds = round(statistics.median(cycle_values), 1) if cycle_values else None

    touch_counts: list[int] = []
    unknown_human_touches = 0
    reviewed_items = 0
    first_pass_clean = 0
    unknown_review_outcome = 0
    total_extra_rounds = 0
    total_ci_failures = 0
    partial_history = False
    categories = {bucket: 0 for bucket in CATEGORIES}
    rework_candidates: list[tuple[int, int, str, Item]] = []

    for row, key, _, _ in selected_meta:
        data = selected_data[key]
        combined_state = data.get("state") or {}
        events = data.get("events") or []
        timings = data.get("timings") or []
        rounds = data.get("rounds") or []

        touches = _human_touch_count(top, key, combined_state, events)
        if touches is None:
            unknown_human_touches += 1
        else:
            touch_counts.append(touches)

        excluded_reviews = sum(
            1 for event in events
            if event.get("event") == "review result" and _is_non_ai_review(event)
        )
        represented = max(0, sum(time_records._reviews(entry) for entry in rounds) - excluded_reviews)

        if represented > 1:
            reviewed_items += 1
        elif represented == 1:
            outcome = _single_review_outcome(events, timings)
            if outcome == "clean":
                reviewed_items += 1
                first_pass_clean += 1
            elif outcome == "blocked":
                reviewed_items += 1
            else:
                unknown_review_outcome += 1

        extra_rounds = max(0, represented - 1)
        total_extra_rounds += extra_rounds

        ci_failures = _count_ci_failures(events, timings)
        total_ci_failures += ci_failures

        for entry in rounds:
            findings = entry.get("findings")
            if isinstance(findings, list):
                for finding in findings:
                    if isinstance(finding, dict):
                        categories[_categorize(str(finding.get("title") or ""))] += 1
            elif _is_folded_round(entry) and time_records._reviews(entry) > 0:
                partial_history = True

        if extra_rounds > 0 or ci_failures > 0:
            title = _clean_title(str(row.get("title") or key))
            rework_candidates.append((
                -extra_rounds,
                -ci_failures,
                title.casefold(),
                {"title": title, "extra_rounds": extra_rounds, "ci_failures": ci_failures},
            ))

    rework_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    rework_items = [item[3] for item in rework_candidates[:5]]

    return {
        "shipped_total": shipped_total,
        "gated_pct": gated_pct,
        "median_cycle_seconds": median_cycle_seconds,
        "median_human_touches": round(statistics.median(touch_counts), 1) if touch_counts else None,
        "total_human_touches": sum(touch_counts),
        "unknown_human_touches": unknown_human_touches,
        "items_analyzed": len(selected),
        "reviewed_items": reviewed_items,
        "first_pass_clean": first_pass_clean,
        "first_pass_clean_rate": round(100.0 * first_pass_clean / reviewed_items, 1) if reviewed_items > 0 else None,
        "unknown_review_outcome": unknown_review_outcome,
        "total_extra_rounds": total_extra_rounds,
        "total_ci_failures": total_ci_failures,
        "partial_history": partial_history,
        "categories": categories,
        "rework_items": rework_items,
    }
