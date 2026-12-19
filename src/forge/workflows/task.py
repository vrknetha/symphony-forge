"""Starting work: a task of an approved story, a fix with its why and done-when, and the human's
permission for a fix to go over the fix limit. Also the story-doc reading that work needs."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

from forge import repo
from forge.adapters.process_control import _alive
from forge.git.item_records import _item_file, branch_item as branch_item, merged as _merged, show as show
from forge.repo import git, refuse, run
from forge.state.item_records import rows as rows, sections as sections
from forge.state.run_files import read_record as _json
from forge.workflows import lane_state as _lane_state, plan_records, read_notes, slack_post, stop_records as _stop_records
from forge.workflows.slack_post import publish_start as publish_start


def _story():
    from forge.workflows import story
    return story
from forge.workflows.plan_records import (
    COORDINATOR_GUIDES as COORDINATOR_GUIDES,
    _overlap as _overlap,
    cell_list as cell_list,
    developer as developer,
    owner as owner,
    unbuilt_fix as unbuilt_fix,
)

IDEAS = "plans/ideas.md"  # a carried idea is not work

REFUSALS = {
    "bad_task": ("{item!r} is not a task; a task is named KEY/TASK.", "forge next"),
    "no_doc": ("Story {key} has no story doc on {default} or on story/{key}.",
               'forge story new {key} "<title>"'),
    "no_task": ("The story doc of {key} has no task {task}.", "forge next"),
    "not_approved": ("Story {key} is not approved yet.", "forge next"),
    "dropped": ("Story {key} is dropped, so its parts stop.", "forge next"),
    "changed": ('"What changes for you" or "Done when" of story {key} changed after its approval, '
                "so it needs a new approval.", "forge next"),
    "started": ("{item} is already started on {branch}{person}.", "forge {command} {item}"),
    "waiting": ("{item} waits for {deps} to merge first.", "forge next"),
    "base_not_started": ("{item} builds on {base}, which hasn't started yet.", "forge task start {base}"),
    "base_local": ("{item} waits for {base} to publish reviewed changes.", "forge close {base}"),
    "base_not_built": ("{item} builds on {base}, whose latest changes haven't passed review.", "forge close {base}"),
    "base_stacked": ("{item} waits for {base}, which builds on {below}, so it starts once {below} merges.", "forge next"),
    "base_behind": ("{item} waits for {base} to include the merge of {below} from {default}.", "forge close {base}"),
    "base_older": ("{item} waits for {base}, which runs an older Forge release, so it starts once {base} merges.", "forge next"),
    "two_bases": ("{item} waits for {deps}, so it starts once all but one of them merge.", "forge next"),
    "overlap": ("{item} would change {paths}, which {other} is changing and hasn't merged yet.",
                "forge close {other}"),
    "fix_lines": ("A fix needs a one-line why and a one-line done-when.",
                  'forge fix start "<why>" --done "<done when>"'),
    "fix_placeholder": ("Find the problem to solve does not name a problem to fix. Nothing started.",
                        'forge start "<the idea you want to explore>"'),
    "fix_kind": ("A prototype fix needs --kind ui, backend or mechanical.",
                 'forge fix start "<why>" --done "<done when>" --kind <kind>'),
    "not_fix": ("{branch} is not a fix, and allow-large works only inside a fix's folder.",
                'cd <the fix folder> && forge fix allow-large "<reason>"'),
    "worker_allow": ("A worker cannot record this allowance. Stop and report this refusal "
                     "to the coordinator.", "forge next"),
    "no_reason": ("The permission needs a one-line reason.", 'forge fix allow-large "<reason>"'),
    "bad_slug": ("{slug!r} is not a fix name; a fix name is lowercase words joined by hyphens.",
                 'forge fix start "<why>" --done "<done when>" --slug <name>'),
    "amend_lines": ("A new done-when needs one line of text and a one-line reason.",
                    'forge fix amend {fix} --done "<done when>" --because "<why>"'),
    "amend_choice": ("Use either --done to replace the Done-when or --append to add to it.",
                     'forge fix amend {fix} --append "<text>" --because "<why>"'),
    "settings": ("forge.toml changes settings. This item's Done-when must name forge.toml. "
                 "The branch keeps its change.",
                 'forge fix amend {item} --done "<done when naming forge.toml>" --because "<why>"'),
    "task_settings": ("forge.toml changes settings. This item's Done-when must name forge.toml. "
                      "The branch keeps its change.",
                      "In this task checkout, name forge.toml in the plan's covered Done-when details "
                      "and commit the plan, then forge close {item}"),
    "empty_fix_unverified": ("After merging the default branch, this fix has no change left. "
                             "Forge could not verify the changes on the default branch.{detail}",
                             "forge work {item}"),
    "records_only_fix": ("The build round did not finish. This fix changes only Forge's records.{detail}",
                         "forge work {item}"),
}


# --- the story doc ---------------------------------------------------------------------


def approval_hash(text: str) -> str | None:
    """The hash an approval binds: "What changes for you" and "Done when", nothing else."""
    from forge import story

    return plan_records.approval_hash(text)


def apply_review_choice(top: Path, item: str, choice: str, reason: str) -> tuple[bool, str]:
    """Publish a task's owner choice in its builder plan and bring it to the worker."""
    from forge import story
    from forge.state import score
    from forge.workflows import plan_scope, read_notes

    match = repo.ITEM.fullmatch(item)
    if not match or not match["task"]:
        return False, ""  # fixes already carry their Done-when and choice in their own record
    key, name = match["key"], match["task"]
    branch, rel = f"story/{key}", f"plans/{key}.md"
    retry = f'forge close {item} --resolve {choice} --reason {repo.quote(reason)}'
    if git("status", "--porcelain", cwd=top):
        raise repo.Refused("Commit or stash the task's changes before updating its plan.", retry)
    git("fetch", "-q", "origin", cwd=top)
    source = plan_records.plan_ref(top, key)
    folder = _story().stories_here(top).get(key)
    if folder is None:
        if git("branch", "--list", branch, cwd=top):
            main = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=top)).parent
            folder = main.parent / f"{main.name}-story-{key}"
            git("worktree", "add", "-q", str(folder), branch, cwd=top)
        else:
            folder = plan_records.add_worktree(top, branch, source)
    if git("status", "--porcelain", cwd=folder):
        raise repo.Refused("Commit or stash the story's changes before updating its plan.", retry)
    updated = run("git", "merge", "-q", "--ff-only", source, cwd=folder)
    if updated.returncode:
        raise repo.Refused("The local and published story plans diverged; reconcile them first.", retry)
    path = folder / rel
    text = path.read_text(encoding="utf-8")
    existing = rows(sections(text))
    row = existing[name]
    clean_reason = " ".join(reason.split())
    note = f"Owner's {choice} choice for {name}: {clean_reason}"
    followup = folded = ""
    open_findings: list[dict[str, Any]] = []
    delivers_cell = ""
    if choice == "split":
        review = (repo.read_state(item, top) or {}).get("review") or {}
        open_findings = score.open_findings(review)
        split_findings = [finding for finding in open_findings
                          if finding.get("follow_up") != score.ROUND_LIMIT_FOLLOW_UP]
        delivers = clean_reason
        if split_findings:
            details = "; ".join(f"{f['title']} ({f['file']}:{f['line']})" for f in split_findings)
            delivers = f"{clean_reason} — Split findings: {details}"
        delivers_cell = " ".join(delivers.split()).replace("|", "/")
        # A failed push or task merge can be retried without creating another follow-up.
        followup = next(
            (row_id for row_id, entry in existing.items()
             if (row_id == f"{name}-FOLLOWUP" or row_id.startswith(f"{name}-FOLLOWUP-"))
             and entry.get("What it delivers", "") == delivers_cell),
            "",
        )
        if not followup:
            folded = plan_scope.split_target(top, key, name, existing, text)
            followup = folded
    changed = False
    moved_notes = ""
    notes = folder / f"plans/{key}.read.md"
    if choice == "split" and not followup:
        followup, number = f"{name}-FOLLOWUP", 2
        while followup in existing:
            followup, number = f"{name}-FOLLOWUP-{number}", number + 1
        following = {**row, "ID": followup, "Name": f"Follow-up for {row['Name']}",
                     "What it delivers": delivers_cell, "After": name}
        lines = text.splitlines(keepends=True)
        index = next(i for i, line in enumerate(lines)
                     if line.lstrip().startswith("|") and
                     line.strip().strip("|").split("|")[0].strip("` ") == name)
        lines.insert(index + 1, "| " + " | ".join(following.values()) + " |\n")
        text = "".join(lines)
        changed = True
    if choice == "split" and (folded or changed):
        numbers = read_notes.split_numbers(top, item, open_findings)
        if numbers and notes.is_file():
            moved_notes = read_notes.split(notes.read_text(encoding="utf-8"), numbers, followup)
            changed = True
    entries = [(row["Covers"], note)]
    if folded:
        entries.append((existing[folded]["Covers"] or row["Covers"],
                        f"Split findings from {name} folded into {folded}: {delivers_cell}"))
    text, added = plan_scope.add_details(text, entries)
    changed = changed or added
    if changed:
        plan_records.parse(text, folder, key=key)
        path.write_text(text, encoding="utf-8", newline="\n")
        paths = [rel]
        if moved_notes:
            notes.write_text(moved_notes, encoding="utf-8", newline="\n")
            paths.append(notes.relative_to(folder).as_posix())
        repo.commit_state(f"Record the owner's {choice} choice in the plan", *paths, top=folder)
    git("push", "-q", "-u", "origin", branch, cwd=folder)
    merged = run("git", "merge", "-q", "--no-edit", branch, cwd=top)
    if merged.returncode:
        if not run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=top).returncode:
            git("merge", "--abort", cwd=top)
        raise repo.Refused("The updated story plan conflicts with this task; merge the story branch first.",
                           f"git merge {branch}, resolve and commit, then {retry}")
    return True, f"{key}/{followup}" if choice == "split" and followup else ""


