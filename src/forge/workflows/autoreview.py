"""Autoreview's process output and finding schema at the external tool boundary."""
from __future__ import annotations

import contextlib
import json
import re
from functools import partial
from pathlib import Path
from typing import Any

from forge import run_usage
from forge.workflows import repo_runtime as repo
from forge.adapters import autoreview as transport
from forge.adapters.autoreview import (
    CODEX_DOTTED_TRUST_FAILURE as CODEX_DOTTED_TRUST_FAILURE,
    UNREADABLE_ANTIGRAVITY_REPLY, interruption as interruption,
)
from forge.state import score
from forge.workflows import lane_state as machine, resources, read_notes

PRIORITIES = ("P0", "P1", "P2", "P3")
TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
REPAIR_FOLLOWUP = "Follow-up: new finding below P0 in a repair review"
capture = partial(transport.capture, agent_process=machine.agent_process)


def repair_findings(findings: list[dict[str, Any]], previous: dict[str, Any],
                    history: list[dict[str, Any]]) -> None:
    """Keep repair reviews on earlier findings, new P0s and mandatory gates."""
    repair = previous.get("status") == "blocked" and not previous.get("skipped")
    earlier = {score.identity(f["file"], f["title"]) for f in previous.get("findings", [])}
    followups = {score.identity(f["file"], f["title"]) for old in history
                 for f in old.get("findings", []) if f.get("follow_up") == REPAIR_FOLLOWUP}
    for finding in findings:
        title = re.sub(r"^\[P[0-3]\]\s*", "", finding["title"].strip())
        key = score.identity(finding["file"], finding["title"])
        if read_notes.PLAN_CHECK.match(key[1]):
            continue
        if not score.holds(finding, "P0") and (key in followups or (repair and key not in earlier
                and not score.MUST.match(title)
                and not re.match(r"Gate\s*:", title, re.I)
                and not (re.match(r"Simpler\s*:", title, re.I)
                         and score.severity(finding) == "P1" and score.holds(finding)))):
            finding["follow_up"] = REPAIR_FOLLOWUP


def generated_paths(tree: Path, start: str, head: str, paths: list[str]) -> set[str]:
    """Generated text on either side, shared by the diff and its design context."""
    marked = {path for path in paths if path.lower().endswith((".map", ".min.js", ".min.css"))}
    if not paths:
        return marked
    attributes = sorted({(parent / ".gitattributes").as_posix()
                         for path in paths for parent in Path(path).parents})
    blobs = repo.blob_bytes(tree, [f"{ref}:{path}" for path in attributes for ref in (start, head)])
    marked |= repo.generated_files(tree, paths, start)
    if any(blobs.get(f"{start}:{path}") != blobs.get(f"{head}:{path}") for path in attributes):
        marked |= repo.generated_files(tree, paths, head)
    for path in paths:
        if path in marked:
            continue
        for ref in (start, head):
            lines = repo.blob_texts(tree, [f"{ref}:{path}"]).get(f"{ref}:{path}", "").splitlines()
            if sum(len(line) > 1000 for line in lines) > len(lines) / 2:
                marked.add(path)
                break
    return marked


