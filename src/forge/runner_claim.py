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


def _write_blob(top: Path, head: str, token: str, expires_at: datetime) -> str:
    payload = json.dumps({
        "head": head,
        "token": token,
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
    }, sort_keys=True) + "\n"
    done = repo.run("git", "hash-object", "-w", "--stdin", input=payload, cwd=top)
    done.check_returncode()
    return done.stdout.strip()


def read_remote(top: Path, branch: str) -> tuple[str, dict[str, Any] | None]:
    """Fetch refs/forge-recovery/<branch> explicitly and read its blob payload."""
    ref = claim_ref(branch)
    listed = repo.run("git", "ls-remote", "origin", ref, cwd=top)
    listed.check_returncode()
    if not listed.stdout.strip():
        return "", None
    oid = listed.stdout.split()[0]
    fetched = repo.run("git", "fetch", "-q", "origin", ref, cwd=top)
    if fetched.returncode:
        return "", None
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


def acquire(top: Path, branch: str, expected_head: str, *, ttl: float = CLAIM_TTL) -> Claim | None:
    """Acquire a new claim or replace an expired one against its last observed value."""
    now = _utc_now()
    old_oid, existing = read_remote(top, branch)
    if old_oid and not is_expired(existing, now):
        return None
    token = uuid.uuid4().hex
    expires_at = now + timedelta(seconds=ttl)
    new_oid = _write_blob(top, expected_head, token, expires_at)
    ref = claim_ref(branch)
    pushed = repo.run("git", "push", "-q", "--atomic",
                      f"--force-with-lease={ref}:{old_oid}",
                      "origin", f"{new_oid}:{ref}", cwd=top)
    if pushed.returncode:
        return None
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


def require_valid(branch: str) -> None:
    """Abort if an active claim for `branch` has expired or been lost."""
    claim = _active.get(branch)
    if claim is None:
        return
    with claim.lock:
        if claim.lost or claim.aborted or _utc_now() >= claim.expires_at:
            claim.lost = True
            raise ClaimLost("The recovery claim expired or was lost.")


def verify_checkout(tree: Path, claim: Claim) -> None:
    """Confirm the picked-up checkout matches the claimed commit with no local edits."""
    require_valid(claim.branch)
    if repo.current_branch(tree) != claim.branch:
        claim.aborted = True
        raise ClaimLost("The checkout is not on the claimed branch.")
    if repo.git("rev-parse", "HEAD", cwd=tree) != claim.head:
        claim.aborted = True
        raise ClaimLost("The branch tip moved before claimed recovery started.")
    if repo.git("status", "--porcelain", cwd=tree):
        claim.aborted = True
        raise ClaimLost("Local uncommitted changes prevent claimed recovery.")


def verify_remote_head(top: Path, claim: Claim) -> None:
    """Abort if the remote branch moved away from the claimed tip."""
    with claim.lock:
        if claim.lost or claim.aborted or _utc_now() >= claim.expires_at:
            claim.lost = True
            raise ClaimLost("The recovery claim expired or was lost.")
        if _remote_head(top, claim.branch) != claim.head:
            claim.aborted = True
            raise ClaimLost("The remote branch moved during claimed recovery.")


def push_branch(top: Path, claim: Claim, tags: list[str], *,
                replay_kept: str = "", replay_lease: str = "") -> bool:
    """Atomically update both the branch and its claim ref, each guarded by its exact last value."""
    for delay in (1, 2, 4, None):
        with claim.lock:
            now = _utc_now()
            if claim.lost or claim.aborted or now >= claim.expires_at:
                claim.lost = True
                raise ClaimLost("The recovery claim expired or was lost.")
            if replay_lease and replay_lease != claim.head:
                claim.aborted = True
                raise ClaimLost("The remote branch moved before replay could be published.")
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
                raise ClaimLost("The guarded recovery push was rejected because the branch or claim changed.")
            if delay is None:
                raise subprocess.CalledProcessError(done.returncode, cmd, done.stdout, done.stderr)
        time.sleep(delay)
    raise AssertionError("unreachable claimed push retry")


def remote_candidates(top: Path, local_names: set[str]) -> list[tuple[str, str]]:
    """Remote-only started tasks and fixes that may carry a published routine stop."""
    from forge import work_queue

    items, _ = work_queue.unfinished(top)
    return [
        (entry.item, entry.branch)
        for entry in items.values()
        if entry.kind in ("task", "fix")
        and entry.unstarted_row is None
        and entry.tree is None
        and not entry.local_ref
        and (entry.remote_ref or entry.pr is not None)
        and entry.item not in local_names
    ]


def inspect_candidate(top: Path, item: str, branch: str) -> Candidate | None:
    """Verify a shared routine stop on an open Forge pull request against current Git state."""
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