# --- branches, checkouts and the default branch ----------------------------------------


def check_settings_change(item: str, top: Path, state: dict[str, Any], default: str) -> None:
    """Refuse unlisted settings changes without editing the branch."""
    from forge import review_skip

    if state.get("kind") == "adopt" or settings_allowed(item, top, state) or not git(
            "diff", f"origin/{default}...HEAD", "--", "forge.toml", cwd=top):
        return
    head = git("show", "HEAD:forge.toml", cwd=top)
    text = git("show", f"origin/{default}:forge.toml", cwd=top)
    if review_skip.generated_settings(item, state, text, head):
        return
    refuse(REFUSALS["task_settings" if repo.ITEM.fullmatch(item)["task"] else "settings"], item=item)


def settings_allowed(item: str, top: Path, state: dict[str, Any]) -> bool:
    """Only this item's own Done-when can permit forge.toml edits."""
    done = state.get("done_when", "")
    if (match := repo.ITEM.fullmatch(item))["task"]:
        from forge import story

        text = (top / "plans" / f"{match['key']}.md").read_text(encoding="utf-8")
        row = rows(sections(text)).get(match["task"], {})
        covers = {int(n) for n in re.findall(r"\d+", row.get("Covers", ""))}
        try:
            parsed = plan_records.parse(text)
        except ValueError as exc:
            refuse(plan_records.STORY_REFUSALS["bad_doc"], doc=f"plans/{match['key']}.md", problem=exc)
        done = "\n".join(story.item(parsed, n, True) for n in parsed["done"] if n in covers)
    return "forge.toml" in done


from forge.workflows.pins import main_ref as main_ref


def _folder(name: str) -> Path:
    """A new worktree folder next to the main checkout, named <repo>-<name>."""
    main = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).parent
    return main.parent / f"{main.name}-{name}"


def check_tool(top: Path, item: str, family: str, *, ref: str = "HEAD",
               allow_native: bool = True) -> None:
    """Check the selected builder before changing the item. Starts need the runner's SDK."""
    from forge import agent_tools, antigravity, routing

    config = repo.config(top) if ref == "HEAD" else repo._with_local(repo.default_config(top, ref), top)
    config = routing.routed(top, config, ref)
    tools = config["tools"]
    if family != "antigravity" and tools not in ("both", family):
        source = repo.LOCAL if "tools" in config.get("local", {}) else "forge.toml"
        raise repo.Refused(f"{source}'s tools is {tools}, so this can't be built on {family}.",
                           f"run it again with --tool {tools}, or without --tool")
    if config["boxes"] == "ssh":
        return
    native = (allow_native and family != "antigravity" and repo.coordinator() == family
              and os.environ.get("FORGE_RUNNER") != "1"
              and (family != "codex" or config["codex_fast"] != "off"))
    driver = agent_tools.tool(family, native=native)
    if problem := driver.health():
        raise repo.Refused(problem, antigravity.INSTALL if driver.route == "cli" else "forge doctor --fix")


def pick_up(item: str, branches: list[str], *, allow_size: bool = False,
            tool: str | None = None) -> Path | None:
    """Find the item's checkout, or make one from its verified Git or pull-request source."""
    from forge import recovery

    return recovery.pick_up_work(item, branches, allow_size=allow_size, tool=tool)


def _new_checkout(item: str, branch: str, folder: str, base: str, state: dict[str, Any],
                  message: str, carry: tuple[str, list[str]] | None = None) -> Path:
    """Make the branch in its own worktree and commit the item's state there, after a first
    commit of the files `carry` names from its branch."""
    from forge import workqueue

    path = _folder(folder)
    resuming, carry_done = workqueue.prepare_checkout(item, branch, path, base, carry)
    rel = repo.write_state(item, repo.add_step({**state, "status": "started", "branch": branch},
                                               "start"), path)
    if carry and not carry_done:  # after the state, so the git hooks know the branch
        # Copying files alone would lose the story's starter and approval after cleanup.
        git("update-ref", f"refs/tags/forge-plan/{branch}", carry[0], *(("",) if not resuming else ()), cwd=path)
        git("checkout", carry[0], "--", *carry[1], cwd=path)
        key = item.split("/")[0]
        entries = json.loads(show(carry[0], "plans/roadmap.json") or "{}").get("items", [])
        entry = next((entry for entry in entries if entry["key"] == key), None)
        if entry and key not in {entry["key"] for entry in repo.roadmap(path)}:
            from forge import story
            carry[1].extend(plan_records.add_to_roadmap(path, [entry]))
        repo.commit_state(f"Bring in the approved plan from {carry[0]}", *carry[1], top=path)
    repo.commit_state(message, rel, top=path)
    publish_start(path, branch)
    return path


def _task_next(item: str, path: Path) -> str:
    """Check the profile after its worktree exists, before telling an SSH user to work."""
    if not os.environ.get("SSH_CONNECTION"):
        return f"Next: forge land {item}"
    from forge import antigravity, routing

    config = routing.routed(path, repo.config(path))
    if config["boxes"] == "ssh" or repo.worker_family(config, False) != "antigravity":
        return f"Next: forge land {item}"
    signed_in, reason = antigravity.signed_in(path, mode="full", again=f"forge work {item}")
    if signed_in is False:
        return ("Antigravity's full profile for this worktree is not signed in.\n"
                f"Next: {reason}")
    if signed_in is None:
        return (f"Forge could not check Antigravity's sign-in for this worktree: {reason}.\n"
                f"Next: cd {repo.quote(str(path))} && forge doctor")
    return f"Next: forge land {item}"


