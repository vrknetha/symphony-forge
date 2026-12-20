"""Read recoverable work without making or moving a checkout."""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forge import repo
from forge.git.item_records import _item_file as _codex_item_file
from forge.workflows import (
    agent_tools, board_facts, board_reads, codex, journey, native, status_facts, stops, task_records as task,
)
from forge.workflows import plan_records as story
from forge.workflows.plan_records import unbuilt_fix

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
    from forge.workflows.status_facts import _commit, branch_tips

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


def _oid(top: Path, ref: str) -> str:
    done = repo.run("git", "rev-parse", "-q", "--verify", f"{ref}^{{commit}}", cwd=top)
    head = done.stdout.strip() if done.returncode == 0 else ""
    return head if OID.fullmatch(head) else ""


def _remote_branch_head(top: Path, branch: str, *, is_story: bool) -> str:
    ref = f"refs/remotes/origin/{branch}"
    if repo.run("git", "fetch", "-q", "origin", f"+refs/heads/{branch}:{ref}", cwd=top, timeout=10).returncode == 0:
        head = _oid(top, ref)
        if not is_story:
            repo.run("git", "fetch", "-q", "origin", repo.replayed_tags(branch), cwd=top, timeout=10)
        return head
    cached = _oid(top, f"refs/remotes/origin/{branch}")
    if not cached:
        return ""
    listed = repo.run("git", "ls-remote", "--refs", "origin", f"refs/heads/{branch}", cwd=top, timeout=10)
    if listed.returncode == 0:
        if listed.stdout.strip():
            oid = listed.stdout.split()[0]
            return oid if OID.fullmatch(oid) else cached
        return ""
    return cached


def _open_prs_live(top: Path) -> list[dict[str, Any]]:
    if not shutil.which("gh"):
        return []
    return board_facts._listing(top, "open", fields=board_facts.QUEUE_OPEN) or []


def _open_pr_head(top: Path, branch: str, open_prs: list[dict[str, Any]] | None = None) -> tuple[str, bool]:
    prs = _open_prs_live(top) if open_prs is None else open_prs
    pr = next((row for row in prs if row.get("headRefName") == branch
               and row.get("isCrossRepository") is not True), None)
    if pr is None:
        return "", False
    head = pr.get("headRefOid")
    return (head, False) if isinstance(head, str) and OID.fullmatch(head) else ("", True)


def _start_tag_head(top: Path, item: str, branch: str, *, is_story: bool) -> tuple[str, str]:
    tag_ref = f"{START}{branch}"
    tag_head = _oid(top, tag_ref)
    if not tag_head:
        listed = repo.run("git", "ls-remote", "--refs", "origin", tag_ref, cwd=top, timeout=10)
        if listed.returncode == 0 and listed.stdout.strip():
            oid = listed.stdout.split()[0]
            tag_head = oid if OID.fullmatch(oid) else ""
    if not tag_head:
        return "", ""
    landed = story.landed_ref(top)
    rel = repo.state_path(item)
    landed_state = story.json_of(story.show(top, landed, rel))
    roadmap = {row["key"]: row.get("status") for row in repo.roadmap(top)}
    if (landed_state or {}).get("status") == "dropped" or roadmap.get(item.split("/")[0]) == "dropped":
        return "", ""
    if is_story:
        if landed_state and story.plan_ref(top, item) == landed:
            return "", ""
    else:
        if (landed_state or {}).get("status") in ("done", "merged") or task._merged(landed, item, top):
            return "", ""
        if "/" in item and (task._dropped(item.split("/")[0], top, None) or task.part_removed(top, item)):
            return "", ""
    exact = board_facts.recovery_pr_history(top, {branch})
    if branch in exact:
        states = exact[branch]
        if "MERGED" in states or "CLOSED" in states:
            return "", ""
        if "OPEN" in states:
            return "", "Check the saved branches and pull request."
    elif shutil.which("gh"):
        return "", "Check the saved branches and pull request."
    return tag_head, ""


