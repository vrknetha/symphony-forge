"""Executive CTO summary and deterministic quality retrospective for the board."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import statistics
from typing import Any

from forge.workflows import (
    backfill,
    board_cto_people,
    board_facts,
    board_reads,
    board_trends,
    owner_touches,
    repo_runtime as repo,
    time_records,
)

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
    ("Correctness / bug", re.compile(
        r"\b(bugs?|broken|wrong|fail\w*|error\w*|crash\w*|deadlock\w*|races?|leak\w*|corrupt\w*|invalid|"
        r"regress\w*|stale|double|overflow\w*|null|none|mismatch\w*|incorrect|trap\w*|"
        r"guard\w*|gates?|caches?|locks?|timeouts?|order\w*|retr(?:y|ies|ied)|hooks?|states?|"
        r"edge cases?|security|permissions?|escap\w*|pars\w*|paths?)\b",
        re.I,
    )),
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


def _window_bounds(week_labels: Any) -> tuple[datetime, datetime] | None:
    if not isinstance(week_labels, list) or not week_labels:
        return None
    start = board_reads._when(week_labels[0])
    last = board_reads._when(week_labels[-1])
    if start is None or last is None:
        return None
    return start, last + timedelta(days=7)


def _merge_mix(inventory: Item | None, week_labels: Any) -> dict[str, int] | None:
    if not isinstance(inventory, dict) or not isinstance(week_labels, list) or not week_labels:
        return None
    wanted = {str(label)[:10] for label in week_labels}
    weeks = inventory.get("weeks")
    if not isinstance(weeks, list):
        return None
    matched = [
        week for week in weeks
        if isinstance(week, dict)
        and str(week.get("start") or "")[:10] in wanted
        and week.get("complete") is True
    ]
    if len(matched) != len(wanted):
        return None
    mix = {"parts": 0, "fixes": 0, "stories": 0, "outside_forge": 0}
    for week in matched:
        for pr in week.get("prs") or []:
            if not isinstance(pr, dict) or pr.get("state", "MERGED") != "MERGED":
                continue
            if board_trends.through_forge(pr):
                branch = str(pr.get("headRefName") or "")
                if branch.startswith("story/"):
                    mix["stories"] += 1
                elif branch.startswith("fix/"):
                    mix["fixes"] += 1
                elif branch.startswith("task/"):
                    mix["parts"] += 1
                else:
                    mix["outside_forge"] += 1
            else:
                mix["outside_forge"] += 1
    return mix


def _throughput(view: Item, inventory: Item | None) -> Item:
    trends = (view.get("team") or {}).get("trends")
    team_weeks = trends.get("team") if isinstance(trends, dict) else None
    week_labels = trends.get("weeks") if isinstance(trends, dict) else None
    bounds = _window_bounds(week_labels)
    incomplete = (
        not isinstance(trends, dict)
        or not isinstance(team_weeks, list)
        or not team_weeks
        or any(not isinstance(week, dict) for week in team_weeks)
        or (isinstance(week_labels, list) and len(week_labels) != len(team_weeks))
    )
    if incomplete:
        return {
            "trends_incomplete": True,
            "shipped_total": None,
            "weeks_counted": None,
            "merges_per_week": None,
            "gated_pct": None,
            "pace_delta_pct": None,
            "active_devs": None,
            "merges_per_active_dev_week": None,
            "merge_mix": None,
            "window_bounds": bounds,
        }
    weeks_counted = len(team_weeks)
    through = sum(int(week.get("through") or 0) for week in team_weeks)
    around = sum(int(week.get("around") or 0) for week in team_weeks)
    shipped_total = through + around
    merges_per_week = round(shipped_total / weeks_counted, 1) if weeks_counted > 0 else None
    gated_pct = round(100.0 * through / shipped_total, 1) if shipped_total > 0 else None

    pace_delta_pct = None
    if weeks_counted >= 6:
        prior_3 = sum(
            int(week.get("through") or 0) + int(week.get("around") or 0)
            for week in team_weeks[-6:-3]
        )
        recent_3 = sum(
            int(week.get("through") or 0) + int(week.get("around") or 0)
            for week in team_weeks[-3:]
        )
        if prior_3 > 0:
            pace_delta_pct = round(100.0 * (recent_3 - prior_3) / prior_3, 1)

    active_devs = 0
    trend_people = trends.get("people") if isinstance(trends, dict) else None
    if isinstance(trend_people, list):
        for person in trend_people:
            if not isinstance(person, dict):
                continue
            p_weeks = person.get("weeks")
            if not isinstance(p_weeks, list):
                continue
            merged_count = sum(
                int(w.get("through") or 0) + int(w.get("around") or 0)
                for w in p_weeks
                if isinstance(w, dict)
            )
            if merged_count > 0:
                active_devs += 1

    merges_per_active_dev_week = (
        round(shipped_total / (active_devs * weeks_counted), 1)
        if active_devs > 0 and weeks_counted > 0
        else None
    )
    return {
        "trends_incomplete": False,
        "shipped_total": shipped_total,
        "weeks_counted": weeks_counted,
        "merges_per_week": merges_per_week,
        "gated_pct": gated_pct,
        "pace_delta_pct": pace_delta_pct,
        "active_devs": active_devs,
        "merges_per_active_dev_week": merges_per_active_dev_week,
        "merge_mix": _merge_mix(inventory, week_labels),
        "window_bounds": bounds,
    }


def _cached_prs(top: Path, inventory: Item | None) -> dict[str, Item]:
    """Read merged PR records from stale-tolerant already-loaded sources without per-branch calls."""
    prs: dict[str, Item] = {}
    for pr in backfill.people(top):
        branch = pr.get("headRefName")
        if isinstance(branch, str) and branch:
            prs[branch] = pr
    for pr in board_facts.merged_prs(inventory):
        branch = pr.get("headRefName")
        if isinstance(branch, str) and branch:
            existing = prs.get(branch)
            if existing is None or (isinstance(pr.get("body"), str) and pr["body"]):
                prs[branch] = pr
    return prs


def _pr_records(top: Path, cached: dict[str, Item], branches: set[str]) -> dict[str, Item]:
    """Extend cached PR records with older-week fallback for selected branches missing bodies."""
    records = dict(cached)
    missing = {
        branch for branch in branches
        if branch and not (isinstance((records.get(branch) or {}).get("body"), str) and records[branch]["body"])
    }
    if missing:
        for branch, pr in board_facts.merged_before_weeks(top, missing).items():
            if isinstance(branch, str) and isinstance(pr, dict):
                records[branch] = pr
    return records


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


def _has_non_failed_ai_review(entry: Item, events: list[Item]) -> bool:
    """True if a round entry lacking findings represents at least one non-failed AI review."""
    if entry.get("first") is not None:
        return True
    round_num = entry.get("round")
    worker_round = entry.get("worker_round")
    matching = [
        event for event in events
        if event.get("event") in ("review result", "review disposition")
        and (
            (round_num is not None and (event.get("review_round") == round_num or event.get("round") == round_num))
            or (worker_round is not None and event.get("round") == worker_round)
        )
    ]
    if not matching:
        return True
    return any(not _is_non_ai_review(event) for event in matching)


def _blocking_findings(events: list[Item], rounds: list[Item] = ()) -> tuple[int, int]:
    """Count confirmed blocking findings (`disposition == 'blocked'`) and unknown dispositions on blocked AI reviews."""
    results = [e for e in events if e.get("event") == "review result" and not _is_non_ai_review(e)]
    dispositions = [e for e in events if e.get("event") == "review disposition" and not _is_non_ai_review(e)]
    by_id: dict[str, Item] = {}
    for event in dispositions:
        rid = event.get("review_id")
        if isinstance(rid, str):
            by_id[rid] = event
    finalized: list[Item] = []
    seen_ids: set[str] = set()
    for result in results:
        rid = result.get("id")
        if isinstance(rid, str) and rid in by_id:
            merged_event = dict(by_id[rid])
            if merged_event.get("round") is None and result.get("round") is not None:
                merged_event["round"] = result["round"]
            if merged_event.get("review_round") is None and result.get("review_round") is not None:
                merged_event["review_round"] = result["review_round"]
            finalized.append(merged_event)
            seen_ids.add(rid)
        else:
            finalized.append(result)
    for rid, event in by_id.items():
        if rid not in seen_ids:
            finalized.append(event)

    caught = 0
    unknown = 0
    event_rounds: set[Any] = set()
    for event in finalized:
        rnd = event.get("review_round") or event.get("round")
        if rnd is not None:
            event_rounds.add(rnd)
        if event.get("outcome") != "blocked":
            continue
        findings = event.get("findings")
        if not isinstance(findings, list):
            continue
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            disp = finding.get("disposition")
            if disp is None:
                unknown += 1
            elif disp == "blocked":
                caught += 1
    # Settled summary rounds no longer appear in events; count only confirmed blocking dispositions there.
    for entry in rounds:
        rnd = entry.get("round")
        if rnd is not None and rnd in event_rounds:
            continue
        findings = entry.get("findings")
        if not isinstance(findings, list):
            continue
        for finding in findings:
            if not isinstance(finding, dict):
                continue
            disp = finding.get("disposition")
            if disp is None:
                unknown += 1
            elif disp == "blocked":
                caught += 1
    return caught, unknown


def _story_finished_at(parent: Item, story_state: Item, children: list[Item]) -> datetime | None:
    """Resolve a completed story's recorded finish date before falling back to parent merged_at."""
    finished = board_reads._when(story_state.get("finished"))
    if finished is not None:
        return finished
    step_dates = [
        at for step in story_state.get("steps") or []
        if isinstance(step, dict) and step.get("step") in ("done", "merged")
        and (at := board_reads._when(step.get("at"))) is not None
    ]
    if step_dates:
        return max(step_dates)
    merged_map = story_state.get("merged")
    if isinstance(merged_map, dict) and merged_map:
        mapped_dates = [at for raw in merged_map.values() if (at := board_reads._when(raw)) is not None]
        if len(mapped_dates) == len(merged_map):
            return max(mapped_dates)
    if children:
        child_dates = [at for child in children if (at := board_reads._when(child.get("merged_at"))) is not None]
        if len(child_dates) == len(children):
            return max(child_dates)
    return board_reads._when(parent.get("merged_at"))