def starters(top: Path, ref: str = "--all") -> dict[str, str]:
    """Names from the commits that started items, never from their later contributors."""
    log = git("log", ref, "--reverse", "--diff-filter=A", "--no-renames", "--grep=^Start ",
              "--format=%x00%an%x00", "--name-only", "--", ".factory/stories", ".factory/fixes",
              cwd=top).split("\0")[1:]
    found: dict[str, str] = {}
    for name, paths in zip(log[::2], log[1::2]):
        for rel in paths.splitlines():
            if rel.endswith(".json"):
                found.setdefault(rel, name)
    return found


def github_login(top: Path, *, warn: bool = True) -> str | None:
    def read() -> str | None:
        result = run("gh", "api", "user", "--jq", ".login", cwd=top)
        if not result.returncode and result.stdout.strip():
            return result.stdout.strip()
        if warn:
            print("Could not read your GitHub login; assignment matching is unavailable.", file=sys.stderr)
        return None
    return repo.command_fact("GitHub login", top, read)


def assign(args: argparse.Namespace) -> None:
    from forge import story

    top, login = repo.root(), args.login
    match = repo.ITEM.fullmatch(args.item)
    if not match or not plan_records.KEY.fullmatch(match["key"]):
        raise repo.Refused("Use a story key or a story key and part to assign work.",
                           "forge assign <KEY or KEY/TASK> <login>")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?", login) or "--" in login:
        raise repo.Refused("Use a GitHub username with letters, digits and single hyphens, without @.",
                           "forge assign <KEY or KEY/TASK> <login>")
    key, part = match["key"], match["task"]
    main_ref()
    branch, rel = f"story/{key}", f"plans/{key}.md"
    source = plan_records.plan_ref(top, key)
    text = plan_records.show(top, source, rel) or ""
    tasks = rows(sections(text))
    if not tasks:
        raise repo.Refused("This story has no plan. Plan it first, then assign it.", "forge next")
    if part and part not in tasks:
        refuse(REFUSALS["no_task"], key=key, task=part)
    path = _story().stories_here(top).get(key)
    if path and git("status", "--porcelain", cwd=path):
        raise repo.Refused("The story has local changes. Commit or set them aside before you assign it.",
                           "forge next")
    if path is None:
        if git("branch", "--list", branch, cwd=top):
            path = _folder(branch.replace("/", "-"))
            git("worktree", "add", "-q", str(path), branch, cwd=top)
        else:
            path = plan_records.add_worktree(top, branch, source)
    if git("rev-parse", "HEAD", cwd=path) != git("rev-parse", source, cwd=top):
        updated = run("git", "merge", "--ff-only", source, cwd=path)
        if updated.returncode:
            raise repo.Refused("The local and published story differ. Reconcile them before you assign it.",
                               "forge next")
    text = (path / rel).read_text(encoding="utf-8")
    if part:
        assignments = {tid: developer(row) for tid, row in rows(sections(text)).items()}
        assignments[part] = login
        text = plan_records._with_developers(text, assignments, True)
    elif re.search(r"^Owner:", text, re.M):
        text = re.sub(r"^Owner:[^\n]*", f"Owner: {login}", text, count=1, flags=re.M)
    else:
        # Keep assignment metadata out of the approval's What changes and Done when sections.
        heading = re.search(r"^## For the builders[ \t]*$", text, re.M)
        at = heading.end() if heading else text.index("\n")
        text = text[:at] + f"\nOwner: {login}" + text[at:]
    (path / rel).write_bytes(text.encode("utf-8"))
    repo.commit_state(f"Assign the {'part' if part else 'story'} to {login}", rel, top=path)
    pushed = run("git", "push", "-q", "--set-upstream", "origin", branch, cwd=path)
    if pushed.returncode:
        raise repo.Refused("The assignment is local. The push failed: " + pushed.stderr.strip(),
                           f"git -C {str(path)!r} push origin {branch}")
    print(f"Assigned the {'part' if part else 'story'} to {login} and published it.")


# --- forge task start ------------------------------------------------------------------


def start(args: argparse.Namespace) -> None:
    item = args.item
    match = repo.ITEM.fullmatch(item)
    if not match or not match["task"]:
        refuse(REFUSALS["bad_task"], item=item)
    key, task = match["key"], match["task"]
    from forge import board, dependency_time, design, merge_records, owner_touches, story
    main = main_ref()
    top, doc_rel, story_branch = repo.root(), f"plans/{key}.md", f"story/{key}"
    published = plan_records.plan_ref(top, key)
    old_pin = published != main and repo._older(repo._pin(show(published, "forge.toml") or ""),
                                                 repo._pin(show(main, "forge.toml") or ""))
    update_plan = published != main and (old_pin or (show(published, doc_rel) is not None and
            run("git", "diff", "--name-only", "-z", published, main).stdout == doc_rel + "\0"))
    # Preview the automatic update without creating a branch, checkout or commit.
    preview = None
    folder = _story().stories_here(top).get(key)
    if update_plan and (folder is None or not git("status", "--porcelain", cwd=folder)):
        merged = run("git", "merge-tree", "--write-tree", published, main)
        if merged.returncode == 0:
            preview = merged.stdout.splitlines()[0]
    notes_rel = f"plans/{key}.read.md"
    # Published builder assignments stay current even after the first part lands.
    state_rel = repo.state_path(key)
    source = preview or plan_records.plan_ref(top, key)
    text = show(source, doc_rel)
    if text is None:
        refuse(REFUSALS["no_doc"], key=key, default=repo.default_branch())
    if preview is None:
        text = _story()._plan(top, key)
    try:
        parsed = plan_records.parse(text, repo.root(), key=key)
    except ValueError as exc:
        refuse(plan_records.STORY_REFUSALS["bad_doc"], doc=doc_rel, problem=exc)
    design_folder = design.check(top, text, source, required=False)
    notes = show(source, notes_rel)
    if read_notes.rounds(notes, show(source, state_rel)):
        checkout = _story().stories_here(repo.root()).get(key)
        if checkout and source == story_branch:  # edits not committed yet count too
            story.check_read(key, checkout)
        digest = run("git", "hash-object", "--stdin", cwd=top, input=text).stdout.strip()
        read_notes.gate(key, doc_rel, notes or "", digest, text)
    spec = next((row for row in parsed["tasks"] if row["id"] == task), None)
    if spec is None:
        refuse(REFUSALS["no_task"], key=key, task=task)
    record = json.loads(show(source, repo.state_path(key)) or "{}")
    if record.get("status") == "dropped":
        refuse(REFUSALS["dropped"], key=key)
    approval = record.get("approval") or {}
    approved = approval.get("hash")
    if not approved:
        refuse(REFUSALS["not_approved"], key=key)
    if approved != approval_hash(text):
        refuse(REFUSALS["changed"], key=key)

    branch = f"task/{key}-{task}"
    started = _started(main)
    if item in started or _merged(main, item):
        ref = f"origin/{branch}" if show(f"origin/{branch}", repo.state_path(item)) else "--all"
        name = starters(top, ref).get(repo.state_path(item))
        state = plan_records.json_of(show(branch, repo.state_path(item)) or
                              show(f"origin/{branch}", repo.state_path(item)))
        command = "land" if item in started and state.get("status") == "started" else "work"
        refuse(REFUSALS["started"], item=item, branch=branch, command=command,
               person=f" by {name}" if name else "")
    waiting = [dep for dep in waits_for(item, spec["after"]) if not _merged(main, dep)]
    scope = spec["scope"]
    stacked, refusal = can_start(item, waiting, scope, started, main, top)
    blockers = waits_for(item, waiting, scope, started)
    events = board._event_history(top)[1]
    changes = dependency_time.before_start(top, item, spec["after"], blockers, (stacked, refusal),
                                           approval, main, events, record=True)
    if refusal:
        raise refusal
    tool = getattr(args, "tool", None)
    if tool:
        check_tool(top, item, tool, ref=stacked or start_base(main, key, spec), allow_native=False)

    if (published != main and not git("branch", "--list", story_branch)
            and show(f"origin/{story_branch}", doc_rel) is not None):
        git("branch", "--track", story_branch, f"origin/{story_branch}")
    behind = _story().plan_behind(top, key, main) if published != main else ""
    if update_plan:
        folder = _story().stories_here(top).get(key)
        if folder is None:
            folder = _folder(f"story-{key}")
            git("worktree", "add", "-q", str(folder), story_branch)
        retry = f"forge task start {item}"
        if old_pin:
            if not run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=folder).returncode:
                raise repo.Refused(f"Resolve the merge conflicts, if any, in {folder}, then commit the merge.", retry)
            if git("status", "--porcelain", cwd=folder):
                raise repo.Refused(f"Commit or stash the changes in {folder} before updating its Forge release.", retry)
        if (not git("status", "--porcelain", cwd=folder) and
                run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=folder).returncode):
            if published != story_branch:
                git("merge", "-q", "--ff-only", published, cwd=folder)
            merged = merge_records.update_story(folder, main)
            if not merged.returncode:
                reason = "updated its Forge release" if old_pin else "only the story doc differs"
                print(f"Merged {main} into {story_branch}; {reason}.")
                behind = ""
            elif old_pin:
                if git("diff", "--name-only", "--diff-filter=U", cwd=folder):
                    raise repo.Refused(f"Resolve the merge conflicts, if any, in {folder}, then commit the merge.", retry)
                raise repo.Refused(f"Could not update {story_branch}'s Forge release: {merged.stderr.strip()}",
                                   f"git -C {repo.quote(str(folder))} status; fix the reported problem "
                                   f"and finish the merge, then {retry}")
            elif not run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=folder).returncode:
                git("merge", "--abort", cwd=folder)
    if behind:
        sys.exit(behind)  # the same one line forge next prints
    source = plan_records.plan_ref(top, key)

    assigned = developer(spec) or owner(text)
    if assigned and not (login := github_login(top, warn=False)):
        raise repo.Refused(f"{item} is assigned to {assigned}, and Forge could not read your GitHub login.",
                           f"gh auth login, then forge task start {item}")
    if assigned and assigned.casefold() != login.casefold():
        raise repo.Refused(f"{item} is assigned to {assigned}, not {login}.", f"forge assign {item} {login}")
    base = stacked or start_base(main, key, spec)
    carry = (source, [rel for rel in (doc_rel, notes_rel, state_rel, design_folder) if rel and show(source, rel) is not None]
             ) if source != base else None
    state = owner_touches.begin({"tool": tool} if tool else {})
    state["steps"] = list(dependency_time.steps([*events.get(item, []), *changes], "pre_start"))
    if stacked:
        state.update(stacked_on=blockers[0], base=git("rev-parse", stacked))
    path = _new_checkout(item, branch, f"{key}-{task}", base, state, f"Start {item}", carry)
    dependency_time.dependents(top, item, parsed["tasks"], approval, main, started, events)
    on = f" on top of {blockers[0]}" if stacked else ""
    print(f"Started {item}{on} on {branch} in {path}")
    print("Keep this part to about 400 changed lines outside tests and docs; close only warns when it is larger.")
    print(_task_next(item, path))