def hide_generated(tree: Path, start: str, head: str, *, source: Path | None = None,
                   source_head: str = "",
                   adoption: tuple[str, dict[str, Any]] | None = None) -> tuple[str, str]:
    """Summaries and a filtered base; omit exact paths from both review trees."""
    records = repo.git("diff", "--raw", "--numstat", "-z", "--no-renames",
                       start, head, cwd=tree).split("\0")
    deleted, modes, index = [], {}, 0
    while records[index].startswith(":"):
        path = records[index + 1]
        _, mode, _, _, status = records[index].split()
        if status == "D":
            deleted.append(path)
        modes[path] = mode
        index += 2
    counts = {row[2]: row[:2] for record in records[index:]
              if len(row := record.split("\t", 2)) == 3}
    installed: set[str] = set()
    if adoption:
        from forge.workflows import sync_output as sync

        before, cfg = adoption
        # Pre-existing paths may contain team rules or settings even when sync writes them.
        existing = set(repo.git("ls-tree", "-r", "-z", "--name-only", before, cwd=tree).split("\0"))
        candidates = [path for path, mode in modes.items()
                      if path not in existing and path not in {"forge.toml", "AGENTS.md"}
                      and (mode == "100644" or mode == "100755" and path in resources.EXECUTABLE)]
        installed = sync.synced(source or tree, cfg, before, source_head or head, candidates)
    active = [path for path in counts if path not in deleted and path not in installed]
    # Ordinary reviews read original commits through the command's existing reader.
    # Sign-off's synthetic trees are available only inside the review clone.
    marked = generated_paths(source or tree, start, source_head or head,
                             [path for path in active if "-" not in counts[path]])
    generated = [path for path in active if path in marked or "-" in counts[path]]
    omitted = deleted + generated + sorted(installed)
    if not omitted:
        return "", ""
    sizes = {}
    for ref in (start, head):
        sizes[ref] = {path: fields[3] for record in repo.git(
            "ls-tree", "-r", "-l", "-z", ref, cwd=tree).split("\0")
            if (path := record.partition("\t")[2])
            and len(fields := record.partition("\t")[0].split()) == 4}
    # update-index removes exact entries: a deleted file must not hide its new descendants.
    # Feed paths on stdin so large folder removals cannot exceed Windows' argv limit.
    filtered = {}
    for ref in (head, start):
        repo.git("read-tree", ref, cwd=tree)
        repo.run("git", "update-index", "--force-remove", "-z", "--stdin", cwd=tree,
                 input="\0".join(omitted) + "\0").check_returncode()
        filtered[ref] = repo.git("write-tree", cwd=tree)
    base = repo.git("commit-tree", filtered[start], "-p", start,
                    "-m", "Review base without deleted and generated files' contents", cwd=tree)
    snapshot = repo.git("commit-tree", filtered[head], "-p", base,
                        "-m", "Branch head without deleted and generated files' contents", cwd=tree)
    repo.git("checkout", "-q", "-f", "--detach", snapshot, cwd=tree)
    summaries = [f"deleted: {path} ({sizes[start][path]} bytes)" for path in deleted]
    summaries += [f"{path}: - added, - removed" for path in deleted if "-" in counts[path]]
    summaries += [f"generated: {path} ({sizes[head][path]} bytes)\n"
                  f"  {path}: {counts[path][0]} added, {counts[path][1]} removed"
                  for path in generated]
    if not summaries:
        return "", base
    return ("\n\n## Generated files\n\nEach listed change is committed at the real branch head with the listed line counts. "
            "The review tree omits these paths from both sides to keep their contents out of "
            "the diff. A missing or untracked copy in the review tree is not a finding. "
            "Review these files by path and size only; do not read their content:\n"
            + "\n".join(f"- {line}" for line in summaries)), base


def _codex_exec_tokens(usage: dict[str, Any]) -> dict[str, int | None]:
    return run_usage.codex_tokens({
        "inputTokens": usage.get("input_tokens"),
        "cachedInputTokens": usage.get("cached_input_tokens"),
        "cacheWriteInputTokens": usage.get("cache_write_input_tokens"),
        "outputTokens": usage.get("output_tokens"),
        "reasoningOutputTokens": usage.get("reasoning_output_tokens"),
    })


def _result_model(event: dict[str, Any]) -> str | None:
    model = event.get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    model_usage = event.get("modelUsage") or event.get("model_usage")
    if isinstance(model_usage, dict) and len(model_usage) == 1:
        key = next(iter(model_usage))
        if isinstance(key, str) and key.strip():
            return key.strip()
    return None


