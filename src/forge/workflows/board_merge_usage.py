"""Merge token totals from the pull requests the board already read."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from forge.workflows import item_usage, time_records

Item = dict[str, Any]
STAGES = {"Build": "build", "Review": "review", "Plan read": "read"}
RUN_STAGES = {"work": "build", "worker": "build", "review": "review", "read": "read"}
MANAGED = re.compile(r"<!-- forge:begin -->.*?<!-- forge:end -->", re.S)
NUMBER = r"(\d{1,12}|\d{1,3}(?:,\d{3}){1,3})"
REPORT = re.compile(
    rf"^(Build|Review|Plan read) tokens: input {NUMBER} \(cached {NUMBER}\), output {NUMBER}"
    rf"(?:; {NUMBER} of {NUMBER} runs reported tokens)?(?:; on plan)?[ \t]*\r?$", re.M)


def _models(events: list[Item]) -> dict[str, set[str | None]]:
    models: dict[str, set[str | None]] = defaultdict(set)
    seen = set()
    for event in events:
        if event.get("event") != "run end" or (stage := RUN_STAGES.get(event.get("kind"))) is None:
            continue
        if run := event.get("run_id"):
            if run in seen:
                continue
            seen.add(run)
        if type(event.get("input_tokens")) is int:
            model = event.get("model")
            models[stage].add(model if isinstance(model, str) and model.strip() and not event.get("requested")
                              else None)
    return models


def _structured_stages(record: Item) -> dict[str, Item]:
    """Use the same grouped counts as the published Build, Review and Plan read lines."""
    usage = record.get("usage") or (record.get("summary") or {}).get("usage")
    if not usage:
        return {}
    stages = item_usage.stage_totals(usage)
    for stage, total in stages.items():
        models = {
            (g.get("model") or "").strip() or None for g in usage.get("groups", [])
            if g["activity"] == stage and g["attempts"] > g["unknown_attempts"]
        }
        total["model"] = next(iter(models)) if len(models) == 1 else None
        total["input_tokens"] = item_usage._total_input(total)
    return stages


def _reports(body: str):
    normalized = body.replace("\r\n", "\n")
    managed = MANAGED.search(normalized)
    section = time_records.HISTORY_SECTION.search(managed[0] if managed else normalized)
    if not section:
        return
    blocks = section[0].split(time_records.RESUMED)
    latest = {}
    for block_index, block in enumerate(blocks):
        for match in REPORT.finditer(block):
            latest[match[1]] = (block_index, match)
    if not latest:
        return
    parsed = time_records.view_body(body)
    events = parsed.get("events", [])
    structured = _structured_stages(parsed)
    try:
        usage = time_records.token_usage(events)
        models = _models(events)
    except TypeError:
        # A PR body can contain a record whose run fields cannot be grouped.
        usage, models = {}, {}
    for index, (label, stage) in enumerate(STAGES.items()):
        if label not in latest:
            continue
        block_index, match = latest[label]
        inp, out = (int(match[group].replace(",", "")) for group in (2, 4))
        reported, runs = (int(match[group].replace(",", "")) if match[group] else None for group in (5, 6))
        total = usage.get(stage)
        model = None
        # The machine-readable record describes the last block. Retained text
        # may overlap it and never borrows its counts or model.
        grouped = structured.get(stage)
        if (block_index == len(blocks) - 1 and grouped and grouped["reported"]
                and (inp, out) == (grouped["input_tokens"], grouped["output_tokens"])
                and int(match[3].replace(",", "")) == grouped["cache_read_tokens"]
                and (reported is None or (reported, runs) == (grouped["reported"], grouped["runs"]))):
            model, reported, runs = grouped["model"], grouped["reported"], grouped["runs"]
        elif (block_index == len(blocks) - 1 and total and total["reported"]
                and (inp, out) == (total["input_tokens"], total["output_tokens"])
                and (reported is None or (reported, runs) == (total["reported"], total["runs"]))):
            reported, runs = total["reported"], total["runs"]
            if len(models[stage]) == 1:
                model = next(iter(models[stage]))
        if reported is not None and not 0 < reported <= runs:
            reported = runs = None
        yield model, index, {"stage": label, "tokens": inp + out, "reported": reported, "runs": runs}


def facts(github: Item | None, now: datetime) -> Item | None:
    if not github:
        return None
    cutoff = now - timedelta(days=42)
    groups: dict[str | None, list] = defaultdict(list)
    seen = set()
    partial = False
    for week in github["weeks"]:
        if not week["complete"] and (start := time_records.when(week["start"])):
            partial |= start <= now and cutoff < start + timedelta(weeks=1)
        for pr in week["prs"]:
            number = pr.get("number")
            if (type(number) is not int or number in seen or pr.get("state") != "MERGED"
                    or not (at := time_records.when(pr.get("mergedAt"))) or not cutoff <= at <= now):
                continue
            seen.add(number)
            for model, index, row in _reports(pr.get("body") or ""):
                row.update(title=pr.get("title"), url=pr.get("url"))
                groups[model].append(((-row["tokens"], -at.timestamp(), -number, index), row))
    return {"partial": partial, "groups": [
        {"model": model, "rows": [row for _, row in sorted(groups[model], key=lambda entry: entry[0])[:10]]}
        for model in sorted(groups, key=lambda name: (name is None, (name or "").casefold(), name or ""))
    ]}