def can_start(item: str, waiting: list[str], scope: list[str], started: dict[str, list[str]],
              main: str, top: Path, *, for_timing: bool = False) -> tuple[str | None, repo.Refused | None]:
    """The shared waiting-part admission rule, returning its base or refusal."""
    try:
        key = item.split("/", 1)[0]
        waiting = [dep for dep in waiting if not _merged(main, dep, top)]
        blockers = waits_for(item, waiting, scope, started)
        if len(blockers) > 1 and any(part.split("/", 1)[0] != key for part in blockers):
            raise repo.Refused(f"{item} has open blockers: {', '.join(blockers)}. "
                               "Parts of another story must merge first.", "forge next")
        stacked = stack_base(item, blockers, main, top) if for_timing or not os.environ.get("FORGE_RUNNER") else None
        if waiting and not stacked:
            refuse(REFUSALS["waiting"], item=item, deps=", ".join(waiting))
        for other, theirs in started.items():
            if stacked and other == blockers[0]:
                continue
            shared = [path for path in scope if any(_overlap(path, their) for their in theirs)]
            if shared:
                refuse(REFUSALS["overlap"], item=item, paths=", ".join(shared), other=other)
        return stacked, None
    except repo.Refused as error:
        shared = []
        for other, theirs in started.items():
            if other == item:
                continue
            for a in scope:
                for b in theirs:
                    if _overlap(a, b):
                        left, right = (re.split(r"[*?[]", path, maxsplit=1)[0] for path in (a, b))
                        shared.append(a if not left else b if not right else max((left, right), key=len))
        if shared:
            problem, _, next_step = str(error).partition("\nNext: ")
            error = repo.Refused(f"{problem}\nScope overlap: {', '.join(dict.fromkeys(shared))}.",
                                 next_step, error.code, error.entry)
        return None, error


def _merge_commit(main: str, item: str, top: Path | None = None) -> str:
    """The default branch commit that brought this item's state, however it was merged."""
    return git("log", "--first-parent", "--diff-filter=A", "-1", "--format=%H", main,
               "--", repo.state_path(item), cwd=top)


def forge_merged(main: str, item: str, top: Path | None = None) -> str:
    """The default branch commit where Forge merged this item, or an empty string."""
    commit = _merge_commit(main, item, top)
    if commit and f"Forge-merged: {item}" in git("show", "-s", "--format=%B", commit, cwd=top).splitlines():
        return commit
    return ""


def stack_base(item: str, blockers: list[str], main: str, top: Path | None = None) -> str | None:
    """The single reviewed remote base for a new part; refuse before any start mutation."""
    from forge import dependency_time

    top = top or repo.root()
    if not blockers or not all(dependency_time.allows_stack(top, item, base) for base in blockers):
        return None
    if len(blockers) != 1:
        refuse(REFUSALS["two_bases"], item=item, deps=", ".join(blockers))
    base = blockers[0]
    ref = "origin/task/" + base.replace("/", "-")
    state = json.loads(show(ref, repo.state_path(base), top) or "{}")
    if not state or state.get("branch") != ref.removeprefix("origin/"):
        local = ref.removeprefix("origin/")
        local_state = json.loads(show(local, repo.state_path(base), top) or "{}")
        if local_state.get("branch") == local:
            refuse(REFUSALS["base_local"], item=item, base=base)
        refuse(REFUSALS["base_not_started"], item=item, base=base)
    if below := state.get("stacked_on"):
        # A merge with GitHub's button has no trailer; the base containing that commit is the proof.
        merged = _merge_commit(main, below, top)
        if not merged:
            refuse(REFUSALS["base_stacked"], item=item, base=base, below=below)
        if run("git", "merge-base", "--is-ancestor", merged, ref, cwd=top).returncode:
            refuse(REFUSALS["base_behind"], item=item, base=base, below=below,
                   default=main.removeprefix("origin/"))
    if repo._pin(show(ref, "forge.toml", top) or "") != repo._pin(show(main, "forge.toml", top) or ""):
        refuse(REFUSALS["base_older"], item=item, base=base)
    from forge import review
    from forge.prcheck import _on_branch
    result = state.get("review") or {}
    if (result.get("status") != "clean" or not _on_branch(top, str(result.get("commit", "")), ref)
            or review.blocking(result)
            or result.get("changed") != review.fingerprint(ref, base, top, state, main)):
        refuse(REFUSALS["base_not_built"], item=item, base=base)
    return ref