def _resolve_branch(top: Path, item: str, branch: str, *, is_story: bool,
                    source: Any = None, open_prs: list[dict[str, Any]] | None = None
                    ) -> tuple[str, str, str, dict[str, Any]] | None:
    next_cmd = f"forge read {item}" if is_story else f"forge work {item}"
    if isinstance(source, Entry) and source.branch and source.branch != branch:
        return None
    local_head = _oid(top, f"refs/heads/{branch}")
    remote_head = _remote_branch_head(top, branch, is_story=is_story)
    pr_head, missing_pr_head = _open_pr_head(top, branch, open_prs)
    heads = {head for head in (local_head, remote_head, pr_head) if head}
    if not heads and not missing_pr_head:
        tag_head, wait_reason = _start_tag_head(top, item, branch, is_story=is_story)
        if wait_reason:
            raise repo.Refused(f"{item} cannot be picked up automatically. {wait_reason}", next_cmd)
        if tag_head:
            heads.add(tag_head)
    if not heads:
        return None
    _fetch_missing(top, heads)
    if any(not _oid(top, head) for head in heads):
        raise repo.Refused(f"Forge could not fetch the saved commit for {item}.", next_cmd)
    newest = [head for head in sorted(heads) if all(_ancestor(top, other, head) for other in heads)]
    if missing_pr_head or len(newest) != 1:
        raise repo.Refused(f"Local and remote work for {item} differ. Reconcile the branch first.", next_cmd)
    selected = newest[0]
    hint_head = ""
    if isinstance(source, Entry) and OID.fullmatch(source.head):
        hint_head = source.head
    elif isinstance(source, str) and source.strip():
        raw = source.strip()
        hint_head = raw if OID.fullmatch(raw) else _oid(top, raw)
        if not hint_head:
            raise repo.Refused(f"Local and remote work for {item} differ. Reconcile the branch first.", next_cmd)
    if hint_head:
        _fetch_missing(top, {hint_head})
        if not _oid(top, hint_head) or not _ancestor(top, hint_head, selected):
            raise repo.Refused(f"Local and remote work for {item} differ. Reconcile the branch first.", next_cmd)
    rel = repo.state_path(item)
    def _matches(head: str) -> dict[str, Any]:
        row = story.json_of(story.show(top, head, rel))
        return row if row and (row.get("branch") == branch
                               or branch.startswith(("story/", "forge/")) and not row.get("branch")) else {}
    state = _matches(selected)
    if not state:
        if any(_matches(head) for head in heads):
            raise repo.Refused(f"Local and remote work for {item} differ. Reconcile the branch first.", next_cmd)
        return None
    if not is_story and "/" not in item and state.get("status") == "dropped":
        raise repo.Refused(f"Fix {item} is dropped.", f"forge fix drop {item} --undo")
    if is_story:
        landed = story.landed_ref(top)
        landed_state = story.json_of(story.show(top, landed, rel))
        roadmap = {row["key"]: row.get("status") for row in repo.roadmap(top)}
        if (state.get("status") in ("dropped", "done", "merged")
                or (landed_state or {}).get("status") == "dropped"
                or roadmap.get(item) == "dropped"
                or story.show(top, selected, f"plans/{item}.md") is None):
            return None
    return selected, local_head, remote_head, state


def _checkout_branch(top: Path, item: str, branch: str, path: Path, selected: str,
                     local_head: str, remote_head: str, *, is_story: bool) -> Path:
    if path.exists() or path.is_symlink():
        next_cmd = f"forge read {item}" if is_story else f"forge land {item}"
        raise repo.Refused(
            f"The folder {path} already exists and is not a checkout of {branch}. Move or remove it first.",
            next_cmd)
    if local_head:
        repo.git("worktree", "add", "-q", str(path), branch, cwd=top)
        if selected != local_head:
            if repo.run("git", "merge", "--ff-only", "--no-overwrite-ignore", selected, cwd=path).returncode:
                next_cmd = f"forge read {item}" if is_story else f"forge work {item}"
                raise repo.Refused(f"Local and remote work for {item} differ. Reconcile the branch first.", next_cmd)
    else:
        repo.git("worktree", "add", "-q", "--no-track", "-b", branch, str(path), selected, cwd=top)
        if remote_head == selected and _oid(top, f"refs/remotes/origin/{branch}") == selected:
            repo.run("git", "branch", "--set-upstream-to", f"origin/{branch}", branch, cwd=path)
    return path


