"""Reserve ready changes while the runner waits for their shared check."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from forge import repo, workqueue
from forge.workflows import close, land, merge, merge_batch, prcheck, stops, task

PIN = "_FORGE_BATCH_PIN"


class Changed(Exception):
    """The runner must check a different combination before continuing."""


@dataclass
class Batch:
    target: str
    members: dict[str, str]
    checking: bool = True
    landing: str = ""
    submitted: list[str] = field(default_factory=list)

    def finish(self, top: Path, passed: bool) -> str:
        self.checking = False
        if passed:
            return ""
        stops.save_batch(top, self.members, self.target)
        message = (f"The combined check did not pass for {', '.join(self.members)}. "
                   f"Check GitHub, then retry with forge land {next(iter(self.members))}.")
        stops.failure(top, message)
        return message

    def advance(self, top: Path, submitted: bool) -> None:
        item = self.landing
        self.landing = ""
        if not submitted:
            return
        self.submitted.append(item)
        head = self.members.pop(item)
        if self.members:
            stops.save_batch(top, self.members, "")
        else:
            stops.save_batch(top, {item: head}, None)

    def covers(self, top: Path, target: str) -> bool:
        # A queue admission may land between later admissions. Accept only our
        # own ordered squashes, with no outside commit in between.
        while self.target != target and self.submitted:
            commit = task.forge_merged(target, self.submitted[0], top)
            if not commit or repo.git("rev-parse", f"{commit}^", cwd=top) != self.target:
                return False
            self.target = commit
            self.submitted.pop(0)
        return self.target == target


def main() -> int:
    target, heads = json.loads(sys.argv[1])
    return 0 if merge_batch.check(Path.cwd(), target, heads) else 1


def enabled(top: Path, target: str) -> bool:
    from yaml import BaseLoader, YAMLError, load

    config = repo.default_config(top, target)
    if repo.test_place(config) != "ci" or "tests" not in config["checks"]:
        return False
    workflow = repo.read_blob(top, f"{target}:{prcheck.WORKFLOW_PATH}")
    try:
        branches = load(workflow or "", Loader=BaseLoader)["on"]["push"]["branches"]
        return isinstance(branches, list) and "forge-batch/**" in branches
    except (KeyError, TypeError, YAMLError):
        return False


def _head(top: Path, default: str, item: str, branch: str) -> str | None:
    """None leaves the set. An unpublished edit still needs close before we can check it."""
    pr = close._pull_request(top, branch)
    if not pr or pr["state"] != "OPEN" or pr.get("isDraft") or pr.get("baseRefName") != default:
        return None
    if pr["headRefOid"] != repo.git("rev-parse", branch, cwd=top):
        return ""
    try:
        queued = merge._queue_pr(top, item, pr)
    except repo.Refused as exc:
        if exc.entry in (merge.REFUSALS["queue_removed"], merge.REFUSALS["pr"]):
            return None  # Ordinary land reports the removal.
        raise
    return None if pr["state"] != "OPEN" or queued and queued.get("mergeQueueEntry") else pr["headRefOid"]


def _compatible(top: Path, target: str, heads: dict[str, str]) -> dict[str, str]:
    # A conflicting first item can hide a compatible pair later in land order.
    remaining = heads.copy()
    while len(remaining) > 1:
        combined = target
        group = {}
        for item, head in remaining.items():
            if commit := merge_batch.combine(top, combined, [head]):
                group[item] = head
                combined = commit
        if len(group) > 1:
            return group
        remaining.pop(next(iter(remaining)))
    return {}


def order_ready(top: Path, items: Iterable[str], local: dict | None = None,
                eligibility: workqueue.EligibilityPlan | None = None) -> list[str]:
    """Order items by explicit owner order, then directly unblocked waiting children, then age."""
    visible = list(dict.fromkeys(items))
    saved = workqueue._saved(top)
    if len(visible) <= 1:
        return visible
    has_move = any(saved.values())
    pinned = [key for key in saved if key in set(visible)] if has_move else []
    rest = [key for key in visible if key not in set(pinned)]
    if len(rest) <= 1:
        return pinned + rest
    if eligibility is None:
        eligibility = workqueue.start_eligibility(top)
    unblocks: dict[str, set[str]] = {}
    for entry in eligibility.parts:
        if entry.hold is None and entry.plan_wait is None:
            blockers = set(entry.blockers)
            if len(blockers) == 1:
                unblocks.setdefault(next(iter(blockers)), set()).add(entry.item)

    def sort_key(item: str) -> tuple[int, int, tuple[int, str]]:
        tree = local[item][1] if local and item in local else None
        age = (0, item)
        if tree is not None:
            try:
                age = land.land_order(tree, item)
            except (FileNotFoundError, NotADirectoryError):
                tree = None
            except subprocess.CalledProcessError:
                if (tree / ".git").exists():
                    raise
                tree = None
        return (0 if tree is not None else 1, -len(unblocks.get(item, ())), age)

    return pinned + sorted(rest, key=sort_key)


def select(top: Path, default: str, local: dict, candidates: list[str],
           active: Batch | None, held: list[dict],
           *, eligibility: workqueue.EligibilityPlan | None = None,
           merge_ready: set[str] | None = None,
           running_ready: set[str] | None = None) -> tuple[Batch | None, set[str]]:
    """Return the next shared check or approved land, and ready names that must wait."""
    def _limit_ready(waiting: set[str]) -> set[str]:
        if not merge_ready:
            return waiting
        if active_ready := (running_ready or set()) & merge_ready:
            return waiting | (merge_ready - active_ready)
        eligible = order_ready(
            top, [item for item in candidates if item in merge_ready and item not in waiting],
            local, eligibility,
        )
        return waiting | (merge_ready - {eligible[0]}) if eligible else waiting

    reserved = {item for row in held for item in row["members"]}
    if active and (active.checking or active.landing):
        return active, reserved | set(active.members)
    if not held and not active and len(candidates) < 2:
        return None, _limit_ready(set())
    target = repo.git("rev-parse", f"origin/{default}", cwd=top)
    if not enabled(top, target) or held and repo.merge_setting(top) != "agent":
        for row in held:
            stops.save_batch(top, row["members"], None)
        return None, _limit_ready(set())
    heads = {}
    departed = set()
    for item in order_ready(top, candidates, local, eligibility):
        head = _head(top, default, item, local[item][0])
        if head is None:
            departed.add(item)
        elif head:
            heads[item] = head

    # Keep the durable hold through edits and locks, but let land close unready work.
    reserved.intersection_update(heads)
    for row in held:
        saved = row["members"]
        remaining = {item: head for item, head in saved.items()
                     if item in local and item not in departed and not stops.stopped(top, item)
                     and not task._merged(target, item, top)}
        if remaining != saved:
            if len(remaining) < 2:
                stops.save_batch(top, saved, None)
                reserved.difference_update(saved)
                continue
            stops.save_batch(top, remaining, "")
            reserved.difference_update(saved.keys() - remaining.keys())
        if not all(item in heads for item in remaining):
            continue
        members = {item: heads[item] for item in remaining}
        if active and members == active.members and active.covers(top, target):
            return active, reserved
        if target == row["target"] and members == saved:
            continue
        if merge_batch.combine(top, target, list(members.values())):
            return Batch(target, members), reserved
        # The new combination conflicts. Select a compatible subset below and
        # let ordinary land handle conflict repair for the rest.
        stops.save_batch(top, saved, None)
        reserved.difference_update(saved)

    group = _compatible(top, target, {k: v for k, v in heads.items() if k not in reserved})
    if group:
        return Batch(target, group), reserved | set(group)
    return None, _limit_ready(reserved)


def require_current(top: Path, item: str, head: str, default: str) -> None:
    """Check the target and all pending heads again after individual check waits."""
    if not (pin := os.environ.get(PIN)):
        return
    target, members = json.loads(pin)
    if any(stops.stopped(top, name) for name in members):
        raise Changed
    branch, original = members[item]
    expected = {f"refs/heads/{name}": sha for name, sha in members.values()}
    expected[f"refs/heads/{default}"] = target
    expected[f"refs/heads/{branch}"] = head
    refs = repo.git("ls-remote", "--refs", "origin", *expected, cwd=top)
    if {ref: sha for sha, ref in (line.split() for line in refs.splitlines())} != expected:
        raise Changed
    if head == original:
        return
    # An individual catch-up can update its review record, but cannot add code.
    combined = merge_batch.combine(top, target, [original])
    if not combined or repo.run("git", "diff", "--quiet", combined, head, "--", ".",
                               f":(exclude){repo.state_path(item)}", cwd=top).returncode:
        raise Changed
