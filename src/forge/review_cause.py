"""Classify, announce, and summarize why a close review ran."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from forge import read_notes, repo, review, review_skip, spotted, time_records

INPUT_CAUSES = (
    ("product", "product code changed"),
    ("tests_workflows", "tests or workflows changed"),
    ("cited", "cited file changed"),
    ("requirements", "requirements changed"),
    ("review_level", "review level changed"),
    ("proof", "proof or functional check changed"),
)
_RUN_KINDS = {
    "work": "Worker",
    "worker": "Worker",
    "ci": "Checks",
    "read": "Plan read",
    "test": "Tests",
    "review": "Review",
}
_EVENT_VERBS = {"run start": "started", "run end": "finished"}


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def review_inputs(
    commit: str,
    item: str,
    top: Path,
    state: dict[str, Any],
    base: str,
    reviewed_level: str | None = None,
    findings: list[Any] | None = None,
    *,
    diff_base: str | None = None,
) -> dict[str, str]:
    """Per-component digests matching the exact inputs hashed by review.fingerprint."""
    base_sha, commit_sha = repo.resolve_commit(top, base), repo.resolve_commit(top, commit)
    ancestor = repo.git(
        "merge-base",
        repo.resolve_commit(top, diff_base) if diff_base else base_sha,
        commit_sha,
        cwd=top,
    )
    changed_list = repo.git("diff", "--name-only", "-z", "--no-renames", ancestor, commit_sha, cwd=top).split("\0")
    named = str(state.get("done_when", ""))
    changed = {
        path for path in changed_list
        if path and (path in named or not path.startswith(review.BOOKKEEPING))
        and path != spotted.PATH and not path.startswith("plans/spotted/")
    }
    if findings is None:
        findings = (state.get("review") or {}).get("findings", [])
    cited_paths = {
        path for f in findings
        if isinstance(f, dict) and (path := str(f.get("file") or ""))
        and not f.get("plan_pending")
        and not path.replace("\\", "/").removeprefix("./").startswith(".factory/")
        and path != spotted.PATH and not path.startswith("plans/spotted/")
    }
    all_paths = changed | cited_paths
    raw = (
        repo.git(
            "--literal-pathspecs", "diff", "--raw", "--no-abbrev", "--no-renames",
            "--no-ext-diff", "--no-color", "-z", ancestor, commit_sha, cwd=top,
        )
        if all_paths else ""
    ).split("\0")
    entries = sorted(
        (entry for entry in zip(raw[::2], raw[1::2]) if entry[1] in all_paths),
        key=lambda entry: entry[1],
    )
    tests_workflows_paths = {path for path in changed if review.CI_REPAIR_PATH.fullmatch(path)}
    product_paths = changed - tests_workflows_paths

    product_digest = _sha256("\0".join(f"{path}\0{entry}" for entry, path in entries if path in product_paths))
    tests_digest = _sha256("\0".join(f"{path}\0{entry}" for entry, path in entries if path in tests_workflows_paths))
    if cited_paths:
        cited_raw = [f"{path}\0{entry}" for entry, path in entries if path in cited_paths]
        listing = repo.git(
            "--literal-pathspecs", "ls-tree", "-r", "-z", commit_sha, "--", *sorted(cited_paths), cwd=top,
        ).split("\0")
        blobs = {
            entry.partition("\t")[2]: entry.partition("\t")[0].split()[-1]
            for entry in listing if "\t" in entry
        }
        cited_blobs = [f"{path}\0{blobs.get(path, '')}" for path in sorted(cited_paths)]
        cited_digest = _sha256("\0".join([*cited_raw, "--", *cited_blobs]))
    else:
        cited_digest = _sha256("")

    key, _, name = item.partition("/")
    if name:
        text = repo.run("git", "show", f"{commit_sha}:plans/{key}.md", cwd=top).stdout
        roadmap = repo.run("git", "show", f"{commit_sha}:plans/roadmap.json", cwd=top)
        items = json.loads(roadmap.stdout).get("items", []) if roadmap.returncode == 0 else []
        entry = next((value for value in items if value.get("key") == key), {})
        req_parts = [text, json.dumps(entry, sort_keys=True), review.task(top, item)[0]]
        req_parts.extend(note.render() for note in read_notes.owed(top, item, None) if not note.owner)
    else:
        req_parts = [str(state.get("why", "")), str(state.get("done_when", ""))]
    requirements_digest = _sha256("\0".join(req_parts))

    level = reviewed_level or review.blocking_level(top, item, state, base_sha, commit_sha, diff_base)
    proof_parts = [
        review.commit_paragraph(top, ancestor, "Functional check:", commit_sha),
        review.before_coding(top, ancestor, commit_sha),
        review.commit_paragraph(top, ancestor, "Proof list:", commit_sha),
    ]
    proof_digest = _sha256("\0".join(proof_parts))

    return {
        "product": product_digest,
        "tests_workflows": tests_digest,
        "cited": cited_digest,
        "requirements": requirements_digest,
        "review_level": level,
        "proof": proof_digest,
    }


def _when(value: Any) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def match_review_timing(
    event: dict[str, Any],
    item_events: list[dict[str, Any]],
    item_timings: list[dict[str, Any]],
    event_index: int | None = None,
) -> dict[str, Any] | None:
    """Match a close review result event to its corresponding timings.jsonl row."""
    outcome = event.get("outcome")
    ev_round = event.get("round")
    ev_at = _when(event.get("at"))
    best: tuple[float, dict[str, Any]] | None = None
    for row in item_timings:
        if row.get("outcome") != outcome:
            continue
        if ev_round is not None and row.get("round") is not None and row.get("round") != ev_round:
            continue
        start = _when(row.get("start"))
        seconds = row.get("seconds")
        if ev_at is not None and start is not None and isinstance(seconds, (int, float)):
            end = start + max(float(seconds), 0.0)
            if start - 2.0 <= ev_at <= end + 10.0:
                gap = abs(ev_at - end)
                if best is None or gap < best[0]:
                    best = (gap, row)
    if best is not None:
        return best[1]
    if event_index is not None and len(item_events) == len(item_timings):
        candidate = item_timings[event_index]
        if (candidate.get("outcome") == outcome
                and (ev_round is None or candidate.get("round") is None or candidate.get("round") == ev_round)):
            return candidate
    return None


def is_model_review(
    event: dict[str, Any],
    item_events: list[dict[str, Any]],
    item_timings: list[dict[str, Any]],
    event_index: int | None = None,
) -> bool:
    """True if a close review result event is a confirmed model review."""
    if "mechanical" in event:
        return event["mechanical"] is False
    if event.get("skipped") or event.get("mechanical_reason"):
        return False
    timing = match_review_timing(event, item_events, item_timings, event_index=event_index)
    return bool(timing and str(timing.get("model") or "").strip())


def classify(
    top: Path,
    item: str,
    state: dict[str, Any],
    base: str,
    head: str,
    previous: dict[str, Any],
    *,
    switch: bool,
    records_only: bool,
    skip: dict[str, str] | None,
    docs_only: bool,
    upgrade_only: bool,
    replayed: bool,
    repairs: bool,
    stale_migration: bool,
    mechanical_invalid: bool,
    decisions: set[str],
    ci_repair: bool | None,
) -> tuple[str, bool, dict[str, str]]:
    """Return (cause, after_clean, current_inputs) for a close review about to run."""
    current = review_inputs(head, item, top, state, base)
    if switch:
        return "automatic merge check", False, current
    if records_only:
        return "records-only review", False, current
    if skip:
        return "skipped review", False, current
    if docs_only:
        return "docs-only review", False, current
    if upgrade_only:
        return "upgrade-only review", False, current

    events = time_records.read(top, "events")
    item_events = [
        e for e in events
        if e.get("item") == item and e.get("event") == "review result" and not e.get("signoff")
    ]
    prev_event = item_events[-1] if item_events else None

    after_clean = False
    if prev_event is not None and prev_event.get("outcome") == "clean":
        if "mechanical" in prev_event:
            after_clean = prev_event["mechanical"] is False
        else:
            item_timings = [
                t for t in time_records.read(top, "timings")
                if t.get("item") == item and t.get("step") == "review"
            ]
            after_clean = is_model_review(prev_event, item_events, item_timings, event_index=len(item_events) - 1)

    if prev_event is not None and prev_event.get("outcome") == "failed":
        cause = "retry after failed review"
    elif not previous:
        cause = "first review"
    elif review.blocking(previous):
        cause = "open findings"
    elif replayed:
        cause = "branch replayed"
    elif repairs:
        cause = "merge repair"
    elif stale_migration:
        cause = "migration review rule"
    elif mechanical_invalid or (decisions and previous.get("mechanical")):
        cause = "mechanical review invalidated"
    elif previous.get("skipped"):
        cause = "changes after skipped review"
    elif ci_repair is False:
        cause = "CI repair not eligible for reuse"
    else:
        saved = previous.get("review_inputs")
        cause = "changed diff"
        if isinstance(saved, dict):
            for key, label in INPUT_CAUSES:
                if saved.get(key) != current.get(key):
                    cause = label
                    break

    return cause, after_clean, current


def refresh_review(result: dict[str, Any], commit: str, item: str, top: Path,
                   state: dict[str, Any], base: str) -> None:
    """Refresh saved review fingerprints and per-component inputs on a reused commit."""
    result.update(
        changed=review.fingerprint(commit, item, top, state, base),
        branch_diff=review.fingerprint(commit, item, top, state, base, branch_diff=True),
        review_inputs=review_inputs(commit, item, top, state, base),
    )


def record_mechanical(
    top: Path,
    item: str,
    state: dict[str, Any],
    changed: str,
    branch_diff: str,
    inputs: dict[str, str],
    *,
    docs_only: bool,
    skip: dict[str, str] | None,
    cause: str,
    after_clean: bool,
    mechanical: bool = True,
) -> dict[str, Any]:
    """Record a clean mechanical close review event and return its saved state dict."""
    head = repo.git("rev-parse", "HEAD", cwd=top)
    extra: dict[str, Any] = {}
    if docs_only:
        extra["mechanical_reason"] = "docs-only"
    if skip:
        extra["skipped"] = skip
    identity = repo.record_event(
        top, item, "review result", commit=head, outcome="clean", findings=[],
        review_round=review.round_number(top, item, state),
        cause=cause, after_clean=after_clean, mechanical=mechanical, **extra,
    )
    return {
        "id": identity, "commit": head, "findings": [], "dismissals": [],
        "review_inputs": inputs, "changed": changed, "branch_diff": branch_diff,
        "mechanical": True, **extra,
    }


def announcement(item: str, cause: str, *, mechanical: bool, after_clean: bool) -> str:
    """Plain-English line printed by forge close when starting a review."""
    if mechanical:
        return f"Running automatic check for {item}: {cause}."
    if after_clean:
        return f"Running AI review for {item} again after a clean review: {cause}."
    return f"Running AI review for {item}: {cause}."


def event_line(event: dict[str, Any]) -> str:
    """Format one recent-activity event line for the board."""
    kind = event.get("event")
    if kind == "worker question":
        return " ".join((event.get("question") or "Worker asked a question").split())
    if kind == "review result":
        base = "Review " + review_skip.label(event)
        cause = event.get("cause")
        return f"{base} ({cause})" if cause else base
    return _RUN_KINDS.get(event.get("kind"), "Run") + " " + _EVENT_VERBS[kind]


def summary(events: list[dict[str, Any]], timings: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize repeat close reviews that ran right after a clean AI review."""
    return {
        "total": 0,
        "by_cause": {},
        "active_seconds": 0.0,
        "caught_blocking": 0,
        "stayed_clean": 0,
    }
