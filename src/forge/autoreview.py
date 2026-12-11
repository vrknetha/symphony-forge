"""Autoreview's process output and finding schema at the external tool boundary."""
from __future__ import annotations

import contextlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from forge import machine, read_notes, repo, score

PRIORITIES = ("P0", "P1", "P2", "P3")
TOKENS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
REPAIR_FOLLOWUP = "Follow-up: new finding below P0 in a repair review"
UNREADABLE_ANTIGRAVITY_REPLY = "Unreadable Antigravity reply: "
CODEX_DOTTED_TRUST_FAILURE = "Codex rejected the review folder's trust setting because the folder path contains a dot"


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
                and not re.match(r"Gate\s*:", title, re.I))):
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
        from forge import sync

        before, cfg = adoption
        # Pre-existing paths may contain team rules or settings even when sync writes them.
        existing = set(repo.git("ls-tree", "-r", "-z", "--name-only", before, cwd=tree).split("\0"))
        candidates = [path for path, mode in modes.items()
                      if path not in existing and path not in {"forge.toml", "AGENTS.md"}
                      and (mode == "100644" or mode == "100755" and path in sync.EXECUTABLE)]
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


def spent(folder: Path) -> dict[str, Any]:
    """Sum the engine processes' separate streams and keep the first chat."""
    runs: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.jsonl")):
        with contextlib.suppress(OSError):
            calls: list[dict[str, Any]] = []
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                usage = event.get("usage")
                if event.get("type") == "thread.started":
                    calls.append({"chat": event.get("thread_id")})
                elif event.get("type") in ("turn.completed", "turn.failed") and isinstance(usage, dict) and calls:
                    # Codex's last turn holds this process's running token total, including failures.
                    calls[-1].update({key: usage[key] for key in TOKENS if type(usage.get(key)) is int})
                elif event.get("type") == "forge.usage" and isinstance(usage, dict):
                    calls.append({"chat": event.get("session_id"),
                                  **{key: usage.get(key) for key in TOKENS}})
                elif event.get("type") == "result" and isinstance(usage, dict):
                    calls.append({"chat": event.get("session_id"), **repo.claude_tokens(usage)})
            runs.extend(calls)
            path.unlink()
    if not runs:
        return {}
    return {"chat": runs[0]["chat"], **{key: sum(counts) if (counts := [
        run[key] for run in runs if type(run.get(key)) is int]) else None for key in TOKENS}}


def interruption(reason: str, log: Path) -> str:
    if reason.startswith(UNREADABLE_ANTIGRAVITY_REPLY) or re.search(
            r"invalid body|unsupported model|sign.in|permission|configuration", reason, re.I):
        return ""
    detail = reason + ("\n" + log.read_text(encoding="utf-8", errors="replace") if log.is_file() else "")
    if re.search(r"at capacity|overloaded", detail, re.I):
        return "capacity"
    if any(marker.casefold() in detail.casefold() for marker in repo.NETWORK) or re.search(
        r"connection (?:failed|refused|error)|"
        r"network (?:is )?unreachable|temporary failure in name resolution|fetch failed|request timed out|"
        r"ETIMEDOUT|ECONNRESET|ECONNREFUSED|EHOSTUNREACH|ENETUNREACH", detail, re.I):
        return "connection"
    return ""