def start_base(main: str, key: str, row: dict[str, Any], history: dict[str, Any] | None = None,
               top: Path | None = None) -> str:
    """Branch from the default once it has the story plan or the required work from another story."""
    if (any("/" in dep for dep in cell_list(row.get("After", "")))
            or any(not dep.startswith(f"{key}/") for dep in row.get("after", []))
            or (history["docs"].get(f"{main}:plans/{key}.md") is not None if history is not None
                else show(main, f"plans/{key}.md") is not None)):
        return main
    from forge import story
    return plan_records.plan_ref(top or repo.root(), key, history)


def _dropped(key: str, top: Path | None, history: dict[str, Any] | None) -> bool:
    """A dropped story's unmerged parts hold no files."""
    from forge import story

    top = top or repo.root()
    return plan_records.state_of(top, key, plan_records.plan_ref(top, key, history), history).get("status") == "dropped"


def part_removed(top: Path, item: str, history: dict[str, Any] | None = None) -> bool:
    """A current story plan exists and no longer lists this part."""
    from forge import work_queue

    key, part = item.split("/", 1)
    plan = work_queue.read_plan(top, key, history)[0]
    return bool(plan) and part not in rows(sections(plan))


def _started(main: str, top: Path | None = None,
             history: dict[str, Any] | None = None) -> dict[str, list[str]]:
    """Every story's active, unmerged parts, each with its Scope."""
    from forge import machine

    return {item: scope for item, scope in machine.started_parts(top or repo.root(), main, history).items()
            if scope is not None}


def waits_for(part: str, after: list[str], scope: list[str] | None = None,
              busy: dict[str, list[str]] | None = None) -> list[str]:
    """Published prerequisites and started parts whose scopes block the part KEY/TASK; a part
    never waits for itself."""
    blockers = [item for item, owned in (busy or {}).items()
                if any(_overlap(a, b) for a in (scope or []) for b in owned)]
    return [item for item in dict.fromkeys(after + blockers) if item != part]


def _patch_changes(patch: str) -> list[tuple[set[str], set[str]]]:
    """Added and removed content per hunk, with paths so equal lines stay separate."""
    changes = []
    for block in re.split(r"(?m)^diff --git ", patch)[1:]:
        path, _, body = block.partition("\n")
        if re.search(r"(?m)^GIT binary patch$", body):
            index = re.search(r"(?m)^index [0-9a-f]+\.\.([0-9a-f]+)", body)
            changes.append(({path + "\n" + index[1]}, set()))
        for hunk in re.split(r"(?m)^@@[^\n]*\n", body)[1:]:
            added = {path + "\n" + line for line in hunk.splitlines() if line.startswith("+")}
            removed = {path + "\n" + line for line in hunk.splitlines() if line.startswith("-")}
            if added or removed:
                changes.append((added, removed))
    return changes


def check_foreign_work(top: Path, item: str, main: str, base: str) -> None:
    """Compare open tasks' patches, but refuse only changes left in this task's net diff."""
    if "/" not in item:
        return
    from forge import review

    paths = [".", *(f":(exclude,glob){path}**" for path in review.BOOKKEEPING)]
    net = set().union(*(added | removed for added, removed in _patch_changes(
        git("diff", "--binary", "--full-index", "--no-renames", "-U0", base, "HEAD", "--", *paths, cwd=top))))
    if not net:
        return

    def patches(*refs: str) -> dict[str, str]:
        diff = git("log", "--format=commit %H", "--no-merges", "-p", "--binary", "--no-renames",
                   *refs, "--", *paths, cwd=top)
        result = run("git", "patch-id", "--stable", input=diff, cwd=top)
        result.check_returncode()
        return dict(line.split() for line in result.stdout.splitlines())

    ours = patches("HEAD", "--not", base, main)
    foreign = []
    for other in _started(main, top):
        if other == item:
            continue
        branch = f"task/{other.replace('/', '-')}"
        refs = git("for-each-ref", "--format=%(refname)", f"refs/heads/{branch}",
                   f"refs/remotes/origin/{branch}", cwd=top).splitlines()
        for ref in refs:
            start = git("log", "--reverse", "--format=%H", "--diff-filter=A", ref,
                        "--", repo.state_path(other), cwd=top).splitlines()[0]
            shared = ours.keys() & patches(ref, "--not", start, base, main).keys()
            if any(any((added or removed) <= net for added, removed in _patch_changes(
                    git("show", "--format=", "--binary", "--full-index", "--no-renames", "-U0",
                        ours[patch], "--", *paths, cwd=top))) for patch in shared):
                foreign.append(other)
                break
    if foreign:
        raise repo.Refused(f"{item} includes unmerged commits from {', '.join(foreign)}. "
                           "Remove or revert those changes before close.", f"forge work {item}")


# --- forge fix start / forge fix allow-large -------------------------------------------


def _one_line(text: str) -> bool:
    return bool(text.strip()) and "\n" not in text.strip()


def fix_start(args: argparse.Namespace) -> None:
    from forge import design, escapes, owner_choices, owner_touches, story

    if not (_one_line(args.why) and _one_line(args.done)):
        refuse(REFUSALS["fix_lines"])
    why, done = args.why.strip(), args.done.strip()
    if args.slug is not None and not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", args.slug):
        refuse(REFUSALS["bad_slug"], slug=args.slug)
    slug = args.slug or re.sub(r"[^a-z0-9]+", "-", why.lower()).strip("-")[:40].strip("-") or "fix"
    problem = re.sub(r"[^a-z0-9]+", "-", why.lower()).strip("-")
    if any(re.fullmatch(r"find-the-problem-to-solve(?:-\d+)?", value) for value in (problem, slug)):
        refuse(REFUSALS["fix_placeholder"])
    top = repo.root()
    main = main_ref() if getattr(args, "parent", None) else repo.start_base(top)
    taken = {ref.split("/fix/", 1)[1] for ref in git(
        "for-each-ref", "--format=%(refname)", "refs/heads/fix/", "refs/remotes/origin/fix/",
        "refs/tags/forge-start/fix/").splitlines()}
    name, n = slug, 1
    while name in taken or _merged(main, name):
        n += 1
        name = f"{slug}-{n}"
    base, parent = main, None
    if branch := getattr(args, "parent", None):
        where = _story().worktrees(top).get(branch)
        if where is None or (parent := branch_item(branch, where)) is None:
            raise repo.Refused(f"No local Forge work folder for parent {branch}.",
                               "git worktree list, then retry with a Forge work branch")
        require_active(parent[0], where)
        base = f"refs/heads/{branch}"
    prototype = show(base, "forge.toml", top) is not None and repo.is_prototype(
        top, repo.default_config(top, base), (base,))
    fix_kind = args.kind
    if prototype and fix_kind is None:
        refuse(REFUSALS["fix_kind"])
    if prototype and fix_kind == "ui":
        design.require_prototype(top, base)
    regression = escapes.resolve_regression(
        top, main, getattr(args, "regression_of", None), getattr(args, "escape_kind", None),
        current_item=name,
    )
    state = owner_touches.begin({"kind": "fix", "why": why, "done_when": done, "base": git("rev-parse", base),
                                 "fix_kind": fix_kind or "mechanical", "fix_kind_explicit": fix_kind is not None})
    if getattr(args, "split_fix", False):
        state["split_fix"] = True
    if regression:
        state["regression"] = regression
    if parent:
        state["stacked_on"] = parent[0]
    if tool := getattr(args, "tool", None):
        check_tool(top, name, tool, ref=base, allow_native=False)
        state["tool"] = tool
    if prototype:
        state["allow_large"] = "Prototype before sign-off"
    owner_choices.size_choice(top, name, state, getattr(args, "files", []))
    path = _new_checkout(name, f"fix/{name}", f"fix-{name}", base, state, f"Start the fix: {why}")
    print(f"Started fix {name} on fix/{name} in {path}")
    if stop := state.get("stop"):
        print(f'Ask the owner: {stop["question"]} Record the choice with forge fix allow-large "<reason>".')
        print(f'Next: cd {repo.quote(str(path))} && forge fix allow-large "<reason>"')
        return
    if name != slug:
        print(f"Fix name {slug} is already taken; using {name}.")
    print(f"Next: forge {getattr(args, 'next', 'land')} {name}")


