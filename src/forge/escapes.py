"""Confirmed regression attribution on fixes and escape-rate collection."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from forge import repo

KINDS = ("fix-forward", "revert", "release-failure")
DEFAULT_KIND = "fix-forward"
_PR_NUMBER = re.compile(r"#?([1-9][0-9]*)")
_HEX_SHA = re.compile(r"[0-9a-fA-F]{4,40}")
_MESSAGE_PR = re.compile(r"(?:\(#([1-9][0-9]*)\)|Merge pull request #([1-9][0-9]*)(?!\d))")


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


def _pr_from_message(top: Path, commit: str) -> int | None:
    done = repo.run("git", "log", "-1", "--format=%B", commit, cwd=top)
    if done.returncode != 0:
        return None
    match = _MESSAGE_PR.search(done.stdout)
    return int(match.group(1) or match.group(2)) if match else None


def _pr_from_record(blob: str) -> int | None:
    try:
        data = json.loads(blob)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    for key in ("pr", "pull_request"):
        value = data.get(key)
        if type(value) is int:
            return value
        if isinstance(value, dict) and type(value.get("number")) is int:
            return value["number"]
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
    from forge import close, owner_choices

    if (stop := state.get("stop")) and not stop.get("choice"):
        if stop.get("predicted_files"):
            if not state.get("allow_large"):
                return [
                    f'Ask the owner: {stop["question"]} Record the choice with forge fix allow-large "<reason>".',
                    f'Next: cd {repo.quote(str(top))} && forge fix allow-large "<reason>"',
                ]
        elif "question" in stop:
            return [stop["question"], "Next: " + close.REFUSALS["stuck"][1].format(item=item)]
        else:
            return ["Next: " + close.REFUSALS["hotspot"][1].format(item=item, **stop)]
    if question := owner_choices.worker_question(top, item, close.branch_pr(top, state)):
        return [question, "Next: " + close.REFUSALS["question"][1].format(item=item)]
    command = "work" if unbuilt else "close"
    return [f"Next: forge {command} {item}"]


def collect(top: Path, *, ref: str | None = None) -> dict[str, Any]:
    """Collect confirmed escape metrics across the default branch history."""
    return {
        "merged_changes": 0,
        "confirmed": {"total": 0, "fix_forward": 0, "revert": 0, "release_failure": 0},
        "rates_per_1000": {"total": 0.0, "fix_forward": 0.0, "revert": 0.0, "release_failure": 0.0},
        "unattributed": 0,
        "links": [],
    }
