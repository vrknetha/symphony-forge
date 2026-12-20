"""Confirmed regression attribution on fixes and escape-rate collection."""
from __future__ import annotations

import copy
import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forge.git import transport
from forge.workflows import repo_runtime as repo

_ESCAPES_CACHE_LOCK = threading.Lock()
_ESCAPES_CACHE: dict[Path, tuple[str, dict[str, Any]]] = {}

KINDS = ("fix-forward", "revert", "release-failure")
DEFAULT_KIND = "fix-forward"
_PR_NUMBER = re.compile(r"#?([1-9][0-9]*)")
_HEX_SHA = re.compile(r"[0-9a-fA-F]{4,40}")
_MESSAGE_PR = re.compile(r"^Merge pull request #([1-9][0-9]*)(?!\d)|\(#([1-9][0-9]*)\)\s*$")
_FIX_REL = re.compile(r"\.factory/fixes/([^/]+)\.json")
_REVERTS_COMMIT = re.compile(r"\bThis reverts commit ([0-9a-fA-F]{4,40})(?=\.|,|\s|$)")
_UNATTRIBUTED_SIGNAL = re.compile(r"\b(?:revert(?:s|ed|ing)?|regressions?)\b", re.IGNORECASE)


def default_ref(top: Path) -> str:
    """Refresh and return the remote default branch ref, falling back locally if offline."""
    repo.fetch_tags(cwd=top, prune=True)
    default = repo.default_branch(top)
    fetched = f"origin/{default}"
    found = repo.run("git", "rev-parse", "-q", "--verify", f"{fetched}^{{commit}}", cwd=top).returncode
    return fetched if found == 0 else default


def _is_ancestor(top: Path, commit: str, base: str) -> bool:
    if not _HEX_SHA.fullmatch(commit):
        return False
    return repo.run("git", "merge-base", "--is-ancestor", commit, base, cwd=top).returncode == 0


def _pr_from_text(text: str) -> int | None:
    subject = text.splitlines()[0].strip() if text else ""
    match = _MESSAGE_PR.search(subject)
    return int(match.group(1) or match.group(2)) if match else None


def _pr_from_message(top: Path, commit: str) -> int | None:
    done = repo.run("git", "log", "-1", "--format=%B", commit, cwd=top)
    return _pr_from_text(done.stdout) if done.returncode == 0 else None