def pick_up_work(item: str, branches: list[str], *, allow_size: bool = False,
                 tool: str | None = None) -> Path | None:
    """Find the item's checkout, or make one from its verified Git or pull-request source."""
    from forge.workflows import owner_choices

    top = repo.root()
    for branch, tree in story.worktrees(top).items():
        state = repo.read_state(item, tree)
        if state and (state.get("branch") == branch
                      or branch in branches and branch.startswith("forge/") and not state.get("branch")):
            if tool:
                agent_tools.check_tool(tree, item, tool)
            if not allow_size:
                owner_choices.require_size(tree, state)
            return tree
    open_prs = _open_prs_live(top)
    found = []
    for branch in branches:
        if resolved := _resolve_branch(top, item, branch, is_story=False, open_prs=open_prs):
            found.append((branch, *resolved))
    if not found:
        return None
    if len(found) > 1:
        raise repo.Refused(f"More than one branch has {item}. Check these branches.", f"forge work {item}")
    branch, selected, local_head, remote_head, state = found[0]
    if tool:
        agent_tools.check_tool(top, item, tool, ref=selected)
    path = task._folder(item.replace("/", "-") if "/" in item else f"fix-{item}")
    _checkout_branch(top, item, branch, path, selected, local_head, remote_head, is_story=False)
    if not allow_size:
        owner_choices.require_size(path, state)
    return path


def pick_up_plan(top: Path, key: str, source: Any = None) -> Path:
    """Reuse a usable story checkout or create one from its verified source under the plan lock."""
    if not story.KEY.fullmatch(key):
        repo.refuse(story.STORY_REFUSALS["no_story"], key=key)
    branch = f"story/{key}"
    folder = story.stories_here(top).get(key)
    if folder is not None:
        if repo.read_state(key, folder) is not None and (folder / "plans" / f"{key}.md").is_file():
            return folder
        raise repo.Refused(
            f"The checkout at {folder} for {branch} is missing its plan or state. Fix or remove it first.",
            f"forge read {key}")
    resolved = _resolve_branch(top, key, branch, is_story=True, source=source)
    if resolved is None:
        if (source is None and repo.current_branch(top) != repo.default_branch(top)
                and repo.read_state(key, top) is not None and (top / "plans" / f"{key}.md").is_file()):
            return top
        repo.refuse(story.STORY_REFUSALS["no_story"], key=key)
    selected, local_head, remote_head, _ = resolved
    main = Path(repo.git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top)).parent
    path = main.parent / f"{main.name}-{branch.replace('/', '-')}"
    return _checkout_branch(top, key, branch, path, selected, local_head, remote_head, is_story=True)


# A task's or fix's status, as WORK and CLOSE write it: what it means and what to run next.
STATUS = {
    "started": ("{label} is started; its worker hasn't run yet.", "forge land {item}"),
    "working": ("A worker is building {label}.", "wait for it to finish, then forge close {item}"),
    "reviewing": ("{label} is being reviewed.", "wait for the review, then forge close {item}"),
    "fixing": ("Close stopped on {label}: {reason}.", "forge work {item}"),
    "waiting for checks": ("{label} is waiting for its checks.", "forge close {item}"),
    "checks failed": ("{label}'s checks failed.", "forge work {item}"),
    "conflict": ("{label} has a merge conflict.", "forge work {item}"),
    "ready": ("{label} is ready to merge.",
              "merge its pull request, then forge next"),
}