def allow_large(args: argparse.Namespace) -> None:
    if not _one_line(args.reason):
        refuse(REFUSALS["no_reason"])
    top = repo.root()
    branch = repo.current_branch(top)
    found = branch_item(branch, top) if branch.startswith(("fix/", "forge/", "task/")) else None
    if found is None:
        refuse(REFUSALS["not_fix"], branch=branch or "A detached HEAD")
    name, state = found
    from forge import board, close, owner_choices, owner_touches
    if os.environ.get("FORGE_WORKER") or ("/" in name and any(
            run.get("kind") in ("work", "worker") for run in board.active_runs(top, name))):
        refuse(REFUSALS["worker_allow"])
    state["allow_large"] = args.reason.strip()
    size_stop = state.get("stop") or {}
    if size_stop.get("predicted_files"):
        repo.record_event(top, name, "owner wait end", wait_id=state["stop"].get("wait_id"))
        del state["stop"]
    answered = owner_choices.answer_command(top, name, state, "forge fix allow-large")
    if size_stop.get("predicted_files") and not answered:
        owner_touches.capture(top, name, state, f"fix-size:{name}:{size_stop.get('wait_id') or 'legacy'}")
    kind, limit = ("story part", "line limit") if "/" in name else ("fix", "fix limit")
    repo.commit_state(f"Allow the {kind} past the {limit}: {state['allow_large']}",
                      repo.write_state(name, state, top), top=top)
    _stop_records.lift(top, name, keep_stop=True)
    if answered:
        close.share_wait(top, name, state)
    print(f"{kind.capitalize()} {name} may now go over the {limit}.")
    if answered and unbuilt_fix(name, state, top):
        print(f"Next: forge work {name}")


def require_fix_changes(item: str, state: dict, top: Path, files: list[str],
                        decisions: set[str]) -> None:
    """Close and land cannot publish an interrupted fix's bookkeeping as its result."""
    from forge import land_repair
    if state.get("kind") != "fix" or decisions or any(path and not land_repair.fix_record(path) for path in files):
        return
    untracked = repo.git("ls-files", "--others", "--exclude-standard", cwd=top)
    detail = f"\nUntracked files in the worktree: {untracked}" if untracked else ""
    from forge.close_remote import fix_change_sources
    default = f"origin/{repo.default_branch(top)}"
    sources = fix_change_sources(top, state, default, land_repair.fix_record)
    if sources:
        empty = "After merging the default branch, this fix has no change left. "
        if not any(repo.run("git", "--literal-pathspecs", "diff", "--quiet", commit, default,
                            "--", path, cwd=top).returncode for path, commit in sources.items()):
            raise repo.Refused(empty + f"Forge verified its changes on the default branch.{detail}",
                               f'forge fix drop {item} --because "<why>"')
        refuse(REFUSALS["empty_fix_unverified"], detail=detail, item=item)
    refuse(REFUSALS["records_only_fix"], detail=detail, item=item)


def amend(args: argparse.Namespace) -> None:
    from forge import close, escapes, owner_choices, owner_touches
    has_done = args.done is not None or args.append is not None
    has_reg = (getattr(args, "regression_of", None) is not None
               or getattr(args, "escape_kind", None) is not None)
    if (args.done is not None and args.append is not None) or (not has_done and not has_reg):
        refuse(REFUSALS["amend_choice"], fix=args.item)
    text = args.done if args.done is not None else args.append
    if (has_done and not _one_line(text)) or not _one_line(args.because):
        refuse(REFUSALS["amend_lines"], fix=args.item)
    require_active(args.item, allow_size=True)
    top = pick_up(args.item, [f"fix/{args.item}", f"forge/{args.item}"], allow_size=True)
    if top is None:
        repo.refuse(close.REFUSALS["not_started"], item=args.item)
    state = repo.read_state(args.item, top) or {}
    base = escapes.default_ref(top) if has_reg else ""
    if has_reg and _merged(base, args.item, top):
        raise repo.Refused(f"Fix {args.item} is already merged. Start a new fix instead.",
                           'forge fix start "<why>" --done "<done when>"')
    regression = escapes.resolve_regression(
        top, base, getattr(args, "regression_of", None), getattr(args, "escape_kind", None),
        current_item=args.item, existing=state.get("regression"), fix=args.item,
    ) if has_reg else None
    entry: dict[str, Any] = {"because": args.because.strip(), "at": repo.now()}
    rulings: list[str] = []
    if has_done:
        old = state.get("done_when", "")
        new = text.strip() if args.done is not None else f"{old} {text.strip()}"
        print(f"Old Done-when:\n{old}\nNew Done-when:\n{new}", flush=True)
        entry["done_when"] = old
        state["done_when"] = new
        rulings.append(f'Ruling: Done-when changed from "{old}" to '
                       f'"{new}" because {args.because.strip()}; judge the new text.')
    if regression is not None:
        if "regression" in state:
            entry["regression"] = state["regression"]
        state["regression"] = regression
        rulings.append(f'Ruling: Linked regression of {regression["origin"]} '
                       f'({regression["kind"]}) because {args.because.strip()}.')
    state.setdefault("amendments", []).append(entry)
    answered = False
    if has_done:
        size_stop = state.get("stop") or {}
        if size_stop.get("predicted_files"):
            repo.record_event(top, args.item, "owner wait end", wait_id=state["stop"].get("wait_id"))
            del state["stop"]  # The first plan checks the narrower result's files again.
        answered = owner_choices.answer_command(top, args.item, state, "forge fix amend")
        if size_stop.get("predicted_files") and not answered:
            owner_touches.capture(top, args.item, state,
                                  f"fix-size:{args.item}:{size_stop.get('wait_id') or 'legacy'}")
    subject = "Change the fix's done-when" if has_done else f"Link regression on fix {args.item}"
    repo.commit_state(f"{subject}\n\n" + "\n".join(rulings),
                      repo.write_state(args.item, state, top), top=top)
    if has_done:
        _stop_records.lift(top, args.item, keep_stop=True)
        if answered:
            close.share_wait(top, args.item, state)
        print(f"Fix {args.item} is now done when: {state['done_when']}")
    if regression is not None:
        print(f"Fix {args.item} is linked as a {regression['kind']} regression of "
              f"{regression['origin']} ({regression['commit'][:12]}).")
    for line in escapes.amend_next(top, args.item, state, unbuilt=unbuilt_fix(args.item, state, top)):
        print(line)


def require_active(item: str, top: Path | None = None, *, allow_size: bool = False,
                   allow_stopped: bool = False) -> None:
    """Check that the item can resume from its checkout."""
    from forge import nextstep, owner_choices, story

    location = top or repo.root()
    if "/" in item:
        key, part = item.split("/", 1)
        git("fetch", "-q", "origin", cwd=top)  # a clone that has not fetched the drop must still refuse
        if _dropped(key, top, None):
            refuse(REFUSALS["dropped"], key=key)
        if part_removed(location, item) and not _merged(plan_records.landed_ref(location), item, location):
            refuse(REFUSALS["no_task"], key=key, task=part)
    if not allow_stopped and _stop_records.stopped(location, item):
        raise repo.Refused(f"{item} was stopped; forge land {item} continues it.", f"forge land {item}")
    location = next((path for branch, path in _story().worktrees(location).items()
                     if branch == f"fix/{item}"), location)
    state = repo.read_state(item, location) or {}
    if not allow_size:
        owner_choices.require_size(location, state)
    if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", item):
        top = top or repo.root()
        for branch in (f"fix/{item}", f"forge/{item}"):
            if nextstep.remote_state(top, item, branch).get("status") == "dropped":
                raise repo.Refused(f"Fix {item} is dropped.", f"forge fix drop {item} --undo")