def _pr_from_state(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    for key in ("pr", "pull_request"):
        value = data.get(key)
        if type(value) is int:
            return value
        if isinstance(value, dict) and type(value.get("number")) is int:
            return value["number"]
    return None


def _pr_from_record(blob: str) -> int | None:
    try:
        return _pr_from_state(json.loads(blob))
    except ValueError:
        return None


def _landing_commit(top: Path, base: str, rel: str) -> str | None:
    for extra in (("--diff-filter=A",), ()):
        done = repo.run("git", "log", "--first-parent", "-m", *extra, "--format=%H", "-1",
                        base, "--", rel, cwd=top)
        if done.returncode == 0 and (sha := done.stdout.strip().splitlines()[:1]):
            return sha[0]
    return None


def _resolve_pr(top: Path, base: str, number: int, label: str, retry: str) -> str | None:
    done = repo.run("gh", "pr", "view", str(number), "--json",
                    "number,state,mergeCommit,baseRefName", cwd=top)
    if done.returncode == 0:
        try:
            data = json.loads(done.stdout)
        except ValueError:
            data = None
        if isinstance(data, dict):
            if data.get("state") != "MERGED":
                raise repo.Refused(f"Pull request #{number} is not merged on {label}.", retry)
            oid = (data.get("mergeCommit") or {}).get("oid")
            if not isinstance(oid, str) or not _is_ancestor(top, oid, base):
                raise repo.Refused(
                    f"Pull request #{number} is not in the merged history of {label}.", retry)
            return oid

    # Offline or gh unavailable: fall back to matching (#N) or Merge pull request #N on base.
    log = repo.run("git", "log", "--first-parent", "--fixed-strings", f"--grep=#{number}",
                   "--format=%H%x00%B%x1e", base, cwd=top)
    if log.returncode != 0:
        return None
    pattern = re.compile(rf"(?:\(#{number}\)|Merge pull request #{number}(?!\d))")
    matches = []
    for entry in log.stdout.split("\x1e"):
        sha, sep, body = entry.strip().partition("\x00")
        if sep and sha and pattern.search(body):
            matches.append(sha)
    if len(matches) > 1:
        raise repo.Refused(
            f"Pull request #{number} matches multiple commits on {label}. Pass the commit SHA instead.",
            retry)
    return matches[0] if matches else None


def resolve_regression(
    top: Path,
    base: str,
    origin: str | None,
    kind: str | None,
    *,
    current_item: str | None = None,
    existing: dict[str, Any] | None = None,
    fix: str | None = None,
) -> dict[str, Any] | None:
    """Validate and resolve --regression-of / --escape-kind against the default branch history."""
    retry = (f'forge fix amend {fix} --regression-of <origin> --because "<why>"'
             if fix else 'forge fix start "<why>" --done "<done when>" --regression-of <origin>')
    if origin is None and kind is None:
        return None
    if kind is not None and kind not in KINDS:
        raise repo.Refused(
            f"{kind!r} is not a valid escape kind; use fix-forward, revert, or release-failure.",
            retry)
    if origin is None:
        if existing:
            return {**existing, "kind": kind}
        raise repo.Refused(
            "--escape-kind requires --regression-of to name the originating merged change.", retry)

    raw = origin.strip()
    if not raw or "\n" in raw:
        raise repo.Refused(
            "--regression-of needs a one-line merged item, pull request number, or commit SHA.",
            retry)
    if current_item and raw == current_item:
        raise repo.Refused(f"Fix {current_item} cannot be a regression of itself.", retry)

    resolved_kind = (kind if kind is not None
                     else (existing["kind"] if existing and existing.get("kind") in KINDS
                           else DEFAULT_KIND))
    label = f"origin/{repo.default_branch(top)}"

    # 1. Merged Forge story part (KEY/TASK) or fix slug.
    item_match = repo.ITEM.fullmatch(raw)
    if item_match and (item_match["task"] or item_match["fix"]):
        rel = repo.state_path(raw)
        blob = repo.read_blob(top, f"{base}:{rel}")
        if blob is not None:
            commit = _landing_commit(top, base, rel)
            if not commit:
                raise repo.Refused(
                    f"Could not find the landing commit for {raw} on {label}.", retry)
            pr = _pr_from_record(blob) or _pr_from_message(top, commit)
            return {"origin": raw, "kind": resolved_kind, "commit": commit, "item": raw, "pr": pr}

    # 2. Pull request number (#123 or 123).
    if pr_match := _PR_NUMBER.fullmatch(raw):
        number = int(pr_match.group(1))
        commit = _resolve_pr(top, base, number, label, retry)
        if commit is not None:
            return {"origin": f"#{number}", "kind": resolved_kind, "commit": commit,
                    "item": None, "pr": number}
        if raw.startswith("#") or len(raw) < 4:
            raise repo.Refused(
                f"Pull request #{number} was not found in the merged history of {label}.", retry)

    # 3. Commit SHA (full or unambiguous short hex) on origin/<default>.
    if _HEX_SHA.fullmatch(raw):
        resolved = repo.run("git", "rev-parse", "--verify", f"{raw}^{{commit}}", cwd=top)
        if resolved.returncode != 0:
            if "ambiguous" in (resolved.stderr or "").casefold():
                raise repo.Refused(
                    f"Commit reference {raw!r} is ambiguous. Pass a longer commit SHA.", retry)
            raise repo.Refused(
                f"Commit {raw!r} was not found in the merged history of {label}.", retry)
        commit = resolved.stdout.strip()
        if not _is_ancestor(top, commit, base):
            raise repo.Refused(
                f"Commit {raw!r} is not in the merged history of {label}.", retry)
        return {"origin": raw.lower(), "kind": resolved_kind, "commit": commit,
                "item": None, "pr": _pr_from_message(top, commit)}

    raise repo.Refused(
        f"Could not find {raw!r} in the merged history of {label}.", retry)


def amend_next(top: Path, item: str, state: dict[str, Any], *, unbuilt: bool) -> list[str]:
    """Return pending owner-wait guidance when an amend leaves an existing wait open."""
    from forge import ask_tool, owner_choices
    from forge.workflows import pr_lookup, refusals

    if (stop := state.get("stop")) and not stop.get("choice"):
        if stop.get("predicted_files"):
            if not state.get("allow_large"):
                return [
                    f'Ask the owner: {stop["question"]} Record the choice with forge fix allow-large "<reason>".',
                    f'Next: cd {repo.quote(str(top))} && forge fix allow-large "<reason>"',
                ]
        elif "question" in stop:
            shown = ask_tool.format_stuck_question(stop["question"], item=item, tool=stop.get("tool") or state.get("tool") or "", can_split=not owner_choices.split_fix(state))
            return [shown, "Next: " + refusals.CLOSE["stuck"][1].format(item=item, choices=owner_choices.review_choices(state, stuck=True))]
        else:
            return ["Next: " + refusals.CLOSE["hotspot"][1].format(item=item, choices=owner_choices.review_choices(state))]
    if question := owner_choices.worker_question(top, item, pr_lookup.branch_pr(top, state)):
        return [ask_tool.format_worker_question(question, target=item), "Next: " + refusals.CLOSE["question"][1].format(item=item)]
    command = "work" if unbuilt else "close"
    return [f"Next: forge {command} {item}"]


def _iso_utc(raw: str | None) -> tuple[datetime | None, str | None]:
    if not raw:
        return None, None
    try:
        dt = datetime.fromisoformat(raw).astimezone(timezone.utc)
    except ValueError:
        return None, raw
    return dt, dt.isoformat()


def _rate(count: int, merged_changes: int) -> float | None:
    return round(count * 1000.0 / merged_changes, 2) if merged_changes > 0 else None


def _batch_subjects(top: Path, shas: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    unique = list(dict.fromkeys(shas))
    for offset in range(0, len(unique), 500):
        chunk = unique[offset:offset + 500]
        done = repo.run("git", "log", "--no-walk", "--format=%H%x00%s", *chunk, cwd=top)
        if done.returncode == 0 and done.stdout:
            for line in done.stdout.splitlines():
                sha, sep, subject = line.partition("\x00")
                if sep and sha:
                    found[sha.lower()] = subject
    return found


def _landed_oid(top: Path, landed: str, history: dict[str, Any] | None) -> str:
    if isinstance(history, dict) and isinstance(tips := history.get("tips"), dict):
        landed_ref = f"refs/{'remotes' if landed.startswith('origin/') else 'heads'}/{landed}"
        if isinstance(oid := tips.get(landed_ref), str) and oid:
            return oid.lower()
    done = repo.run("git", "rev-parse", "-q", "--verify", f"{landed}^{{commit}}", cwd=top)
    return done.stdout.strip().lower() if done.returncode == 0 else ""


def collect(top: Path, history: dict[str, Any] | None = None) -> dict[str, Any]:
    """Collect confirmed escape metrics across the default branch's full first-parent history."""
    landed = (history.get("landed") if isinstance(history, dict) else None) or transport.landed_ref(top)
    landed_oid = _landed_oid(top, landed, history)
    if not landed_oid:
        return {
            "merged_changes": 0,
            "counts": {"reverts": 0, "fix_forwards": 0, "release_failures": 0,
                       "total_confirmed": 0, "unattributed": 0},
            "per_1000": {"reverts": None, "fix_forwards": None,
                         "release_failures": None, "total_confirmed": None},
            "entries": [],
        }

    common = repo._common_path(top)
    with _ESCAPES_CACHE_LOCK:
        cached = _ESCAPES_CACHE.get(common)
        if cached is not None and cached[0] == landed_oid:
            return copy.deepcopy(cached[1])

    fp_done = repo.run("git", "log", "--first-parent", "--format=%H%x00%s", landed_oid, cwd=top)
    first_parents: list[str] = []
    subjects: dict[str, str] = {}
    if fp_done.returncode == 0 and fp_done.stdout:
        for line in fp_done.stdout.splitlines():
            sha, sep, subject = line.partition("\x00")
            if sep and sha:
                key = sha.lower()
                first_parents.append(key)
                subjects[key] = subject
    merged_changes = max(0, len(first_parents) - 1)
    if not first_parents:
        return {
            "merged_changes": 0,
            "counts": {"reverts": 0, "fix_forwards": 0, "release_failures": 0,
                       "total_confirmed": 0, "unattributed": 0},
            "per_1000": {"reverts": None, "fix_forwards": None,
                         "release_failures": None, "total_confirmed": None},
            "entries": [],
        }

    fp_rank = {sha: idx for idx, sha in enumerate(first_parents)}
    verified_cache: dict[str, str | None] = {}

    def verify_ancestor(raw_sha: Any) -> str | None:
        if not isinstance(raw_sha, str):
            return None
        key = raw_sha.strip().lower()
        if not _HEX_SHA.fullmatch(key):
            return None
        if key in fp_rank:
            return key
        if key in verified_cache:
            return verified_cache[key]
        resolved = repo.run("git", "rev-parse", "-q", "--verify", f"{key}^{{commit}}", cwd=top)
        if resolved.returncode != 0:
            verified_cache[key] = None
            return None
        full = resolved.stdout.strip().lower()
        ok = full in fp_rank or _is_ancestor(top, full, landed_oid)
        verified_cache[key] = full if ok else None
        return verified_cache[key]

    # Source 1: all landed .factory/fixes/*.json records across full default-branch history.
    log_done = repo.run(
        "git", "log", "--first-parent", "-m", "--diff-filter=A", "--no-renames",
        "--format=%x00%H %cI%x00", "--name-only", landed_oid, "--", ".factory/fixes",
        cwd=top,
    )
    additions: list[tuple[str, str, str, str]] = []
    seen_additions: set[tuple[str, str]] = set()
    newest_for_rel: dict[str, str] = {}
    if log_done.returncode == 0 and log_done.stdout:
        parts = log_done.stdout.split("\0")[1:]
        for header, paths in zip(parts[::2], parts[1::2]):
            tokens = header.split()
            if len(tokens) < 2:
                continue
            commit, date = tokens[0].lower(), tokens[1]
            for rel in paths.splitlines():
                if (commit, rel) not in seen_additions and (match := _FIX_REL.fullmatch(rel)):
                    seen_additions.add((commit, rel))
                    additions.append((commit, date, rel, match.group(1)))
                    newest_for_rel.setdefault(rel, commit)

    landed_states = history.get("states", {}) if isinstance(history, dict) else {}
    specs = [
        f"{commit}:{rel}" for commit, _, rel, _ in additions
        if not (rel in landed_states and newest_for_rel.get(rel) == commit)
    ]
    blobs = repo.blob_texts(top, specs) if specs else {}

    entries: list[tuple[datetime | None, int, dict[str, Any]]] = []
    attributed_commits: set[str] = set()
    attributed_pairs: set[tuple[str, str]] = set()
    fixes_by_commit: dict[str, list[str]] = {}
    unlinked_fixes: list[tuple[str, dict[str, Any]]] = []
    missing_origin_prs: list[dict[str, Any]] = []

    for commit, date, rel, slug in additions:
        if rel in landed_states and newest_for_rel.get(rel) == commit:
            state = landed_states[rel]
        else:
            raw_blob = blobs.get(f"{commit}:{rel}")
            try:
                state = json.loads(raw_blob) if raw_blob else None
            except ValueError:
                state = None
        if not isinstance(state, dict) or state.get("kind") == "story-done":
            continue
        fixes_by_commit.setdefault(commit, []).append(slug)
        reg = state.get("regression")
        if (isinstance(reg, dict) and reg.get("kind") in KINDS
                and (origin_commit := verify_ancestor(reg.get("commit")))):
            if (commit, origin_commit) not in attributed_pairs:
                dt, at = _iso_utc(date)
                fix_pr = _pr_from_state(state)
                if fix_pr is None and commit in subjects:
                    fix_pr = _pr_from_text(subjects[commit])
                entries.append((dt, -fp_rank.get(commit, len(first_parents)), {
                    "kind": reg["kind"],
                    "origin_commit": origin_commit,
                    "origin_item": reg.get("item") if isinstance(reg.get("item"), str) else None,
                    "origin_pr": reg.get("pr") if type(reg.get("pr")) is int else None,
                    "fix_item": slug,
                    "fix_commit": commit,
                    "fix_pr": fix_pr,
                    "at": at,
                }))
                attributed_commits.add(commit)
                attributed_pairs.add((commit, origin_commit))
        else:
            unlinked_fixes.append((commit, state))

    # Source 2: landed first-parent Git revert commits (subject starts with `Revert "`).
    rev_done = repo.run(
        "git", "log", "--first-parent", "--fixed-strings", '--grep=Revert "',
        "--format=%x1e%H%x00%cI%x00%s%x00%b", landed_oid, cwd=top,
    )
    unverified_reverts: set[str] = set()
    if rev_done.returncode == 0 and rev_done.stdout:
        for chunk in rev_done.stdout.split("\x1e"):
            if not chunk.strip():
                continue
            fields = chunk.split("\x00", 3)
            if len(fields) < 4:
                continue
            commit, date, subject, body = fields[0].lstrip("\n").lower(), fields[1], fields[2], fields[3]
            if not subject.startswith('Revert "'):
                continue
            verified_origins = list(dict.fromkeys(
                origin for raw_sha in _REVERTS_COMMIT.findall(body)
                if (origin := verify_ancestor(raw_sha))
            ))
            if not verified_origins:
                unverified_reverts.add(commit)
                continue
            if commit in attributed_commits:
                continue
            dt, at = _iso_utc(date)
            fix_slugs = fixes_by_commit.get(commit, [])
            fix_item = fix_slugs[0] if len(fix_slugs) == 1 else None
            fix_pr = _pr_from_text(subject)
            for origin_commit in verified_origins:
                if (commit, origin_commit) in attributed_pairs:
                    continue
                origin_slugs = fixes_by_commit.get(origin_commit, [])
                origin_pr = _pr_from_text(subjects[origin_commit]) if origin_commit in subjects else None
                entry = {
                    "kind": "revert",
                    "origin_commit": origin_commit,
                    "origin_item": origin_slugs[0] if len(origin_slugs) == 1 else None,
                    "origin_pr": origin_pr,
                    "fix_item": fix_item,
                    "fix_commit": commit,
                    "fix_pr": fix_pr,
                    "at": at,
                }
                if origin_commit not in subjects:
                    missing_origin_prs.append(entry)
                entries.append((dt, -fp_rank.get(commit, len(first_parents)), entry))
                attributed_commits.add(commit)
                attributed_pairs.add((commit, origin_commit))

    # Batch-resolve subjects for any non-first-parent revert origins in a single Git call.
    if missing_origin_prs:
        extra_subjects = _batch_subjects(top, [e["origin_commit"] for e in missing_origin_prs])
        for entry in missing_origin_prs:
            if (subj := extra_subjects.get(entry["origin_commit"])) is not None:
                entry["origin_pr"] = _pr_from_text(subj)

    # Unattributed failures: strictly separate, verified attribution takes strict precedence,
    # deduplicated by distinct landing commit.
    unattributed_commits = {c for c in unverified_reverts if c not in attributed_commits}
    for commit, state in unlinked_fixes:
        if commit in attributed_commits:
            continue
        why = state.get("why")
        if isinstance(why, str) and _UNATTRIBUTED_SIGNAL.search(why):
            unattributed_commits.add(commit)

    min_dt = datetime.min.replace(tzinfo=timezone.utc)
    entries.sort(key=lambda row: (row[0] or min_dt, row[1]), reverse=True)
    ordered = [entry for _, _, entry in entries]
    reverts = sum(1 for e in ordered if e["kind"] == "revert")
    fix_forwards = sum(1 for e in ordered if e["kind"] == "fix-forward")
    release_failures = sum(1 for e in ordered if e["kind"] == "release-failure")
    total_confirmed = reverts + fix_forwards + release_failures
    result = {
        "merged_changes": merged_changes,
        "counts": {
            "reverts": reverts,
            "fix_forwards": fix_forwards,
            "release_failures": release_failures,
            "total_confirmed": total_confirmed,
            "unattributed": len(unattributed_commits),
        },
        "per_1000": {
            "reverts": _rate(reverts, merged_changes),
            "fix_forwards": _rate(fix_forwards, merged_changes),
            "release_failures": _rate(release_failures, merged_changes),
            "total_confirmed": _rate(total_confirmed, merged_changes),
        },
        "entries": ordered,
    }
    with _ESCAPES_CACHE_LOCK:
        _ESCAPES_CACHE[common] = (landed_oid, result)
    return copy.deepcopy(result)
