"""Read recoverable work without making or moving a checkout."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge import board_facts, repo, stops, story, task

OID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
START = "refs/tags/forge-start/"
PAUSED = "You paused this work."


@dataclass
class Entry:
    item: str
    branch: str
    head: str
    state: dict[str, Any]
    plan: str = ""
    path: Path | None = None
    action: str = "pickup"
    reason: str = ""
    pr: dict[str, Any] | None = None

    @property
    def waiting_plan(self) -> bool:
        return (self.branch.startswith("story/") and not self.path
                and not (self.state.get("approval") or self.state.get("status") == "approved"))


def _items(branch: str) -> list[str]:
    kind, _, name = branch.partition("/")
    if kind == "task":
        names = [f"{name[:i]}/{name[i + 1:]}" for i, char in enumerate(name) if char == "-"]
        return [item for item in names if (match := repo.ITEM.fullmatch(item)) and match["task"]]
    match = repo.ITEM.fullmatch(name)
    if match and (kind == "story" and match["key"] and not match["task"]
                  or kind in ("fix", "forge") and match["fix"]):
        return [name]
    return []


def pending_path(top: Path, item: str) -> Path:
    repo.state_path(item)  # The same validated identity is used in Git and on disk.
    return repo.forge_dir(top) / "recovery" / item / "pending.json"


def _pending_records(top: Path) -> tuple[dict[str, dict[str, Any]], set[str]]:
    return repo.command_fact("pending recovery", top, lambda: _read_pending(top))


def _read_pending(top: Path) -> tuple[dict[str, dict[str, Any]], set[str]]:
    forge_dir = repo.forge_dir(top)
    root = forge_dir.resolve() / "recovery"
    git_dir = forge_dir.parent.resolve()
    protected = {git_dir.parent.resolve(), top.resolve()}
    records, paths, invalid = {}, {}, set()
    for path in [*root.glob("*/pending.json"), *root.glob("*/*/pending.json")]:
        item = path.parent.relative_to(root).as_posix()
        if not repo.ITEM.fullmatch(item):
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            branch, head = row["branch"], row["head"]
            original, moved = Path(row["original_path"]), Path(row["moved_path"])
            original_folder, moved_folder = original.resolve(), moved.resolve()
            resolved = {original_folder, moved_folder}
            copy = Path(row["saved_copy"]) if row["saved_copy"] is not None else None
            if (row["item"] != item or item not in _items(branch) or not OID.fullmatch(head)
                    or not original.is_absolute() or not moved.is_absolute()
                    or ".." in (*original.parts, *moved.parts)
                    or path.resolve() != path or root.resolve() != root
                    or resolved & protected or original_folder.is_relative_to(git_dir)
                    or moved_folder.is_relative_to(git_dir) and not moved_folder.is_relative_to(path.parent)
                    or moved_folder in (path.parent, path)
                    or copy is not None and (not copy.parts or copy.anchor or ".." in copy.parts
                                             or not (path.parent / copy).resolve().is_relative_to(path.parent))):
                raise ValueError("invalid cleanup record")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            invalid.add(item)
        else:
            records[item] = row
            paths[item] = resolved
    counts = Counter(path for pair in paths.values() for path in pair)
    branches = Counter(row["branch"] for row in records.values())
    for item, row in records.items():
        if branches[row["branch"]] > 1 or any(counts[path] > 1 for path in paths[item]):
            invalid.add(item)
    return {item: row for item, row in records.items() if item not in invalid}, invalid


def pending_cleanups(top: Path) -> dict[str, dict[str, Any]]:
    """Read valid cleanup records, including folders Git no longer lists."""
    return _pending_records(top)[0]


def cleanup_record_items(top: Path) -> set[str]:
    """Keep even unreadable records out of the old worktree removal path."""
    valid, invalid = _pending_records(top)
    return valid.keys() | invalid


def queue_rows(rows: list[dict[str, Any]], entries: dict[str, Entry]) -> list[dict[str, Any]]:
    plans = {item for item, entry in entries.items() if entry.branch.startswith("story/")
             and (entry.waiting_plan or entry.action == "wait")}
    queue = {row["key"]: row for row in rows if row["key"] in entries
             or row["key"].partition("/")[0] not in plans}
    for item, entry in entries.items():
        if entry.branch.startswith("story/") and item not in plans and entry.action != "cleanup":
            continue  # Approved work is listed by part. Local plans have their own approval steps.
        if item in queue and (entry.action == "local" or
                              entry.action == "pickup" and queue[item]["action"] != "Start building." or
                              entry.action == "wait" and queue[item]["state"] == "Held" or
                              entry.action == "cleanup" and not entry.reason and queue[item]["state"] == "Merged"):
            continue
        title = queue.get(item, {}).get("title") or entry.state.get("title") or entry.state.get("why") or item
        kind = "Fix" if repo.ITEM.fullmatch(item)["fix"] else "Story part" if "/" in item else "Story"
        state, action = {"local": ("In progress", "Continue the work in its checkout."),
                         "wait": ("Waiting", entry.reason),
                         "pickup": ("Waiting", entry.reason or "Continue from a checkout of this work."),
                         "cleanup": ("Merged", "Finish cleaning up the checkout.")}[entry.action]
        queue[item] = dict(key=item, title=" ".join(title.split()), kind=kind, state=state, action=action, group=None)
    return [{**row, "place": place} for place, row in enumerate(queue.values(), 1)]


def lines(top: Path, entry: Entry, prs: dict[str, Any], refusals: dict[Path, str]) -> list[str]:
    from forge.nextstep import _item

    label = entry.state.get("title") if entry.branch.startswith("story/") else None
    label = label or (f"The fix {entry.item}" if repo.ITEM.fullmatch(entry.item)["fix"] else entry.item)
    if entry.action == "wait":
        return [f"{label} must wait. {entry.reason}"]
    if entry.action == "cleanup" and entry.reason:
        return [f"{label} is merged. {entry.reason}"]
    if entry.action == "pickup" and (entry.branch.startswith("story/") or entry.reason):
        return [f"{label} waits for a checkout. {entry.reason}".rstrip()]
    state = {**entry.state, "status": "merged"} if entry.action == "cleanup" else entry.state
    return _item(entry.item, label, state, top, entry.path, prs, refusals, resolved=True)


def _published(top: Path) -> dict[str, str]:
    patterns = ["refs/heads/" + kind + "/*" for kind in ("story", "task", "fix", "forge")]
    result = repo.run("git", "ls-remote", "--refs", "origin", *patterns, START + "*", cwd=top, timeout=10)
    if result.returncode:
        return {}
    return {ref: head for line in result.stdout.splitlines()
            if len(pair := line.split()) == 2 for head, ref in [pair]
            if OID.fullmatch(head)}


def _ancestor(top: Path, older: str, newer: str) -> bool:
    return older == newer or not repo.run("git", "merge-base", "--is-ancestor", older, newer, cwd=top).returncode


def _fetch_missing(top: Path, heads: set[str]) -> None:
    """Read all unseen starts and pull request heads in one trip to origin."""
    if not heads:
        return
    checked = repo.run("git", "cat-file", "--batch-check", input="\n".join(heads) + "\n", cwd=top)
    missing = [line.split()[0] for line in checked.stdout.splitlines() if line.endswith(" missing")]
    if missing:
        repo.run("git", "fetch", "-q", "--no-tags", "--stdin", "origin",
                 input="\n".join(missing) + "\n", cwd=top, timeout=10)


def inventory(top: Path, opened: list[dict[str, Any]], merged: set[str],
              *, history: dict[str, Any] | None = None, remote: bool = True,
              checked_worktrees: bool = False) -> dict[str, Entry]:
    """Resolve candidates by item. A start tag is evidence only when every live source is absent."""
    from forge.nextstep import _commit, branch_tips

    trees = story.worktrees(top)
    tips: dict[str, set[str]] = defaultdict(set)
    refs = branch_tips(top)
    for ref, head in refs.items():
        for prefix in ("refs/heads/", "refs/remotes/origin/"):
            if ref.startswith(prefix):
                tips[ref.removeprefix(prefix)].add(head)
    prs = {pr["headRefName"]: pr for pr in opened
           if isinstance(pr.get("headRefName"), str) and pr.get("isCrossRepository") is not True}
    tags = {}
    for ref, head in (_published(top) if remote else {}).items():
        if ref.startswith(START):
            tags[ref.removeprefix(START)] = head
        elif ref.startswith("refs/heads/"):
            tips[ref.removeprefix("refs/heads/")].add(head)
    landed = story.landed_ref(top)
    promoted = {state["from_fix"] for _, state, _ in (history or {}).get("copies", []) if state.get("from_fix")}
    roadmap = {row["key"]: row.get("status") for row in repo.roadmap(top)}
    pending, invalid = _pending_records(top)
    # Start tags are permanent. Discard known history before fetching any objects.
    landed_fixes = (history or {}).get("landed_fixes", set())
    past = set(landed_fixes)
    if history is not None:
        past.update(history.get("merges", {}), history.get("dates", {}), history["states"], history["expired"])
    elif tags:
        past.update(board_facts.merge_dates(top, landed)[1])
    excluded = pending.keys() | invalid | promoted
    starts = set()
    for branch in tags.keys() - tips.keys() - trees.keys() - prs.keys() - merged:
        if any(item in excluded or roadmap.get(item.partition("/")[0]) == "dropped"
               or repo.state_path(item) in past for item in _items(branch)):
            continue
        starts.add(branch)
        tips[branch].add(tags[branch])
    branches = {}
    for branch in sorted(tips.keys() | trees.keys() | prs.keys()):
        items = [item for item in _items(branch) if item not in excluded
                 and (branch in trees or branch in prs or repo.state_path(item) not in landed_fixes)]
        if items:
            branches[branch] = items
    for branch in branches:
        head = prs.get(branch, {}).get("headRefOid")
        if isinstance(head, str) and OID.fullmatch(head):
            tips[branch].add(head)
    _fetch_missing(top, {head for branch in branches for head in tips[branch]} - set(refs.values()))
    check_history = set()
    candidates: dict[str, list[Entry]] = defaultdict(list)
    for branch, items in branches.items():
        path, pr = trees.get(branch), prs.get(branch)
        heads = tips[branch]
        pr_head = (pr or {}).get("headRefOid")
        # A checked-out branch supplies its own commit even if the listing omitted the head.
        missing_head = bool(not path and pr and (not isinstance(pr_head, str) or not OID.fullmatch(pr_head)))
        newest = [head for head in sorted(heads) if all(_ancestor(top, other, head) for other in heads)]
        specs = [f"{head}:{repo.state_path(item)}" for head in sorted(heads) for item in items]
        blobs = repo.blob_texts(top, specs)
        for item in items:
            rel = repo.state_path(item)
            conflict = len(newest) != 1 or missing_head
            if history is not None and rel in history["expired"] and not path:
                continue
            local = None
            unreadable = False
            if path:
                try:
                    local = repo.read_state(item, path)
                except (repo.Refused, OSError):
                    unreadable = True
            selected = newest[0] if newest else next(iter(sorted(heads)), "")
            state = story.json_of(blobs.get(f"{selected}:{rel}"))
            if path and selected == _commit(top, f"refs/heads/{branch}") and local is not None:
                state = local
            matched = state and (state.get("branch") == branch or
                                 branch.startswith(("story/", "forge/")) and not state.get("branch"))
            if not matched:
                # A conflicting or unreadable newer tip cannot erase known work or revive a tag.
                observed = [(head, story.json_of(blobs.get(f"{head}:{rel}"))) for head in sorted(heads)]
                selected, state = next(((head, row) for head, row in observed if row.get("branch") == branch),
                                       (selected, {}))
                if not state:
                    continue
                conflict = True
            if not isinstance(state.get("status"), str) or state["status"] == "dropped":
                continue
            is_story = branch.startswith("story/")
            plan = ""
            if is_story:
                doc = f"plans/{item}.md"
                plan = story.show(top, selected, doc) or ""
                if path and selected == _commit(top, f"refs/heads/{branch}"):
                    try:
                        plan = (path / doc).read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        continue
                if not plan:
                    continue
            landed_state = ((history["stories"].get(item) if is_story else history["states"].get(rel))
                            if history is not None else
                            story.json_of(story.show(top, landed, rel)))
            # The primary checkout can start a branch on top of an earlier landed fix.
            landed_copy = (rel in landed_fixes or bool(landed_state)) and not is_story
            if (landed_copy and path and branch.startswith(("fix/", "forge/"))
                    and path.resolve() == repo._common_path(top).parent):
                landed_copy = False
            # The open listing can lag a merge. Only override it for a tip already on main.
            finished = (branch in merged and (not pr or _ancestor(top, selected, landed))
                        or not pr and (landed_copy or (landed_state or {}).get("status") in ("done", "merged")))
            if (landed_state or {}).get("status") == "dropped" or roadmap.get(item.split("/")[0]) == "dropped":
                continue
            if "/" in item and not finished and (task._dropped(item.split("/")[0], top, history)
                                                 or task.part_removed(top, item, history)):
                continue
            if is_story and not path and landed_state and story.plan_ref(top, item, history) == landed:
                continue  # The first landed part can carry approval newer than the published plan.
            recorded_finished = state["status"] in ("done", "merged")
            if (finished or recorded_finished) and not path:
                continue
            # Plain next has already checked local folders during cleanup.
            needs_history = not is_story and (not path or not checked_worktrees or recorded_finished)
            if remote and not finished and not pr and (branch in starts or needs_history):
                check_history.add(branch)
            reason = ("Check the saved branches and pull request." if conflict or unreadable else
                      PAUSED if stops.stopped(top, item) else "")
            action = "wait" if reason else "cleanup" if finished else "local" if path else "pickup"
            candidates[item].append(Entry(item, branch, selected, {**repo.without_size_stop(state), "branch": branch},
                                          plan, path, action, reason, pr))

    exact = board_facts.recovery_pr_history(top, check_history)
    promoted.update(entry.state["from_fix"] for entries in candidates.values() for entry in entries
                    if entry.state.get("from_fix"))
    found = {}
    for item, entries in candidates.items():
        if item in promoted:
            continue
        entry = entries[0]
        branch = entry.branch
        states = exact.get(branch, set())
        if "MERGED" in states and not entry.path or branch in starts and "CLOSED" in states:
            continue
        if len(entries) > 1:
            entry.action, entry.reason = "wait", "More than one branch has this work. Check these branches."
        elif entry.action != "wait":
            if "MERGED" in states:
                entry.action = "cleanup"
            elif not entry.path and (branch in starts and branch not in exact or "OPEN" in states):
                entry.action, entry.reason = "wait", "Check the saved branches and pull request."
            elif entry.action != "cleanup" and entry.state["status"] in ("done", "merged"):
                entry.action, entry.reason = "wait", "Check whether the pull request merged."
            elif branch in starts:
                entry.reason = "Pick up the saved start record."
        found[item] = entry
    for item, row in pending.items():
        found[item] = Entry(item, row["branch"], row["head"], {}, path=Path(row["moved_path"]), action="cleanup",
                            reason="Its cleanup is still pending.")
    for item in invalid:
        found[item] = Entry(item, "", "", {}, action="wait",
                            reason="Check the saved cleanup record before you continue.")
    return found