def worktree_files(path: Path) -> list[str]:
    """Local files that finished-work cleanup must preserve, including ignored data."""
    from forge import githooks

    status = run("git", "status", "--porcelain", "-z", "--no-renames", "--ignored=matching",
                 "--untracked-files=all", cwd=path)
    status.check_returncode()
    generated = {file for file, text in githooks.shims(path, repo.config(path)).items()
                 if not file.is_symlink() and file.is_file() and file.read_text(encoding="utf-8") == text}
    return [entry[3:] for entry in status.stdout.split("\0") if entry and not (
        entry[3:] == "uv.lock" and entry[:2] not in ("??", "!!") or
        entry[:2] == "??" and path / entry[3:] in generated or
        entry[:2] == "!!" and entry.endswith("/") and Path(entry[3:]).name in repo.CACHES)]


def _removable(path: Path, ref: str, head: str) -> bool:
    return (not (path / ".gitmodules").exists()
            and repo.git("rev-parse", "--symbolic-full-name", "HEAD", cwd=path) == ref
            and repo.git("show-ref", "--hash", "--verify", "HEAD", cwd=path) == head
            and not worktree_files(path))


def _remove_finished(main: Path, path: Path, ref: str, head: str, report, *,
                     restore_lock: bool):
    import contextlib
    import tempfile
    from forge.workflows import githooks, run_records, sync

    if not restore_lock and repo.git("status", "--porcelain", "--", "uv.lock", cwd=path):
        return None
    scratch = Path(tempfile.mkdtemp(prefix=".forge-tidy-", dir=path.parent))
    moved = scratch / "worktree"
    try:
        done = repo.run("git", "worktree", "move", str(path), str(moved), cwd=main)
        if done.returncode: return done
        if run_records._checkout_in_use(moved) or not _removable(moved, ref, head): return None
        if restore_lock:
            if repo.run("git", "diff", "--cached", "--quiet", "--", "uv.lock", cwd=moved).returncode:
                return None  # Tests do not stage their lockfile changes.
            if repo.run("git", "diff", "--quiet", "--", "uv.lock", cwd=moved).returncode == 1:
                repo.git("checkout", "--", "uv.lock", cwd=moved)
        untracked = {moved / name for name in repo.git(
            "ls-files", "--others", "--exclude-standard", "-z", cwd=moved).split("\0")}
        for shim, expected in githooks.shims(moved, repo.config(moved)).items():
            if shim in untracked and not shim.is_symlink() and sync.read(shim) == expected:
                shim.unlink()
        if not _removable(moved, ref, head): return None
        return repo.run("git", "-c", "status.showUntrackedFiles=all", "worktree", "remove", str(moved), cwd=main)
    finally:
        if moved.exists():
            restored = repo.run("git", "worktree", "move", str(moved), str(path), cwd=main)
            if restored.returncode and report is not None:
                report(f"Forge kept the worktree at {moved}: {run_records._last(restored)}",
                       f"git worktree move {repo.quote(str(moved))} {repo.quote(str(path))}")
        with contextlib.suppress(OSError):
            scratch.rmdir()  # Never delete files if Git could not move the worktree back.


def _restore_settings(item: str, top: Path, state: dict[str, Any]) -> None:
    from forge.workflows import run_records

    if run_records._git_status(top, "--", "forge.toml") and not settings_allowed(item, top, state):
        merging = repo.merge_open(top)
        source, name = ("MERGE_HEAD", "the incoming merge") if merging else ("HEAD", "this branch")
        repo.git("restore", f"--source={source}", "--staged", "--worktree", "--", "forge.toml", cwd=top)
        print(f"Restored uncommitted forge.toml changes from {name}; settings change in their own fix.",
              flush=True)


def fix_drop(args: argparse.Namespace) -> None:
    from forge import antigravity, close, story

    item = args.item
    command = f'forge fix drop {item} --undo' if args.undo else f'forge fix drop {item} --because "<reason>"'
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", item):
        raise repo.Refused("Give the name of a fix to drop or restore.", "forge next")
    if bool(args.undo) == bool(args.because) or (args.because is not None and not _one_line(args.because)):
        raise repo.Refused("Give one reason with --because, or use --undo to restore the fix.", command)
    top = repo.root()
    main = main_ref()
    branch, rel = f"fix/{item}", repo.state_path(item)
    remote = f"origin/{branch}"
    trees = _story().worktrees(top)
    path = trees.get(branch)
    local = show(branch, rel, top)
    published = show(remote, rel, top)
    state = json.loads((local if local else published) or "{}")
    if not state or state.get("branch") != branch or state.get("kind") != "fix":
        raise repo.Refused(f"Fix {item} has not started.", "forge next")
    if path and (dirty := git("status", "--porcelain", "--untracked-files=all", cwd=path)):
        # The drop commit will replace an unstaged rewrite of this record.
        expected = (json.dumps(repo.without_size_stop(state), indent=2, sort_keys=True) + "\n").encode()
        if (args.undo or state.get("status") == "dropped" or dirty != f"M {rel}"
                or git("diff", "--summary", "--", rel, cwd=path) or (path / rel).read_bytes() != expected):
            raise repo.Refused(f"Fix {item} has uncommitted changes. Commit or set them aside first.", command)
    root = _lane_state.main_checkout(top)
    held = any(entry.get("item") == item and entry.get("repo_root") == root.as_posix()
               for entry in _lane_state.entries())
    lock = _item_file(top, item, ".lock", "Build")
    if held or lock.exists() and _alive(_json(lock)) is not False:
        raise repo.Refused(f"A Forge run on this machine holds fix {item}. Wait for it to finish.", command)
    prs = json.loads(close._gh(top, "pr", "list", "--head", branch, "--state", "all",
                             "--json", "number,state"))
    if _merged(main, item, top) or any(pr.get("state") == "MERGED" for pr in prs):
        raise repo.Refused(f"Fix {item} is already merged. Start a new fix instead.",
                           'forge fix start "<why>" --done "<done when>"')
    if not args.undo:
        dependents = set()
        refs = git("for-each-ref", "--format=%(refname)", "refs/heads/fix/",
                   "refs/remotes/origin/fix/", cwd=top).splitlines()
        for ref in refs:
            name = ref.split("/fix/", 1)[1]
            # The published record wins over a stale local checkout after another machine drops it.
            text = show(f"origin/fix/{name}", repo.state_path(name), top) or show(ref, repo.state_path(name), top)
            other = json.loads(text or "{}")
            if (other.get("stacked_on") == item and other.get("status") != "dropped"
                    and not _merged(main, name, top)):
                dependents.add(name)
        if dependents:
            raise repo.Refused(f"Open fixes stacked on {item}: {', '.join(sorted(dependents))}. "
                               "Drop or finish them first.", "forge next")
    # Reconcile before writing the record; fast-forward only, so local work is never overwritten.
    if published and local and run("git", "merge-base", "--is-ancestor", remote, branch, cwd=top).returncode:
        if run("git", "merge-base", "--is-ancestor", branch, remote, cwd=top).returncode:
            raise repo.Refused(f"Local and remote work for {item} differ. Reconcile the branch first.", command)
    if args.undo and (json.loads(published or local or "{}").get("status") != "dropped"):
        raise repo.Refused(f"Fix {item} is not dropped.", "forge next")
    if path is None:
        path = _folder(f"fix-{item}")
        if local:
            git("worktree", "add", "-q", str(path), branch, cwd=top)
        else:
            git("worktree", "add", "-q", "-b", branch, str(path), remote, cwd=top)
    if published:
        git("merge", "--ff-only", "--no-overwrite-ignore", remote, cwd=path)
    state = repo.read_state(item, path) or {}
    if args.undo:
        dropped = state["drop"]
        if number := dropped.get("pull_request"):
            if any(pr.get("number") == number and pr.get("state") == "CLOSED" for pr in prs):
                close._gh(path, "pr", "reopen", str(number))
        previous = dropped["status"]
        state["status"] = "waiting for checks" if previous == "ready" else previous
        dropped["restored_at"] = repo.now()
        repo.add_step(state, "restore")
        repo.commit_state(f"Restore the fix: {state['why']}", repo.write_state(item, state, path), top=path)
        git("push", "-q", "--set-upstream", "origin", branch, cwd=path)
        print(f"Restored fix {item} in {path}.")
        next_command = "close" if previous in ("ready", "waiting for checks", "reviewing") else "work"
        print(f"Next: forge {next_command} {item}")
    else:
        git("push", "-q", "--set-upstream", "origin", branch, cwd=path)
        pr = next((pr for pr in prs if pr.get("state") == "OPEN"), None)
        if state.get("status") != "dropped":
            state["drop"] = {"because": args.because.strip(), "by": git("var", "GIT_AUTHOR_IDENT", cwd=path),
                             "at": repo.now(), "status": state.get("status", "started")}
            if pr:
                state["drop"]["pull_request"] = pr["number"]
            state["status"] = "dropped"
            repo.add_step(state, "drop")
            repo.commit_state(f"Drop the fix: {state['why']}", repo.write_state(item, state, path), top=path)
            git("push", "-q", "origin", branch, cwd=path)
        if pr:
            close._gh(path, "pr", "close", str(pr["number"]), "--comment", state["drop"]["because"])
        antigravity.clean_item(top, item, path)
        kept = worktree_files(path)
        print(f"Dropped fix {item}. Its remote branch keeps the work.")
        if kept:
            print(f"Kept the worktree at {path} with local files: {', '.join(kept[:3])}")
        elif path.resolve() == root:
            print("Kept the main checkout. Its fix is still dropped.")
        else:
            git("worktree", "remove", "--force", str(path), cwd=root)
            git("branch", "-d", branch, cwd=root)
    (repo.forge_dir(top if top.exists() else root) / "prs-cache.json").unlink(missing_ok=True)