def _story_metrics(
    top: Path,
    view: Item,
    bounds: tuple[datetime, datetime] | None,
    stories: dict[str, Item],
    states: dict[str, Item],
    best: dict[str, Item],
    events_by_item: dict[str, list[Item]],
    timings_by_item: dict[str, list[Item]],
    cached_prs: dict[str, Item],
    selected_data: dict[str, Item],
) -> tuple[int | None, float | None, int]:
    """Compute completed stories and bounded story touches within the 6-week window using cached records only."""
    if bounds is None:
        return None, None, 0
    window_start, window_end = bounds
    completed_count = 0
    story_touches: list[int] = []
    for parent in view.get("items") or []:
        if not isinstance(parent, dict) or parent.get("kind") != "story":
            continue
        if parent.get("stage") not in ("done", "merged") and parent.get("state") != "done":
            continue
        children = [
            child for child in parent.get("children") or []
            if isinstance(child, dict) and child.get("kind") == "task"
        ]
        story_id = str(parent.get("id") or "")
        story_rel = repo.state_path(story_id)
        raw_story = states.get(story_rel) or best.get(story_rel) or {}
        story_state = {**raw_story, **(stories.get(story_id) or {})}
        merged_at = _story_finished_at(parent, story_state, children)
        if merged_at is None or not (window_start <= merged_at < window_end):
            continue
        completed_count += 1

        if not children:
            continue
        tracked, touches = owner_touches.evidence(
            top, story_id, story_state, events=events_by_item.get(story_id, []),
        )
        if not tracked:
            continue
        all_touches = set(touches)
        complete = True
        for child in children:
            child_key = str(child.get("id") or "")
            data = selected_data.get(child_key)
            if data is None:
                c_rel = repo.state_path(child_key)
                c_state = dict(states.get(c_rel) or best.get(c_rel) or {})
                c_state["status"] = "merged"
                c_branch = str(c_state.get("branch") or f"task/{child_key.replace('/', '-')}")
                pr = cached_prs.get(c_branch) or {}
                body = pr.get("body") if isinstance(pr.get("body"), str) else ""
                data = time_records.combined(
                    top,
                    child_key,
                    c_state,
                    body,
                    events=events_by_item.get(child_key, []),
                    timings=timings_by_item.get(child_key, []),
                    ended_at=pr.get("mergedAt") or child.get("merged_at"),
                )
            c_state = data.get("state") or {}
            c_events = data.get("events") or []
            c_tracked, c_touches = owner_touches.evidence(top, child_key, c_state, events=c_events)
            c_merge = c_state.get("touch_merge")
            if not (c_tracked and c_merge):
                complete = False
                break
            all_touches.update(c_touches)
            if c_merge != "automated":
                all_touches.add(c_merge)
        if complete:
            story_touches.append(len(all_touches))

    median_story_touches = round(statistics.median(story_touches), 1) if story_touches else None
    return completed_count, median_story_touches, len(story_touches)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def summary(top: Path, view: Item, *, last: int = 30) -> Item:
    """Build the CTO executive summary and deterministic quality retrospective."""
    inventory = board_facts.prs(top, people=True)
    pace = _throughput(view, inventory)
    cached_prs = _cached_prs(top, inventory)
    ordered = _merged_rows(view)
    selected = ordered[:last]

    history = board_reads._machine_history(top)
    stories = history.get("stories") or {}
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

    pr_records = _pr_records(top, cached_prs, {branch for _, _, _, branch in selected_meta})
    selected_data: dict[str, Item] = {}
    for row, key, state, branch in selected_meta:
        pr = pr_records.get(branch) or {}
        body = pr.get("body") if isinstance(pr.get("body"), str) else ""
        selected_data[key] = time_records.combined(
            top,
            key,
            state,
            body,
            events=events_by_item.get(key, []),
            timings=timings_by_item.get(key, []),
            ended_at=pr.get("mergedAt") or row.get("merged_at"),
        )

    cycle_values: list[float] = []
    active_values: list[float] = []
    wait_values: list[float] = []
    unknown_values: list[float] = []
    flow_working_sum = 0.0
    flow_total_sum = 0.0
    measured_flow_items = 0
    partial_flow_items = 0

    touch_counts: list[int] = []
    unknown_human_touches = 0
    reviewed_items = 0
    first_pass_clean = 0
    unknown_review_outcome = 0
    total_extra_rounds = 0
    total_ci_failures = 0
    blocking_findings_caught = 0
    unknown_blocking_dispositions = 0
    partial_history = False
    categories = {bucket: 0 for bucket in CATEGORIES}
    rework_candidates: list[tuple[int, int, str, Item]] = []
    people_items: list[Item] = []

    for row, key, _, branch in selected_meta:
        data = selected_data[key]
        combined_state = data.get("state") or {}
        events = data.get("events") or []
        timings = data.get("timings") or []
        rounds = data.get("rounds") or []

        total_seconds = data.get("total_seconds")
        if total_seconds is None:
            total_seconds = row.get("total_seconds")
        if total_seconds is None and isinstance(row.get("item_time"), dict):
            total_seconds = row["item_time"].get("total_seconds")
        working_seconds = data.get("working_seconds")
        waiting_seconds = data.get("waiting_seconds")
        unknown_seconds = data.get("unknown_seconds")

        if _is_num(total_seconds) and total_seconds >= 0:
            cycle_values.append(float(total_seconds))
        if _is_num(working_seconds) and working_seconds >= 0:
            active_values.append(float(working_seconds))
        if _is_num(waiting_seconds) and waiting_seconds >= 0:
            wait_values.append(float(waiting_seconds))
        if _is_num(unknown_seconds) and unknown_seconds >= 0:
            unknown_values.append(float(unknown_seconds))

        if (
            _is_num(total_seconds) and total_seconds > 0
            and _is_num(working_seconds)
            and _is_num(waiting_seconds)
            and _is_num(unknown_seconds)
        ):
            if unknown_seconds == 0:
                measured_flow_items += 1
                flow_working_sum += float(working_seconds)
                flow_total_sum += float(total_seconds)
            elif unknown_seconds > 0:
                partial_flow_items += 1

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

        item_reviewed = False
        item_first_pass_clean = False
        if represented > 1:
            reviewed_items += 1
            item_reviewed = True
        elif represented == 1:
            outcome = _single_review_outcome(events, timings)
            if outcome == "clean":
                reviewed_items += 1
                first_pass_clean += 1
                item_reviewed = True
                item_first_pass_clean = True
            elif outcome == "blocked":
                reviewed_items += 1
                item_reviewed = True
            else:
                unknown_review_outcome += 1

        caught, unknown_disp = _blocking_findings(events, rounds)
        blocking_findings_caught += caught
        unknown_blocking_dispositions += unknown_disp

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
            elif findings is None and time_records._reviews(entry) > 0 and _has_non_failed_ai_review(entry, events):
                partial_history = True

        if extra_rounds > 0 or ci_failures > 0:
            title = _clean_title(str(row.get("title") or key))
            rework_candidates.append((
                -extra_rounds,
                -ci_failures,
                title.casefold(),
                {"title": title, "extra_rounds": extra_rounds, "ci_failures": ci_failures},
            ))

        people_items.append({
            "row": row,
            "pr": pr_records.get(branch),
            "total_seconds": total_seconds,
            "reviewed": item_reviewed,
            "first_pass_clean": item_first_pass_clean,
            "touches": touches,
        })

    rework_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    rework_items = [item[3] for item in rework_candidates[:5]]

    completed_stories_6w, median_story_touches, stories_with_touches = _story_metrics(
        top, view, pace["window_bounds"], stories, states, best, events_by_item, timings_by_item, cached_prs, selected_data,
    )
    tracked_touch_items = len(touch_counts)
    flow_efficiency_pct = (
        round(100.0 * flow_working_sum / flow_total_sum, 1)
        if measured_flow_items > 0 and flow_total_sum > 0
        else None
    )
    people = board_cto_people.build_people(
        view,
        people_items,
        trends_incomplete=pace["trends_incomplete"],
        weeks_counted=pace["weeks_counted"],
        shipped_total=pace["shipped_total"],
    )

    return {
        "trends_incomplete": pace["trends_incomplete"],
        "shipped_total": pace["shipped_total"],
        "weeks_counted": pace["weeks_counted"],
        "merges_per_week": pace["merges_per_week"],
        "gated_pct": pace["gated_pct"],
        "pace_delta_pct": pace["pace_delta_pct"],
        "active_devs": pace["active_devs"],
        "merges_per_active_dev_week": pace["merges_per_active_dev_week"],
        "merge_mix": pace["merge_mix"],
        "completed_stories_6w": completed_stories_6w,
        "median_cycle_seconds": round(statistics.median(cycle_values), 1) if cycle_values else None,
        "median_active_seconds": round(statistics.median(active_values), 1) if active_values else None,
        "median_wait_seconds": round(statistics.median(wait_values), 1) if wait_values else None,
        "median_unknown_seconds": round(statistics.median(unknown_values), 1) if unknown_values else None,
        "flow_efficiency_pct": flow_efficiency_pct,
        "measured_flow_items": measured_flow_items,
        "partial_flow_items": partial_flow_items,
        "median_human_touches": round(statistics.median(touch_counts), 1) if touch_counts else None,
        "total_human_touches": sum(touch_counts),
        "unknown_human_touches": unknown_human_touches,
        "tracked_touch_items": tracked_touch_items,
        "zero_touch_pct": (
            round(100.0 * sum(1 for c in touch_counts if c == 0) / tracked_touch_items, 1)
            if tracked_touch_items > 0
            else None
        ),
        "autonomous_merge_pct": (
            round(100.0 * sum(1 for c in touch_counts if c <= 1) / tracked_touch_items, 1)
            if tracked_touch_items > 0
            else None
        ),
        "median_story_touches": median_story_touches,
        "stories_with_touches": stories_with_touches,
        "items_analyzed": len(selected),
        "reviewed_items": reviewed_items,
        "first_pass_clean": first_pass_clean,
        "first_pass_clean_rate": round(100.0 * first_pass_clean / reviewed_items, 1) if reviewed_items > 0 else None,
        "unknown_review_outcome": unknown_review_outcome,
        "total_extra_rounds": total_extra_rounds,
        "total_ci_failures": total_ci_failures,
        "blocking_findings_caught": blocking_findings_caught,
        "unknown_blocking_dispositions": unknown_blocking_dispositions,
        "blocking_findings_incomplete": unknown_blocking_dispositions > 0 or partial_history,
        "partial_history": partial_history,
        "categories": categories,
        "rework_items": rework_items,
        "people": people,
    }