def collect(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Read each engine process's stream into the legacy summary and per-attempt records."""
    runs: list[dict[str, Any]] = []
    attempts: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.jsonl")):
        with contextlib.suppress(OSError):
            calls: list[dict[str, Any]] = []
            attempt: dict[str, Any] | None = None
            provider_model: str | None = None
            provider_billing = "unknown"
            thread_id: str | None = None
            codex_usage: dict[str, Any] | None = None
            claude_results: dict[str, dict[str, int | None]] = {}
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                usage = event.get("usage")
                if kind == "forge.attempt":
                    if event.get("event") == "start" and isinstance(event.get("attempt_id"), str):
                        attempt = {
                            "attempt_id": event["attempt_id"],
                            "family": event.get("family"),
                            "started_at": event.get("started_at"),
                            "ended_at": None,
                            "duration_seconds": None,
                            "status": "interrupted",
                        }
                    elif event.get("event") == "end" and attempt and event.get("attempt_id") == attempt["attempt_id"]:
                        attempt["ended_at"] = event.get("ended_at")
                        attempt["duration_seconds"] = event.get("duration_seconds")
                        attempt["status"] = event.get("status") or "failed"
                elif kind == "thread.started":
                    thread_id = event.get("thread_id") if isinstance(event.get("thread_id"), str) else thread_id
                    calls.append({"chat": event.get("thread_id")})
                elif kind in ("turn.completed", "turn.failed") and isinstance(usage, dict) and calls:
                    # Codex's last turn holds this process's running token total, including failures.
                    codex_usage = usage
                    calls[-1].update({key: usage[key] for key in TOKENS if type(usage.get(key)) is int})
                elif kind == "system" and event.get("subtype") == "init":
                    if isinstance(event.get("model"), str) and event["model"].strip():
                        provider_model = event["model"].strip()
                    billing = run_usage.normalize_claude_billing(event.get("apiKeySource"))
                    if billing != "unknown":
                        provider_billing = billing
                elif kind == "forge.usage" and isinstance(usage, dict):
                    calls.append({"chat": event.get("session_id"),
                                  **{key: usage.get(key) for key in TOKENS}})
                elif kind == "result" and isinstance(usage, dict):
                    thread_id = event.get("session_id") if isinstance(event.get("session_id"), str) else thread_id
                    provider_model = _result_model(event) or provider_model
                    normalized = run_usage.claude_tokens(usage)
                    if run_usage.has_usage(normalized):
                        raw_uuid = event.get("uuid")
                        key = raw_uuid.strip() if isinstance(raw_uuid, str) and raw_uuid.strip() else f"anon:{len(claude_results)}"
                        claude_results[key] = normalized
                    calls.append({"chat": event.get("session_id"), **repo.claude_tokens(usage)})
            runs.extend(calls)
            if attempt is not None:
                family = attempt.get("family")
                if family == "codex":
                    tokens = _codex_exec_tokens(codex_usage) if codex_usage else None
                elif family == "claude":
                    tokens = run_usage._sum_tokens(claude_results.values()) if claude_results else None
                else:
                    tokens = None
                attempts.append({
                    **attempt,
                    "model": provider_model,
                    "billing": provider_billing,
                    "thread_id": thread_id,
                    "tokens": tokens,
                })
            path.unlink()
    if not runs:
        return {}, attempts
    return {"chat": runs[0]["chat"], **{key: sum(counts) if (counts := [
        run[key] for run in runs if type(run.get(key)) is int]) else None for key in TOKENS}}, attempts


def spent(folder: Path) -> dict[str, Any]:
    """Sum the engine processes' separate streams and keep the first chat."""
    return collect(folder)[0]


def record_attempts(
    top: Path,
    item: str,
    attempts: list[dict[str, Any]],
    *,
    run_id: str | None = None,
    round_number: int | None = None,
    role: str = "primary",
    fallback_model: str | None = None,
) -> None:
    """Record one receipt per launched Codex or Claude review engine process."""
    if not attempts:
        return
    owner = run_usage.starter(top)
    for entry in attempts:
        receipt = run_usage.build_receipt(
            item,
            "review",
            attempt_id=entry.get("attempt_id"),
            run_id=run_id,
            family=entry.get("family"),
            model=entry.get("model") or fallback_model,
            starter_name=owner,
            billing=entry.get("billing") or "unknown",
            started_at=entry.get("started_at"),
            ended_at=entry.get("ended_at"),
            duration_seconds=entry.get("duration_seconds"),
            status=entry.get("status") or "unknown",
            role=role,
            thread_id=entry.get("thread_id"),
            tokens=entry.get("tokens"),
        )
        run_usage.record_attempt(top, receipt, round_number=round_number)


def findings(code: int, last: str, raw: str | None, strict: bool) -> tuple[list[dict[str, Any]], str]:
    if code == 1 and last.startswith(UNREADABLE_ANTIGRAVITY_REPLY):
        return [], last
    try:
        # Decode first: JSON represents null characters as escaped text.
        report = json.loads(raw or "", object_hook=lambda fields: {
            key: value.replace("\0", "") if isinstance(value, str) else value
            for key, value in fields.items()})
    except (OSError, ValueError):
        report = None
    if code not in (0, 1, 2) or not isinstance(report, dict):
        return [], last or f"it exited with code {code}"
    # The helper moves a finding pinned outside the changed files to scope_rejected_findings and
    # calls the review incomplete for it. Ordinary reviews keep those findings; sign-off requires
    # a complete run even when rejected findings are present.
    rejected = report.get("scope_rejected_findings") or []
    if (strict or not rejected) and (code == 2 or report.get("review_status") == "incomplete"):
        return [], "it reported the review as incomplete"
    if strict and report.get("review_status") not in (
            "scoped-clean", "findings", "filtered", "incorrect"):
        return [], "it did not report a completed review"
    raw = report.get("findings")
    findings = ([_finding(f, strict=strict) for f in [*raw, *rejected]]
                if isinstance(raw, list) and isinstance(rejected, list) else [None])
    if None in findings:
        return [], "it wrote findings Forge cannot read"
    if not findings and report.get("overall_correctness") == "patch is incorrect":
        return [], "it called the patch incorrect without naming a finding"
    return findings, ""  # type: ignore[return-value] -- None already checked above


def _changes_migration(top: Path, base: str, head: str) -> bool:
    return bool(repo.git("diff", "--name-only", "-z", "--no-renames", "--diff-filter=AMT",
                         f"{base}...{head}", "--", ":(glob)**/migrations/**",
                         ":(glob)**/alembic/versions/**", cwd=top))


def stale_migration_floor(result: dict[str, Any], top: Path, base: str, head: str) -> bool:
    """Earlier reviews stored the floored score in place of the reviewer's score."""
    return any(f.get("migration_floor")
               or ((line := score.LINE.search(f["body"])) and "(floor: migration)" in line[0])
               for f in score.open_findings(result)) and not _changes_migration(top, base, head)


def migration_floor(findings: list[dict[str, Any]], top: Path, base: str, head: str) -> None:
    """Apply the migration floor using the full change, including earlier repair rounds."""
    if not findings or not _changes_migration(top, base, head):
        return
    for finding in findings:
        if not finding["title"].startswith("Later:") and score.FLOORS[2][0].search(
                f"{finding['title']}\n{finding['body']}"):
            finding["migration_floor"] = True
        # Findings already at Harm 4 or above may carry a security or data-loss floor label.
        if (current := score.of(finding)) and current[2] < 4:
            scores, body = score.normalise(finding["title"], finding["body"])
            if scores:
                finding["gain"], finding["work"], finding["harm"] = scores
                finding["body"] = body


def _finding(raw: Any, *, strict: bool) -> dict[str, Any] | None:
    """The fields Forge uses from one finding, or None when they can't be read."""
    where = raw.get("code_location") if isinstance(raw, dict) else None
    if not isinstance(where, dict) or raw.get("priority") not in PRIORITIES:
        return None
    title = str(raw.get("title", ""))
    body = str(raw.get("body", ""))
    category = str(raw.get("category", "")).strip().casefold().replace("_", " ").replace("-", " ")
    if category in ("security", "data loss") and not any(
            name == category and pattern.search(body) for pattern, name in score.FLOORS[:2]):
        body += f"\nRaise: {category.capitalize()}"
    migration = strict and not title.startswith("Later:") and bool(score.FLOORS[2][0].search(f"{title}\n{body}"))
    scores, body = score.normalise(title, body, migration=strict)
    return {"priority": raw["priority"], "title": title, "body": body,
            **(dict(zip(("gain", "work", "harm"), scores)) if scores else {}),
            **({"migration_floor": True} if migration else {}),
            "file": str(where.get("file_path", "")), "line": where.get("line", 0)}