def _item(item: str, label: str, state: dict[str, Any], top: Path,
          path: Path | None, prs: dict[str, dict[str, Any]] | None,
          refusals: dict[Path, str], statuses: dict[str, str] | None = None, *, resolved: bool = False) -> list[str]:
    from forge.workflows import ask_tool, close, owner_choices
    from forge.workflows import review_records as review

    if held := board_reads._native_round(top, item, label, "Build"):
        wait = journey.wait_line(top, item, state, journey.started(top, item, state, "build"),
                                 {}, "unknown", "build")
        return held[:1] + ([wait] if wait else []) + held[1:]
    pr = (prs or {}).get(state.get("branch", "")) or {}
    if not resolved:
        state = board_reads.at_ref(top, item, state, pr)
    if state.get("status") == "dropped":
        return []
    checks = board_reads._checks(pr, board_reads._report_config(path or top, refusals)["checks"])[0] if pr else "unknown"
    status, receipt = board_reads._item_readiness(item, state, top, checks, pr=pr)
    status = status or "started"
    if statuses is not None:
        statuses[item] = "hotspot" if state.get("stop") and not state["stop"].get("choice") else status
    if state.get("stop") and not state["stop"].get("choice"):
        stop = state["stop"]
        if "question" in stop:
            shown = stop["question"] if stop.get("predicted_files") else ask_tool.format_stuck_question(stop["question"], item=item, tool=stop.get("tool") or state.get("tool") or "", can_split=not owner_choices.split_fix(state))
            return [f"Forge stopped {label}. Ask the human:", shown,
                    f'Next: cd {repo.quote(str(path or top))} && forge fix allow-large "<reason>"' if stop.get("predicted_files")
                    else "Next: " + close.REFUSALS["stuck"][1].format(item=item, choices=owner_choices.review_choices(state, stuck=True))]
        return [f"Close stopped {label}: its review reached the round limit with open findings.",
                review.stop_question(path or top, item, state),
                "Next: " + close.REFUSALS["hotspot"][1].format(item=item, choices=owner_choices.review_choices(state))]
    if question := owner_choices.worker_question(top, item, pr):
        hint = ask_tool.worker_question_instruction(question, target=item)
        return [f"The worker on {label} asked a question. Ask the human:", question, *([hint] if hint else []),
                "Next: " + close.REFUSALS["question"][1].format(item=item)]
    if not path and status not in ("ready", "merged", "done", "conflict"):  # its checkout is on another machine
        if pr or status_facts._commit(top, f"refs/remotes/origin/{state.get('branch', '')}"):
            return [f"{label} has no checkout on this machine.", f"Next: forge work {item}"]
        starter = board_reads._starters(top).get(repo.state_path(item)) or "the person who started it"
        return [f"{label} was started by {starter} and runs on their machine."]
    if receipt.get("tidied") is True:
        return []
    if status == "ready" and (not path or receipt.get("shared")) and repo.merge_setting(top) == "agent" and (
            not path or repo.git("rev-parse", "HEAD", cwd=path) == receipt["commit"]):
        return [f"{label} is ready to merge.", f"Next: forge merge {item}"]
    if status == "ready" and path and receipt.get("shared"):
        if repo.merge_setting(top) == "agent":
            return [f"{label} is ready to merge, but this worktree is behind its pull request.",
                    f"Next: git -C {repo.quote(str(path))} pull, then forge close {item}"]
        if repo.git("rev-parse", "HEAD", cwd=path) == receipt["commit"]:
            return [f"{label} was closed clean on another machine; close it here to check it again.",
                    f"Next: forge close {item}"]
    if status == "merged" and path:
        if receipt.get("review") == "clean" and repo.merge_setting(top) == "agent":
            return [f"{label} is merged; Forge needs to finish tidying up.",
                    f"Next: forge merge {item}"]
        return [f"{label} is merged; clean up its worktree.",
                f"Next: git worktree remove {repo.quote(str(path))}"]
    sentence, step = STATUS.get(status, ("{label} is {status}.", "forge close {item}"))
    # forge work holds the item's lock, recording its own process, until its round ends.
    lock = _codex_item_file(top, item, ".lock", "Build")
    runs = board_reads.active_runs(top, item, round_number=state.get("round"))
    if status == "working" and (resume := board_reads.stopped_worker(top, item, state, runs)):
        sentence, step = "{label}'s worker has stopped.", resume
    if (status not in ("merged", "done") and any(run.get("kind") == "test" for run in runs)
            and not any(run.get("kind") in ("work", "worker", "review") for run in runs)
            and native.lock_alive(lock) is False):
        sentence, step = "Tests are running for {label}.", "wait for them to finish, then forge next"
    switch = (state.get("why"), state.get("done_when")) == (close.WHY, close.DONE)
    if status == "started" and path and state.get("kind") == "fix" and not unbuilt_fix(item, state, path):
        sentence, step = "{label} has a work commit.", "forge close {item}"
    if status == "ready" and close.merger(top, state) == "agent":
        sentence, step = "{label} is ready to merge.", "forge merge {item}"
    if status == "started" and state.get("kind") == "story-done":  # Forge made the change already
        sentence, step = "{label} records a finished story's outcome.", "forge close {item}"
    if status == "started" and switch:
        sentence, step = "{label} is started.", "the repo owner runs forge merge enable in their own terminal"
    values = {"item": item, "label": label, "status": status,
              "reason": str(state.get("reason") or "it has serious findings or red checks").rstrip(".")}
    if status == "fixing":
        findings = [f.get("title", "a serious finding") for _, f in
                    review.blocking(state.get("review") or {}) if isinstance(f, dict)]
        if findings:
            values["reason"] = "; ".join(findings)
    if status == "ready" and not pr.get("url") and state.get("branch") and shutil.which("gh"):
        # The bulk list missed it (GitHub can time out on it); ask for this branch's link alone.
        view = repo.run("gh", "pr", "view", state["branch"], "--json", "url", "--jq", ".url", cwd=top)
        pr = {"url": view.stdout.strip()} if view.returncode == 0 and view.stdout.strip() else pr
    stop = state.get("stop") or {}
    answered = ([f"The repo's default answered the review loop stop on {label}: narrow it to its "
                 "Done-when lines; follow-up fixes own the open findings: "
                 f"{', '.join(stop.get('fixes') or []) or 'none'}."] if stop.get("by") == "default" else [])
    if status == "ready" and (url := pr.get("url")):
        next_step = (step.format(**values) if step == "forge merge {item}"
                     else f"merge {url}, then forge next")
        return answered + [f"{label} is ready to merge: {url}", f"Next: {next_step}"]
    built = ""
    if step in ("forge work {item}", "forge land {item}"):
        built = _builder(item, state, path or top, refusals)
        if not built and state.get("tool"):
            built = f"  # {state['tool'].title()} builds it"
    wait = journey.wait_line(top, item, state, journey.started(top, item, state, "build"),
                             pr, checks, "build")
    return answered + [sentence.format(**values), *([wait] if wait else []),
                       f"Next: {step.format(**values)}{built}"]


