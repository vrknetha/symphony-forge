"""Expiring Git-ref claims and guarded branch writes for teammate recovery."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from forge import repo, story, task

CLAIM_PREFIX = "refs/forge-recovery/"
CLAIM_TTL = 300.0
RENEW_INTERVAL = 60.0
ENV = "FORGE_RECOVERY_CLAIM"
_REJECTED = re.compile(r"\[rejected\]|stale info|non-fast-forward|fetch first|atomic push failed", re.I)


class ClaimLost(Exception):
    """Raised when a recovery claim expires, is lost, or its guarded push is rejected."""


@dataclass
class Claim:
    branch: str
    head: str
    token: str
    blob_oid: str
    expires_at: datetime
    lost: bool = False
    aborted: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    @property
    def ref(self) -> str:
        return claim_ref(self.branch)

    def to_json(self) -> str:
        return json.dumps({
            "branch": self.branch,
            "head": self.head,
            "token": self.token,
            "blob_oid": self.blob_oid,
            "expires_at": self.expires_at.isoformat(),
        })

    @classmethod
    def from_json(cls, raw: str) -> Claim | None:
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return None
            expires = _parse_utc(data["expires_at"])
            if not expires or not all(isinstance(data.get(k), str) and data[k]
                                      for k in ("branch", "head", "token", "blob_oid")):
                return None
            return cls(branch=data["branch"], head=data["head"], token=data["token"],
                       blob_oid=data["blob_oid"], expires_at=expires)
        except (ValueError, KeyError, TypeError):
            return None


@dataclass(frozen=True)
class Candidate:
    item: str
    branch: str
    head: str
    pr: dict[str, Any]
    shared: dict[str, Any]


_active: dict[str, Claim] = {}


def claim_ref(branch: str) -> str:
    return f"{CLAIM_PREFIX}{branch}"


def _utc_now() -> datetime:
    if raw := os.environ.get("FORGE_NOW"):
        parsed = _parse_utc(raw)
        if parsed is not None:
            return parsed
    return datetime.now(timezone.utc)


def _parse_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def active_for(branch: str) -> Claim | None:
    return _active.get(branch)


def from_env() -> Claim | None:
    raw = os.environ.get(ENV, "")
    return Claim.from_json(raw) if raw else None


def _remote_head(top: Path, branch: str) -> str:
    listed = repo.run("git", "ls-remote", "--heads", "origin", f"refs/heads/{branch}", cwd=top)
    listed.check_returncode()
    return listed.stdout.split()[0] if listed.stdout.strip() else ""


EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _write_blob(top: Path, head: str, token: str, expires_at: datetime) -> str:
    payload = json.dumps({
        "head": head,
        "token": token,
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
    }, sort_keys=True) + "\n"
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Forge",
        "GIT_AUTHOR_EMAIL": "forge@local",
        "GIT_COMMITTER_NAME": "Forge",
        "GIT_COMMITTER_EMAIL": "forge@local",
    }
    done = repo.run("git", "commit-tree", EMPTY_TREE, "-m", payload, cwd=top, env=env)
    done.check_returncode()
    return done.stdout.strip()


def read_remote(top: Path, branch: str) -> tuple[str, dict[str, Any] | None]:
    """Fetch refs/forge-recovery/<branch> explicitly and read its JSON payload."""
    ref = claim_ref(branch)
    listed = repo.run("git", "ls-remote", "origin", ref, cwd=top)
    listed.check_returncode()
    if not listed.stdout.strip():
        return "", None
    oid = listed.stdout.split()[0]
    fetched = repo.run("git", "fetch", "-q", "origin", ref, cwd=top)
    if fetched.returncode:
        return "", None
    kind = repo.run("git", "cat-file", "-t", oid, cwd=top)
    if kind.returncode:
        return oid, None
    if kind.stdout.strip() == "commit":
        cat = repo.run("git", "show", "-s", "--format=%B", oid, cwd=top)
    else:
        cat = repo.run("git", "cat-file", "-p", oid, cwd=top)
    if cat.returncode:
        return oid, None
    try:
        data = json.loads(cat.stdout)
    except ValueError:
        return oid, None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str)
                                             for k in ("head", "token", "expires_at")):
        return oid, None
    return oid, data


def is_expired(data: dict[str, Any] | None, now: datetime | None = None) -> bool:
    if not data:
        return True
    expires = _parse_utc(data.get("expires_at"))
    return expires is None or expires <= (now or _utc_now())


def active_remote_claim(top: Path, branch: str) -> bool:
    """Whether an unexpired recovery claim currently exists on origin for `branch`."""
    oid, existing = read_remote(top, branch)
    return bool(oid) and not is_expired(existing)


def active_claimed_branches(top: Path) -> set[str]:
    """Branches currently owned by an unexpired claim on origin (one ls-remote scan)."""
    listed = repo.run("git", "ls-remote", "origin", f"{CLAIM_PREFIX}*", cwd=top)
    if listed.returncode != 0 or not listed.stdout.strip():
        return set()
    active: set[str] = set()
    now = _utc_now()
    for line in listed.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[1].startswith(CLAIM_PREFIX):
            continue
        branch = parts[1].removeprefix(CLAIM_PREFIX)
        oid, existing = read_remote(top, branch)
        if oid and not is_expired(existing, now):
            active.add(branch)
    return active


def is_originating_checkout(top: Path, item: str, branch: str, head: str) -> bool:
    """Whether this checkout recorded or published the stop for `(branch, head)`."""
    from forge import stops

    data = stops._read(stops._path(top))
    for table in ("shared_stops", "runner_stops"):
        record = data.get(table, {}).get(item)
        if isinstance(record, dict) and record.get("branch") == branch and record.get("head") == head:
            return True
    return False


def acquire(top: Path, branch: str, expected_head: str, *, ttl: float = CLAIM_TTL) -> Claim | None:
    """Acquire a new claim or replace an expired one against its last observed value.

    Returns None on legitimate contention or a moved branch tip; raises
    CalledProcessError on operational push failures (credentials, permissions, transport).
    """
    now = _utc_now()
    old_oid, existing = read_remote(top, branch)
    if old_oid and not is_expired(existing, now):
        return None
    token = uuid.uuid4().hex
    expires_at = now + timedelta(seconds=ttl)
    new_oid = _write_blob(top, expected_head, token, expires_at)
    ref = claim_ref(branch)
    cmd = ["git", "push", "-q", "--atomic",
           f"--force-with-lease={ref}:{old_oid}",
           "origin", f"{new_oid}:{ref}"]
    pushed = repo.run(*cmd, cwd=top)
    if pushed.returncode:
        if _REJECTED.search(pushed.stderr or ""):
            return None
        raise subprocess.CalledProcessError(pushed.returncode, cmd, pushed.stdout, pushed.stderr)
    claim = Claim(branch=branch, head=expected_head, token=token,
                  blob_oid=new_oid, expires_at=expires_at)
    if _remote_head(top, branch) != expected_head:
        release(top, claim)
        return None
    return claim


def release(top: Path, claim: Claim) -> bool:
    """Release the claim against its own last observed blob OID."""
    with claim.lock:
        if claim.lost:
            return False
        done = repo.run("git", "push", "-q",
                        f"--force-with-lease={claim.ref}:{claim.blob_oid}",
                        "origin", f":{claim.ref}", cwd=top)
        return done.returncode == 0


def renew(top: Path, claim: Claim, *, ttl: float = CLAIM_TTL) -> bool:
    """Renew an active claim against its last observed blob OID."""
    with claim.lock:
        now = _utc_now()
        if claim.lost or claim.aborted or now >= claim.expires_at:
            claim.lost = True
            return False
        new_expires = now + timedelta(seconds=ttl)
        new_oid = _write_blob(top, claim.head, claim.token, new_expires)
        done = repo.run("git", "push", "-q", "--atomic",
                        f"--force-with-lease={claim.ref}:{claim.blob_oid}",
                        "origin", f"{new_oid}:{claim.ref}", cwd=top)
        if done.returncode:
            claim.lost = True
            return False
        claim.blob_oid = new_oid
        claim.expires_at = new_expires
        return True


@contextmanager
def activate(top: Path, claim: Claim) -> Iterator[Claim]:
    """Hold a claim for a recovery command, renewing each minute and releasing on exit."""
    _active[claim.branch] = claim
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(RENEW_INTERVAL):
            if not renew(top, claim):
                break

    thread = threading.Thread(target=heartbeat, name=f"claim-{claim.branch}", daemon=True)
    thread.start()
    try:
        yield claim
    finally:
        stop.set()
        thread.join(timeout=5)
        _active.pop(claim.branch, None)
        release(top, claim)


def require_valid(branch: str, top: Path | None = None) -> None:
    """Abort if an active claim expired, was lost, or no longer owns the remote ref."""
    claim = _active.get(branch)
    if claim is None:
        return
    with claim.lock:
        if claim.lost or claim.aborted or _utc_now() >= claim.expires_at:
            claim.lost = True
            raise ClaimLost(
                "The recovery claim expired or was lost before the update finished. "
                "Local changes were kept in this checkout. Run forge next to check the current state.")
        if top is not None:
            listed = repo.run("git", "ls-remote", "origin", claim.ref, cwd=top)
            listed.check_returncode()
            remote_oid = listed.stdout.split()[0] if listed.stdout.strip() else ""
            if remote_oid != claim.blob_oid or _remote_head(top, branch) != claim.head:
                claim.lost = True
                raise ClaimLost(
                    "The recovery claim was lost or replaced before merge. "
                    "Local changes were kept in this checkout. Check the remote branch and run forge next.")


def verify_checkout(tree: Path, claim: Claim) -> None:
    """Confirm the picked-up checkout matches the claimed commit with no local edits."""
    require_valid(claim.branch)
    if repo.current_branch(tree) != claim.branch:
        claim.aborted = True
        raise ClaimLost(
            "The checkout is not on the claimed branch. "
            "Local changes were kept in this checkout. Run forge next to check the branch.")
    if repo.git("rev-parse", "HEAD", cwd=tree) != claim.head:
        claim.aborted = True
        raise ClaimLost(
            "The branch tip moved before claimed recovery started. "
            "Local changes were kept in this checkout. Check the remote branch and run forge next.")
    if repo.git("status", "--porcelain", cwd=tree):
        claim.aborted = True
        raise ClaimLost(
            "Local uncommitted changes prevent claimed recovery. "
            "Local changes were kept in this checkout. Commit or set them aside, then run forge next.")


def verify_remote_head(top: Path, claim: Claim) -> None:
    """Abort if the remote branch moved away from the claimed tip."""
    with claim.lock:
        if claim.lost or claim.aborted or _utc_now() >= claim.expires_at:
            claim.lost = True
            raise ClaimLost(
                "The recovery claim expired or was lost before the update finished. "
                "Local changes were kept in this checkout. Run forge next to check the current state.")
        if _remote_head(top, claim.branch) != claim.head:
            claim.aborted = True
            raise ClaimLost(
                "The remote branch moved during claimed recovery. "
                "Local changes were kept in this checkout. Check the remote branch and run forge next.")


def push_branch(top: Path, claim: Claim, tags: list[str], *,
                replay_kept: str = "", replay_lease: str = "") -> bool:
    """Atomically update both the branch and its claim ref, each guarded by its exact last value."""
    for delay in (1, 2, 4, None):
        with claim.lock:
            now = _utc_now()
            if claim.lost or claim.aborted or now >= claim.expires_at:
                claim.lost = True
                raise ClaimLost(
                    "The recovery claim expired or was lost before the update finished. "
                    "Local changes were kept in this checkout. Run forge next to check the current state.")
            if replay_lease and replay_lease != claim.head:
                claim.aborted = True
                raise ClaimLost(
                    "The remote branch moved before replay could be published. "
                    "Local changes were kept in this checkout. Check the remote branch and run forge next.")
            new_head = repo.git("rev-parse", claim.branch, cwd=top)
            new_expires = now + timedelta(seconds=CLAIM_TTL)
            new_oid = _write_blob(top, new_head, claim.token, new_expires)
            refspecs = [claim.branch, *tags, *([replay_kept] if replay_kept else []),
                        f"{new_oid}:{claim.ref}"]
            cmd = ["git", "push", "-q", "--atomic", "-u",
                   f"--force-with-lease=refs/heads/{claim.branch}:{claim.head}",
                   f"--force-with-lease={claim.ref}:{claim.blob_oid}",
                   "origin", *refspecs]
            done = repo.run(*cmd, cwd=top)
            if done.returncode == 0:
                claim.head = new_head
                claim.blob_oid = new_oid
                claim.expires_at = new_expires
                return True
            if _REJECTED.search(done.stderr or ""):
                claim.aborted = True
                raise ClaimLost(
                    "The guarded recovery push was rejected because the branch or claim changed. "
                    "Local changes were kept in this checkout. Check the remote branch and run forge next.")
            if delay is None:
                raise subprocess.CalledProcessError(done.returncode, cmd, done.stdout, done.stderr)
        time.sleep(delay)
    raise AssertionError("unreachable claimed push retry")


def routine_candidates(top: Path, eligible_by_branch: dict[str, str],
                       shared_stops: dict[str, Any] | None = None) -> dict[str, str]:
    """Select items with a published routine stop from one open-PR inventory read.

    Returns {item: branch} for actual routine recovery candidates only, covering both
    local and remote-only branches without per-branch pull request lookups.
    """
    from forge import board_facts, work_queue

    if not eligible_by_branch:
        return {}
    opened = board_facts._listing(top, "open", fields=board_facts.QUEUE_OPEN)
    if opened is not None:
        board_facts.save_open_snapshot(top, opened)
    else:
        opened = board_facts.cached_open_prs(top)
    found: dict[str, str] = {}
    for pr in opened:
        branch = pr.get("headRefName")
        if branch not in eligible_by_branch:
            continue
        shared = work_queue.published_stop(pr)
        if shared and shared.get("kind") == "routine" and not shared.get("question"):
            found[eligible_by_branch[branch]] = branch
    for item, record in (shared_stops or {}).items():
        branch = record.get("branch") if isinstance(record, dict) else ""
        if branch in eligible_by_branch and record.get("kind") == "routine" and not record.get("question"):
            found.setdefault(eligible_by_branch[branch], branch)
    return found


def inspect_candidate(top: Path, item: str, branch: str) -> Candidate | None:
    """Refresh one candidate pull request and verify its routine recovery condition from Git."""
    from forge import close, nextstep, time_records, work_queue

    pr = close._pull_request(top, branch)
    if not pr or pr.get("state") != "OPEN" or pr.get("isCrossRepository") is True:
        return None
    shared = work_queue.published_stop(pr)
    if not shared or shared.get("kind") != "routine" or shared.get("question"):
        return None
    remote_head = _remote_head(top, branch)
    if not remote_head or remote_head != shared["head"] or remote_head != pr.get("headRefOid"):
        return None
    default = repo.default_branch(top)
    fetched = repo.run("git", "fetch", "-q", "origin", default,
                       f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=top)
    if fetched.returncode:
        return None
    if repo.run("git", "rev-parse", f"origin/{branch}", cwd=top).stdout.strip() != remote_head:
        return None
    if task._merged(f"origin/{default}", item, top):
        return None
    if "/" in item and (task._dropped(item.split("/", 1)[0], top, None) or task.part_removed(top, item)):
        return None
    state = story.json_of(story.show(top, remote_head, repo.state_path(item)))
    if state.get("branch") != branch or state.get("status") == "dropped":
        return None
    stop = state.get("stop")
    if isinstance(stop, dict) and stop and not stop.get("choice"):
        return None
    if nextstep.person_waits(top, item, state, "started", pr):
        return None
    stacked_on = state.get("stacked_on")
    if stacked_on and not task._merged(f"origin/{default}", stacked_on, top):
        return None
    trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages",
                     remote_head, f"origin/{default}", cwd=top)
    if trial.returncode != 0:
        return None
    up_to_date = repo.run("git", "merge-base", "--is-ancestor",
                          f"origin/{default}", remote_head, cwd=top).returncode == 0
    if up_to_date:
        ready = (time_records.from_body(pr.get("body") or {}).get("ready") or {})
        if ready.get("commit") == remote_head and close.merger(top, state) != "agent":
            return None
    return Candidate(item=item, branch=branch, head=remote_head, pr=pr, shared=shared)


def is_recipient(top: Path, recipient_login: str | None, *, originating: bool) -> bool:
    """Case-insensitive recipient match; unknown recipients stay on the originating checkout."""
    if recipient_login:
        return (task.github_login(top, warn=False) or "").casefold() == recipient_login.lstrip("@").casefold()
    return originating


def publish_owner_stop(top: Path, item: str, branch: str, message: str,
                       recipient_login: str | None, *, originating: bool,
                       remove_worktree: bool = True) -> bool:
    """Publish a newly raised owner decision to the pull request for its recorded owner."""
    from forge import close, codex, runner_questions, runner_recovery, stops

    pr = close._pull_request(top, branch)
    if not pr or pr.get("state") != "OPEN":
        return False
    tree = stops._worktree(top, item)
    head = pr.get("headRefOid") or (repo.git("rev-parse", "HEAD", cwd=tree) if tree != top else "")
    if not head:
        return False
    body, _, step = message.partition("\nNext: ")
    record: dict[str, Any] = {
        "branch": branch,
        "head": head,
        "kind": "owner",
        "reason": body.strip() or f"{item} needs the owner.",
        "next_step": step.strip() or "forge next",
        "recipient_login": recipient_login,
        "retry_at": None,
    }
    if tree != top:
        sig = stops._sig(top, item, tree)
        if source := runner_questions.source(top, item, tree, message, sig):
            record["question"] = {
                "id": source[0],
                "text": source[1],
                "first_accepted_at": None,
            }
    shared = runner_recovery.share(top, item, record)
    if (remove_worktree and not originating and tree != top and tree.is_dir()
            and not codex.record(top, item).get("question")
            and repo.run("git", "rev-parse", "HEAD", cwd=tree).stdout.strip() == head
            and not repo.git("status", "--porcelain", cwd=tree)):
        if repo.run("git", "worktree", "remove", str(tree), cwd=top).returncode == 0:
            repo.run("git", "branch", "-D", branch, cwd=top)
    return shared