COMMANDS = [
    {"words": "assign", "run": "assign", "changes_state": True,
     "help": "Give a story or part to a developer by GitHub username",
     "args": [(('item',), {}), (('login',), {})], "position": 95,
     "listing": '| `forge assign <KEY or KEY/TASK> <login>` | Gives a story or part to a developer and publishes the plan |'},
    {"words": "task start", "run": "start", "changes_state": True,
     "help": "Start a task in its own branch and worktree",
     "args": [(('item',), {"metavar": "KEY/TASK"}),
              (("--tool",), {"choices": ["claude", "codex", "antigravity"], "metavar": "FAMILY",
                             "help": "build this item with this tool, now and in later rounds"})],
     "position": 100,
     "listing": "| `forge task start <KEY>/<TASK>` | Starts a task in its own branch and worktree; `--tool <family>` chooses its builder |"},
    {"words": "fix start", "run": "fix_start", "changes_state": True,
     "help": "Start a fix from the freshly fetched default branch or a named parent",
     "args": [(('why',), {}), (('--done',), {"required": True, "metavar": "DONE_WHEN"}),
              (('--kind',), {"choices": ["ui", "backend", "mechanical"],
                             "help": "the worker kind; required for prototype fixes"}),
              (('--slug',), {"metavar": "NAME", "help": "the fix's name, instead of one cut from the why"}),
              (('--parent',), {"metavar": "BRANCH", "help": "start from this local Forge work branch"}),
              (("--tool",), {"choices": ["claude", "codex", "antigravity"], "metavar": "FAMILY",
                             "help": "build this item with this tool, now and in later rounds"}),
              (("--regression-of",), {"metavar": "ORIGIN",
                                      "help": "merged item, pull request, or commit this fix repairs"}),
              (("--escape-kind",), {"choices": ["fix-forward", "revert", "release-failure"],
                                    "help": "confirmed escape kind (defaults to fix-forward with --regression-of)"})],
     "position": 110,
     "listing": '| `forge fix start "<why>" --done "<done when>"` | Starts a fix from the freshly fetched remote default branch. `--parent <branch>` uses a local Forge work branch, `--slug <name>` names the fix, `--tool <family>` chooses its builder, and `--regression-of <origin>` (`--escape-kind`) links a confirmed regression |'},
    {"words": "fix drop", "run": "fix_drop", "changes_state": True,
     "help": "Drop a fix with a reason, or restore it with --undo",
     "args": [(("item",), {"metavar": "FIX"}), (("--because",), {"metavar": "REASON"}),
              (("--undo",), {"action": "store_true"})], "position": 115,
     "listing": '| `forge fix drop <fix> --because "<reason>"` / `--undo` | Drops a fix with your reason, or brings it back, keeping its remote branch |'},
    {"words": "fix allow-large", "run": "allow_large", "changes_state": True,
     "help": "Record the human's permission for this fix to go over the fix limit",
     "args": [(('reason',), {})], "position": 120,
     "listing": '| `forge fix allow-large "<reason>"` | Records the human\'s permission for a fix to go over the fix limit |'},
    {"words": "fix amend", "run": "amend", "changes_state": True,
     "help": "Show the old and new Done-when, then replace it with --done or add text with --append",
     "args": [(('item',), {"metavar": "FIX"}), (('--done',), {"metavar": "DONE_WHEN"}),
              (('--append',), {"metavar": "TEXT"}),
              (('--because',), {"required": True, "metavar": "WHY"}),
              (('--regression-of',), {"metavar": "ORIGIN",
                                      "help": "merged item, pull request, or commit this fix repairs"}),
              (('--escape-kind',), {"choices": ["fix-forward", "revert", "release-failure"],
                                    "help": "confirmed escape kind (defaults to fix-forward or keeps existing kind)"})], "position": 125,
     "listing": '| `forge fix amend <fix> --done "<done when>" --because "<why>"` | Shows the old and new Done-when before it writes, or links a confirmed regression with `--regression-of <origin>` (`--escape-kind`). Use --append "<text>" instead of --done to add text. The old text and reason stay in its record |'},
]

GROUP_HELP = {
    "task": "Start a task",
    "fix": "Start a fix, let it go over the fix limit, or change its done-when",
}


def warn_fix_kind(top: Path, state: dict[str, Any], base: str) -> None:
    kind = state.get("fix_kind")
    if not kind:
        return
    files = repo.git("diff", "--name-only", "-z", "--no-renames", f"{base}...HEAD",
                     "--", ".", *[path.replace(":(glob)", ":(exclude,glob)")
                                    for path in repo.TEST_PATHS],
                     ":(exclude,glob)**/__tests__/**", ":(exclude,glob)**/spec/**", cwd=top).split("\0")
    # This is advice: paths can suggest a mismatch, but cannot decide what a change does.
    code = [Path(path) for path in files if path and not path.startswith(
        (".factory/", "plans/", "docs/"))]
    ui = any(path.suffix in {".html", ".css", ".scss", ".jsx", ".tsx", ".vue", ".svelte"}
             or set(path.parts) & {"web", "frontend", "components", "screens", "pages"}
             for path in code)
    backend = any(path.suffix in {".py", ".ts", ".js", ".go", ".rs", ".java", ".rb"}
                  for path in code)
    if (kind == "backend" and ui or kind == "ui" and backend and not ui
            or kind == "mechanical" and (ui or backend)):
        print("Warning: The changed files do not match this fix's worker kind "
              f"({kind}). Check the kind before the next round.")