def _builder(item: str, state: dict[str, Any], folder: Path, refusals: dict[Path, str]) -> str:
    """Show the model source for an explicit Claude frontend choice or local settings."""
    cfg = board_reads._report_config(folder, refusals)
    tool = state.get("tool")
    if "local" not in cfg and tool != "claude":
        return ""
    # Keep in step with forge work's choice of design and kind in worker.work.
    key, _, name = item.partition("/")
    design = (repo.user_facing(cfg, task.rows(task.sections((folder / "plans" / f"{key}.md").read_text(
        encoding="utf-8"))).get(name, {})) if name else
        state.get("fix_kind") == "ui")
    claude_frontend = design and tool == "claude"
    if not claude_frontend and "local" not in cfg:
        return ""
    later = (design or repo.worker(cfg, "build", design, tool)[0] == "codex") and bool(
        codex.record(folder, item).get("start") or state.get("status", "started") != "started")
    if claude_frontend:
        _, _, reason = repo.worker(cfg, "fix" if later else "build", design, tool)
        return f"  # Claude builds it ({reason})"
    kind = "fix" if later else "build" if name else "lite"
    if not name and state.get("fix_kind"):
        kind = "build" if state["fix_kind"] == "backend" else "lite"
    sources = repo.setting_sources(cfg, kind, design)
    return f"  # {repo.worker(cfg, kind, design, tool)[0].title()} builds it ({sources})"