def capture(argv: list[str], cwd: Path, out: Path, selected: dict[str, str], top: Path,
            item: str, run_id: str | None = None, *,
            env: dict[str, str] | None = None) -> tuple[int, str, str | None]:
    """Run Autoreview once and collect its original report for the coordinator."""
    from forge import review_process  # importing it here avoids sync's hook-import cycle
    out.unlink(missing_ok=True)
    # The run's output file: what a person sees when they open the run from the pane.
    log = repo.forge_dir(top) / f"review-{run_id}.log" if run_id else None
    antigravity = env is not None and env.get("FORGE_REVIEW_ENGINE") == "antigravity"
    engine_started = not antigravity
    launch_failure = ""
    with (review_process.owned(argv, cwd, env=env) as proc,
          log.open("wb") if log else contextlib.nullcontext() as saved,
          machine.agent_process(proc, log)):
        last = ""
        pending = b""
        for line in proc.stdout or []:  # streamed as bytes: its progress is how a person watches it
            line = line.replace(b"\0", b"")
            # Claude's failure trailer contains its result JSON. Hold it until we
            # can name a sign-in failure without printing the raw result first.
            if not antigravity and "claude" in argv and (pending or line.lstrip().startswith(b"{")
                                                        or b"claude engine failed" in line):
                pending += line
                last = line.decode("utf-8", "replace").strip() or last
                continue
            if not engine_started:
                # The helper's engine label and model describe its placeholder runner.
                if line.startswith((b"engine: ", b"model: ", b"thinking: ", b"fallback_model: ")):
                    continue
                engine_started = line.startswith(b"Antigravity runs ")
            sys.stderr.buffer.write(line)
            sys.stderr.flush()
            if saved:
                saved.write(line)
                saved.flush()
            last = line.decode("utf-8", "replace").strip() or last
            if "codex" in argv and re.match(
                    r"Error: unknown configuration field `projects\.\*\.[^`]+` for -c/--config\.", last):
                launch_failure = CODEX_DOTTED_TRUST_FAILURE
            if match := re.fullmatch(r"(model|thinking): (.*)", last):
                selected[{"model": "model", "thinking": "effort"}[match[1]]] = match[2]
            elif match := re.fullmatch(
                    r"codex model \S+ is unavailable for this account; retrying with (\S+)", last):
                selected["model"] = match[1]
            if run_id and line.strip():
                repo.record_progress(top, item, run_id, step=" ".join(last.split()), **selected)
        code = proc.wait()
    trailer = pending.decode("utf-8", "replace")
    for match in re.finditer(r"(?m)^\s*\{", trailer):
        try:
            result, _ = json.JSONDecoder().raw_decode(trailer[match.end() - 1:])
        except ValueError:
            continue
        if (result.get("is_error") is True and isinstance(result.get("result"), str)
                and result["result"].startswith("Not logged in")):
            raise repo.Refused("Claude is not signed in. Next: run claude and sign in, "
                               f"then forge close {item}.", "")
    if pending:
        sys.stderr.buffer.write(pending)
        sys.stderr.flush()
    try:
        raw = out.read_text(encoding="utf-8")
    except (OSError, ValueError):
        raw = None
    return code, launch_failure if code and raw is None and launch_failure else last, raw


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
    return findings, ""  # type: ignore[return-value]


def _changes_migration(top: Path, base: str, head: str) -> bool:
    return bool(repo.git("diff", "--name-only", "-z", "--no-renames", "--diff-filter=AMT",
                         f"{base}...{head}", "--", ":(glob)**/migrations/**",
                         ":(glob)**/alembic/versions/**", cwd=top))


def stale_migration_floor(result: dict[str, Any], top: Path, base: str, head: str) -> bool:
    """Earlier reviews stored the floored score in place of the reviewer's score."""
    return any((line := score.LINE.search(f["body"])) and "(floor: migration)" in line[0]
               for f in score.open_findings(result)) and not _changes_migration(top, base, head)


def migration_floor(findings: list[dict[str, Any]], top: Path, base: str, head: str) -> None:
    """Apply the migration floor using the full change, including earlier repair rounds."""
    if not findings or not _changes_migration(top, base, head):
        return
    for finding in findings:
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
    scores, body = score.normalise(title, body, migration=strict)
    return {"priority": raw["priority"], "title": title, "body": body,
            **(dict(zip(("gain", "work", "harm"), scores)) if scores else {}),
            "file": str(where.get("file_path", "")), "line": where.get("line", 0)}
