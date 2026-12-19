"""Finished item totals for the board's on-demand UTC date range."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from forge import board, repo
from forge.workflows import board_facts, item_time, releases, time_records

Item = dict[str, Any]


def report(top: Path, query: dict[str, list[str]], *, machine_board_fn=None) -> Item:
    preset = query.get("preset", [""])[0]
    end = board._when(repo.now()).date()
    start = None
    if preset == "custom":
        first, last = query.get("from", [""])[0], query.get("to", [""])[0]
        try:
            start, end = date.fromisoformat(first), date.fromisoformat(last)
        except ValueError:
            return {"error": "Enter both dates in YYYY-MM-DD format."}
        if (first, last) != (start.isoformat(), end.isoformat()) or start > end:
            return {"error": "Enter dates in YYYY-MM-DD format with the earlier date first."}
    elif preset in ("last-7-days", "last-30-days"):
        start = end - timedelta(days=6 if preset == "last-7-days" else 29)
    elif preset != "this-release":
        return {"error": "Choose a date range."}

    history = board._machine_history(top)
    sources = {}
    view = machine_board_fn(top, history, trim=False, summary=True, time_sources=sources)
    incomplete = False
    if not start and view["releases"]:
        tagged = board._when(releases.latest_date(top, view["releases"]))
        if tagged:
            start = tagged.date()
        else:
            incomplete = True

    def lookup(*args: str) -> dict[str, Item]:
        nonlocal incomplete
        rows = board_facts._listing(top, "merged", *args, fields="headRefName,mergedAt,body")
        if rows is None or len(rows) >= 1000:
            incomplete = True
        return {row["headRefName"]: row for row in rows or [] if isinstance(row.get("headRefName"), str)}

    prs = lookup("--search", f"merged:{start or '*'}..{end}")
    parents = view["items"]
    completed = {}
    for parent in parents:
        for row in [parent, *parent["children"]]:
            key = row["id"]
            _, branch, _ = sources[key]
            if row["kind"] != "story" and (merged := prs.get(branch, {}).get("mergedAt")):
                row["merged_at"] = merged
            if at := board._when(row.get("merged_at")):
                completed[key] = at
    if start is None:
        start = min((at.date() for at in completed.values()), default=end)
    selected = {key for key, at in completed.items() if start <= at.date() <= end}
    events = board._event_history(top)[1]
    timings: dict[str, list[Item]] = {}
    for timing in time_records.read(top, "timings"):
        timings.setdefault(timing.get("item"), []).append(timing)

    def account(row: Item) -> Item:
        nonlocal incomplete
        key = row["id"]
        state, branch, body = sources[key]
        if row["kind"] != "story":
            state = {**state, "status": "merged"}
            # A selected story owns all its parts, even outside the requested dates.
            if key not in selected and branch not in prs and not body:
                prs.update(lookup("--head", branch))
            if repo.state_path(key) in history["states"] and not (prs.get(branch, {}).get("body") or body):
                incomplete = True
        pr = prs.get(branch, {})
        return time_records.combined(top, key, state, pr.get("body") or body,
            events=events.get(key, []), timings=timings.get(key, []),
            ended_at=pr.get("mergedAt") or row.get("merged_at"))

    items = []
    counts = dict.fromkeys(("story", "task", "fix"), 0)
    seconds = dict.fromkeys(item_time.CAUSES, 0)
    missing = 0
    for parent in parents:
        for row in [parent] if parent["id"] in selected else parent["children"]:
            if row["id"] not in selected:
                continue
            data = account(row)
            elapsed = data["item_time"]
            if row["kind"] == "story":
                notes = board._read(top, history["landed"], f"plans/{row['id']}.read.md", history)
                reads = board_facts.read_history(notes, history["past notes"])
                elapsed = item_time.story_account([data, *map(account, row["children"])], reads,
                                                  end=completed[row["id"]])
            counts[row["kind"]] += 1
            if elapsed["total_seconds"] is None:
                missing += 1
            else:
                for cause, value in elapsed["seconds"].items():
                    seconds[cause] += value
            items.append({**{field: row[field] for field in ("id", "kind", "title", "merged_at")},
                          "item_time": elapsed})
    items.sort(key=lambda row: row["id"])
    items.sort(key=lambda row: completed[row["id"]], reverse=True)
    return {"from": str(start), "to": str(end), "seconds": seconds, "total_seconds": sum(seconds.values()),
            "counts": counts, "items": items, "incomplete": incomplete, "missing_elapsed_count": missing}
