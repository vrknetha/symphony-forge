from __future__ import annotations

import argparse
import json
import os
import re
import tomllib
from pathlib import Path
from forge import board_facts, checks, close, codex, github, githooks, prcheck, repo, review, story, task, time_records

COMMANDS = [{
    "words": "merge", "run": "merge", "changes_state": False,
    "help": "Merge a ready item when this repo allows it",
    "args": [(('item',), {}), (('--outcome',), {"help": "outcome for a story's last task; defaults to its title"})], "position": 160,
    "listing": "| `forge merge <item>` | Merges a ready item when the default branch allows agent merges; the story's last task records it done (`--outcome <sentence>` overrides its title) |\n"
               "| `forge merge enable` | Run by the repo owner in their own terminal: opens the change that lets the agent merge ready pull requests, for the owner to merge |",
}]
ENABLE = "let-the-agent-merge"

REFUSALS = {
    "red_default": ("The full run {run} failed. Hold this task.",
                    "merge the repair fix that forge next shows. Forge starts the full suite on the default branch "
                    "after that fix merges, and this task continues when the suite passes."),
    "disabled": ("forge merge is disabled by merge = \"human\" in the default branch's forge.toml.",
                 "the repo owner runs forge merge enable in their own terminal"),
    "owner_only": ("Only the repo owner switches on agent merges, on {default}, from a terminal outside Claude Code or Codex.", "the repo owner runs forge merge enable on {default} in a terminal outside Claude Code or Codex"),
    "enabled": ("The default branch's forge.toml already lets the agent merge.", "forge next"),
    "taken": ("The fix let-the-agent-merge holds other work, so Forge left it alone.", "finish or remove that fix, then forge merge enable"),
    "owner_merges": ("{item} changes the merge setting in forge.toml, so only the repo owner merges its pull request.", "the repo owner merges its pull request, then forge next"),
    "not_ready": ("Forge has no clean ready record for {item}.", "forge close {item}"),
    "changed": ("The pull request's head changed since Forge recorded {item} ready.", "forge close {item}"),
    "retest_failed": ("The combined change failed its tests.\n{tests}", "forge work {item}"),
    "train_moved": ("{default} no longer holds what the merge train tested, so {item} did not merge.",
                    "forge land {item}"),
    "dirty_retest": ("The worktree has uncommitted changes:\n{files}",
                     "commit or set aside these changes, then forge merge {item}"),
    "base_moved": ("The default branch moved five times after the retest. Run forge merge again.",
                   "forge merge {item}"),
    "pr": ("Forge needs an open pull request for {item} targeting {default} from {branch}.",
           "open or correct its pull request, then forge close {item}"),
    "draft": ("The pull request for {item} is a draft, so GitHub cannot merge it.",
              "mark the pull request ready for review, then forge merge {item}"),
    "merge_failed": ("GitHub did not merge the pull request for {item}: {reason}.", "check the pull request, then forge merge {item}"),
    "pending": ("GitHub has not finished merging the pull request for {item}.", "check the pull request, then forge merge {item}"),
    "stacked": ("{item} builds on {base}, which hasn't merged yet.", "forge merge {base}"),
    "retarget": ("Forge could not point {other}'s pull request at {default}, so it kept {item}'s branch.",
                 "check that pull request, then forge merge {item}"),
    "remote_branch": ("Forge could not delete the remote branch for {item}.",
                      "check the branch on GitHub, then forge merge {item}"),
}
def merge(args: argparse.Namespace, *, refreshed: bool = False) -> int:
    github.wait_for_reset = True  # Merge intentionally skips the shared release-pin check.
    top, item = repo.root(), args.item
    if item == "enable":
        return _enable(top)
    from forge import box_rounds
    box_rounds.require_recovered(top, item)
    if repo.merge_setting(top) != "agent":
        repo.refuse(REFUSALS["owner_merges" if item == ENABLE else "disabled"], item=item)
    worktree = close._worktree(item)
    # The task folder can vanish while checks run, including the caller's checkout.
    main_checkout = repo.forge_dir(top).parent.parent
    if top == worktree:
        os.chdir(main_checkout)
    top = main_checkout
    branch = repo.current_branch(worktree)
    default = repo.default_branch(top)
    repo.git("fetch", "-q", "origin", default, cwd=top)
    stacked_on = (repo.read_state(item, worktree) or {}).get("stacked_on")
    if stacked_on and not task._merged(f"origin/{default}", stacked_on, top):
        repo.refuse(REFUSALS["stacked"], item=item, base=stacked_on)
    path = repo.ready_path(item, top)
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        receipt = {}
    head = receipt.get("commit") if isinstance(receipt, dict) else None
    pr_fields = "number,state,baseRefName,headRefName,headRefOid,title,isDraft"
    shown = repo.run("gh", "pr", "view", branch, "--json", f"{pr_fields},body", cwd=top)
    if shown.returncode and shown.stderr.strip() == repo.REFUSALS["no_github"][0]:
        repo.refuse(repo.REFUSALS["no_github"])
    try:
        pr = json.loads(shown.stdout) if shown.returncode == 0 else {}
    except ValueError:
        pr = {}
    if (not isinstance(pr, dict) or pr.get("state") not in ("OPEN", "MERGED")
            or pr.get("baseRefName") != default or pr.get("headRefName") != branch):
        listed = repo.run("gh", "pr", "list", "--head", branch, "--base", default, "--state", "all",
                          "--json", f"{pr_fields},isCrossRepository,body", cwd=top)
        if listed.returncode and listed.stderr.strip() == repo.REFUSALS["no_github"][0]:
            repo.refuse(repo.REFUSALS["no_github"])
        try:
            candidates = json.loads(listed.stdout) if listed.returncode == 0 else []
        except ValueError:
            candidates = []
        found = (next((candidate for state in ("OPEN", "MERGED") for candidate in candidates
                       if isinstance(candidate, dict) and candidate.get("state") == state
                       and candidate.get("baseRefName") == default
                       and candidate.get("headRefName") == branch
                       and candidate.get("isCrossRepository") is False), None)
                 if isinstance(candidates, list) else None)
        if found is not None:
            pr = found
    local_ready = (isinstance(receipt, dict) and receipt.get("review") == "clean"
                   and isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40,64}", head))
    if not local_ready or (isinstance(pr, dict) and head != pr.get("headRefOid")):
        shared = time_records.from_body(pr.get("body") or "") if isinstance(pr, dict) else {}
        shared = shared.get("ready") or {}
        shared_head = shared.get("commit")
        if (shared.get("review") == "clean" and isinstance(shared_head, str)
                and re.fullmatch(r"[0-9a-f]{40,64}", shared_head) and shared_head == pr.get("headRefOid")):
            receipt = {name: shared[name] for name in ("commit", "review", "base") if name in shared}
            head = shared_head
        elif not local_ready:
            repo.refuse(REFUSALS["not_ready"], item=item)
    if (not isinstance(pr, dict) or pr.get("state") not in ("OPEN", "MERGED")
            or pr.get("baseRefName") != default or pr.get("headRefName") != branch
            or not isinstance(pr.get("number"), int) or not isinstance(pr.get("title"), str)):
        repo.refuse(REFUSALS["pr"], item=item, default=default, branch=branch)
    if pr.get("state") == "OPEN" and pr.get("isDraft") is not False:
        repo.refuse(REFUSALS["draft"], item=item)
    if pr.get("headRefOid") != head:
        repo.refuse(REFUSALS["changed"], item=item)
    if pr["state"] == "OPEN":
        base = repo.git("merge-base", head, f"origin/{default}", cwd=top)
        before = story.show(top, base, "forge.toml")
        after = story.show(top, head, "forge.toml")
        before_merge = repo._config_text(before)["merge"] if before is not None else "human"
        after_merge = repo._config_text(after)["merge"] if after is not None else "human"
        if before_merge != after_merge:
            repo.refuse(REFUSALS["owner_merges"], item=item)
        if repo.git("rev-parse", branch, cwd=top) != head:
            repo.refuse(REFUSALS["changed"], item=item)
        # A retry may already contain main. Its saved head still owns the CI wait.
        config = repo._sample_settings(worktree, repo._config_text(after or ""), head)
        item_files = set(repo.git("diff", "--name-only", "--no-renames", "-z", base, head,
                                  cwd=top).split("\0")) - {""}
        moves = 0
        combined_tested = False
        train = getattr(args, "train", None)  # the default branch's tree that a merge train tested for this head
        while True:
            checked_default = repo.git("rev-parse", f"origin/{default}", cwd=top)
            retested = checked_default != base and not train
            overlap = False
            ci_tests = False
            if retested:
                default_files = set(repo.git("diff", "--name-only", "--no-renames", "-z", base,
                                             checked_default, cwd=top).split("\0")) - {""}
                overlap = bool(item_files & default_files)
            requires_update = False
            was_ci = repo.test_place(config) == "ci"
            if retested and not overlap and was_ci:
                from forge.land import _up_to_date_rule
                requires_update = _up_to_date_rule(top, default) is not False
            if retested and (not combined_tested or overlap or requires_update):
                if not worktree.exists():
                    # A hand-deleted checkout may still be registered with Git.
                    repo.run("git", "worktree", "remove", str(worktree), cwd=top)
                    repo.git("worktree", "add", "-q", str(worktree), branch, cwd=top)
                status = repo.run("git", "status", "--porcelain", "-z", "--no-renames",
                                  "--untracked-files=all", cwd=worktree)
                status.check_returncode()
                changes = status.stdout.split("\0")
                if any(changes):
                    repo.refuse(REFUSALS["dirty_retest"], item=item,
                                files="\n".join(f"- {entry[3:]}" for entry in changes if entry))
                close._merge_default(worktree, item, branch, default,
                                     {**pr, "mergeStateStatus": "BEHIND"}, repo.config(worktree),
                                     publish=False)
                merged_base = repo.git("merge-base", "HEAD", f"origin/{default}", cwd=worktree)
                if merged_base != checked_default:
                    incoming = set(repo.git("diff", "--name-only", "--no-renames", "-z",
                                             base, merged_base, cwd=top).split("\0"))
                    overlap = bool(item_files & incoming)
                    checked_default = merged_base
                # A replay may replace the original commits when their parent merged.
                requires_update = requires_update or repo.run(
                    "git", "merge-base", "--is-ancestor", head, "HEAD", cwd=worktree).returncode != 0
                if not overlap and not requires_update:
                    # Compare against the plain Git merge so the item's guide edits
                    # do not count as repairs made during the merge.
                    trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages",
                                     head, checked_default, cwd=worktree)
                    if trial.returncode not in (0, 1):
                        trial.check_returncode()
                    overlap = trial.returncode == 1 or bool(repo.git(
                        "diff", "--name-only", trial.stdout.strip(), "HEAD", "--",
                        ".claude/skills", ".codex/skills", cwd=worktree))
                base = checked_default
                previous_checks = config["checks"]
                config = repo.config(worktree)
                ci_tests = repo.test_place(config) == "ci" and any(
                    check != "forge-pr-check" for check in config["checks"])
                # The old head cannot prove newly required CI checks.
                if ci_tests and (not was_ci or config["checks"] != previous_checks):
                    requires_update = True
                if not ci_tests or overlap or requires_update:
                    print(f"{default} moved; Forge will merge it into this branch and run the related tests.",
                          flush=True)
                if ci_tests and (overlap or requires_update):
                    print("Pull request CI runs the combined change's tests.",
                          flush=True)
                elif not ci_tests:
                    command = (config["fast_test"] or config["test"]).replace("{base}", head)
                    failed, tested = review.test_run(worktree, command, head, always=True)
                    print(tested, flush=True)
                    if failed:
                        repo.refuse(REFUSALS["retest_failed"], item=item,
                                    tests=tested.rsplit("Failed tests:\n", 1)[-1])
                combined_tested = True
                if overlap or requires_update:
                    head = repo.git("rev-parse", "HEAD", cwd=worktree)
                    state = story.json_of(story.show(worktree, head, repo.state_path(item)))
                    state["review"].update(
                        changed=review.fingerprint(head, item, worktree, state, base),
                        branch_diff=review.fingerprint(head, item, worktree, state, base, branch_diff=True))
                    close._save(worktree, item, state, "Keep the review on the combined change")
                    head = repo.git("rev-parse", "HEAD", cwd=worktree)
                    checks.push_after_checks(worktree, branch)
                    receipt["commit"] = head
                    _save_ready(path, receipt)
                else:
                    # Keep GitHub's already checked head.
                    repo.git("reset", "--keep", head, cwd=worktree)
            try:
                if (checks.required(worktree if worktree.exists() else top, default, head) is not None or
                        config["test_place"] == "ci" and (not retested or overlap or requires_update
                                                         or ci_tests)):
                    checks.wait(top, item, head, config["checks"],
                                branch=branch, progress=getattr(args, "wait_for_progress", False),
                                slot=getattr(args, "check_slot", None), command="merge", home=worktree)
            except repo.Refused as error:
                if error.entry is not checks.REFUSALS["conflict"] or refreshed:
                    raise
                print("GitHub reports a clash. Forge will run close again, then retry the merge.", flush=True)
                close.close(argparse.Namespace(item=item, dismiss=None, because=None,
                            retry_review=True,
                            wait_for_progress=getattr(args, "wait_for_progress", False),
                            check_slot=getattr(args, "check_slot", None),
                            land_rounds=getattr(args, "land_rounds", None),
                            pin_before=["close", item] if not hasattr(args, "land_rounds") else None))
                return merge(args, refreshed=True)
            completion = ["--body-file", "-"]
            item_state = story.json_of(story.show(top, head, repo.state_path(item)))
            body = close._refresh_record(top, item, item_state, pr)
            if "/" in item:
                key, tid = item.split("/")
                state = story.json_of(story.show(top, head, repo.state_path(key)))
                landed = story.completed(top, key, f"origin/{default}")
                doc = story.show(top, head, f"plans/{key}.md") or ""
                tasks = story.parse(doc)["tasks"]
                if (state.get("status") != "done" and landed.get("status") != "done"
                        and any(row["id"] == tid for row in tasks)
                        and all(row["id"] == tid or story.merged_at(
                            top, f"origin/{default}", repo.state_path(f"{key}/{row['id']}")) for row in tasks)):
                    outcome = getattr(args, "outcome", None) or state.get("title") or doc.splitlines()[0].lstrip("# ")
                    body += "\n\nForge-story-done: " + json.dumps({"key": key, "outcome": outcome})
            body = close._bounded_body(body, suffix=f"\n\nForge-merged: {item}")
            repo.git("fetch", "-q", "origin", default, cwd=top)
            if repo.merge_setting(top) != "agent":
                repo.refuse(REFUSALS["owner_merges" if item == ENABLE else "disabled"], item=item)
            if nightly := red(top, item=item):
                repo.refuse(REFUSALS["red_default"], run=nightly)
            if train or repo.git("rev-parse", f"origin/{default}", cwd=top) == checked_default:
                break  # a train member never tests again: the check below decides
            if combined_tested:
                moves += 1
            if moves >= 5:
                repo.refuse(REFUSALS["base_moved"], item=item)
            base = checked_default
        if train and repo.git("rev-parse", f"origin/{default}^{{tree}}", cwd=top) != train:
            repo.refuse(REFUSALS["train_moved"], item=item, default=default)
        from forge import stops
        if "/" in item:
            task.require_active(item, top)
        elif stops.stopped(top, item):
            raise repo.Refused(f"{item} was stopped; forge land {item} continues it.", f"forge land {item}")
        done = repo.run("gh", "pr", "merge", str(pr["number"]), "--squash",
                        "--subject", pr["title"], *completion, "--match-head-commit", head, cwd=top, input=body)
        after = repo.run("gh", "pr", "view", str(pr["number"]), "--json", "state", "--jq", ".state", cwd=top)
        if after.returncode and after.stderr.strip() == repo.REFUSALS["no_github"][0]:
            repo.refuse(repo.REFUSALS["no_github"])
        merged = after.returncode == 0 and after.stdout.strip() == "MERGED"
        if not merged:
            if done.returncode:
                shown = repo.run("gh", "pr", "view", str(pr["number"]), "--json",
                                 "mergeStateStatus,headRefOid", cwd=top)
                try:
                    current = json.loads(shown.stdout) if shown.returncode == 0 else {}
                except ValueError:
                    current = {}
                if (not refreshed and isinstance(current, dict) and current.get("headRefOid") == head
                        and current.get("mergeStateStatus") in ("BEHIND", "DIRTY")):
                    repo.git("fetch", "-q", "origin", default, cwd=top)
                    if repo.run("git", "merge-base", "--is-ancestor", f"origin/{default}",
                                head, cwd=top).returncode == 1:
                        print(f"{default} moved; Forge is merging it into this branch, running "
                              "close again and retrying the merge.", flush=True)
                        close.close(argparse.Namespace(item=item, dismiss=None, because=None,
                                    retry_review=True,
                                    wait_for_progress=getattr(args, "wait_for_progress", False),
                                    check_slot=getattr(args, "check_slot", None),
                                    land_rounds=getattr(args, "land_rounds", None),
                                    pin_before=["close", item] if not hasattr(args, "land_rounds") else None))
                        return merge(args, refreshed=True)
            reason = (done.stderr or done.stdout or "GitHub gave no reason").strip().splitlines()[-1]
            repo.refuse(REFUSALS["merge_failed" if done.returncode else "pending"], item=item, reason=reason)
    local = (repo.read_state(item, worktree)
             or story.json_of(story.show(top, head, repo.state_path(item))))
    repo.record_event(top, item, "item finished", round=local.get("round"))
    if finished := close._pull_request(top, branch):
        if finished.get("state") == "MERGED" and finished.get("mergedAt"):
            close._refresh_record(top, item, local, finished)
    if "/" in item:
        children = repo.run("gh", "pr", "list", "--base", branch, "--state", "open",
                            "--limit", "1000", "--json", "number,headRefName", cwd=top)
        if children.returncode:
            if children.stderr.strip() == repo.REFUSALS["no_github"][0]:
                repo.refuse(repo.REFUSALS["no_github"])
            repo.refuse(REFUSALS["retarget"], other="a child", default=default, item=item)
        try:
            child_prs = json.loads(children.stdout)
        except ValueError:
            repo.refuse(REFUSALS["retarget"], other="a child", default=default, item=item)
        if not isinstance(child_prs, list):
            repo.refuse(REFUSALS["retarget"], other="a child", default=default, item=item)
        trees = story.worktrees(top)
        for child_pr in child_prs:
            head_branch = child_pr.get("headRefName") if isinstance(child_pr, dict) else None
            number = child_pr.get("number") if isinstance(child_pr, dict) else None
            other = head_branch if isinstance(head_branch, str) else "a child"
            if not isinstance(head_branch, str) or type(number) is not int:
                repo.refuse(REFUSALS["retarget"], other=other, default=default, item=item)
            found = task.branch_item(head_branch, trees[head_branch]) if head_branch in trees else None
            head_ref = f"refs/remotes/origin/{head_branch}"
            if not found and not repo.run("git", "show-ref", "--verify", head_ref, cwd=top).returncode:
                try:
                    found = prcheck._started(top, f"origin/{head_branch}", head_branch)
                except repo.Refused:
                    pass
            if found:
                other = found[0]
            retargeted = repo.run("gh", "pr", "edit", str(number), "--base", default, cwd=top)
            if retargeted.returncode:
                if retargeted.stderr.strip() == repo.REFUSALS["no_github"][0]:
                    repo.refuse(repo.REFUSALS["no_github"])
                repo.refuse(REFUSALS["retarget"], other=other, default=default, item=item)
            if found:
                print(f"Next: forge close {other}")
    pending = receipt.get("pending_archives")
    if pending is None:
        pending = sorted(_conversations(top, item))
        receipt["pending_archives"] = pending
        _save_ready(path, receipt)
    if not isinstance(pending, list) or not all(isinstance(thread, str) for thread in pending):
        repo.refuse(REFUSALS["not_ready"], item=item)
    failed_archives = []
    for thread in pending[:]:
        try:
            archived = codex.archive(top, item, "Fix", thread)
        except Exception:
            archived = False
        if not archived:
            failed_archives.append(thread)
            continue
        pending.remove(thread)
        _save_ready(path, receipt)
    remote_ref = f"refs/heads/{branch}"
    remote = repo.run("git", "ls-remote", "--heads", "origin", remote_ref, cwd=top)
    remote_head = remote.stdout.split()[0] if remote.stdout.strip() else None
    if remote.returncode or remote_head and (remote_head != head or repo.run(
            "git", "push", f"--force-with-lease={remote_ref}:{head}", "origin", "--delete", branch, cwd=top).returncode):
        repo.refuse(REFUSALS["remote_branch"], item=item)
    repo.git("fetch", "-q", "origin", default, cwd=top)
    ended_at = story.merged_at(top, f"origin/{default}", repo.state_path(item))
    print(time_records.merge_line(top, item, local,
                                  body if pr["state"] == "OPEN" else pr.get("body") or "", ended_at))
    from forge import land

    with land.worktree_cleanup(top, item, own_merge=True) as allowed:
        if allowed:
            _tidy_worktree(top, item, branch, worktree, head, path, receipt)
        else:
            receipt["tidied"] = True  # The normal finished-folder cleanup can try again.
            _save_ready(path, receipt)
            print(f"Merged {item}. Forge kept its worktree while another command uses it.")
    if failed_archives:
        print(f"Forge could not archive these Codex conversations for {item}: "
              f"{', '.join(failed_archives)}. Codex can archive them later.")
    return 0


def _tidy_worktree(top: Path, item: str, branch: str, worktree: Path, head: str,
                   path: Path, receipt: dict) -> None:
    if not worktree.exists():
        print(f"Merged {item}. Its worktree was already removed.")
        path.unlink(missing_ok=True)
        return
    status = repo.git("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all",
                      cwd=worktree).split("\0")
    untracked = {worktree / entry[3:] for entry in status if entry.startswith("?? ")}
    generated = {path for path, text in githooks.shims(worktree, repo.config(worktree)).items()
                 if path in untracked and not path.is_symlink() and path.read_text(encoding="utf-8") == text}
    kept = [name for name in task.worktree_files(worktree) if worktree / name not in generated]
    dirty = bool(kept)
    advanced = repo.git("rev-parse", branch, cwd=worktree) != head
    if advanced:
        print(f"Merged {item}. Its worktree at {worktree} has local commits outside the merged pull request, so Forge left it and its local branch in place.")
    elif dirty:
        print(f"Merged {item}. Its worktree at {worktree} has uncommitted local files, so Forge left it "
              f"and its local branch in place: {', '.join(kept[:3])}")
    else:
        for shim in generated:
            shim.unlink()
        # The pull request is merged, so a failed removal is only cleanup. Git may already have
        # dropped the worktree's registration, which forge doctor needs, so the human deletes it.
        if repo.run("git", "worktree", "remove", str(worktree), cwd=top).returncode:
            dirty = True
            print(f"Merged {item}. Forge could not fully remove its worktree at {worktree}; close any "
                  f"program using that folder, then delete the folder {worktree}.")
        else:
            if repo.run("git", "show-ref", "--verify", f"refs/heads/{branch}", cwd=top).returncode == 0:
                repo.git("branch", "-D", branch, cwd=top)
            print(f"Merged {item} and removed its worktree and local branch.")
    if dirty or advanced:
        receipt["tidied"] = True
        _save_ready(path, receipt)
    else:
        path.unlink(missing_ok=True)


def _enable(top: Path) -> int:
    """Open, or continue after an interruption, the fix that sets merge = "agent", and close it."""
    default = repo.default_branch(top)
    if (any(os.environ.get(name) for name in ("CLAUDECODE", "CODEX_THREAD_ID", "ANTIGRAVITY_CONVERSATION_ID"))
            or "FORGE_WORKER" in os.environ or "FORGE_RUNNER" in os.environ
            or repo.current_branch(top) != default):
        repo.refuse(REFUSALS["owner_only"], default=default)
    if repo.default_config(top)["merge"] == "agent":
        repo.refuse(REFUSALS["enabled"])
    branch, ref, rel = f"fix/{ENABLE}", f"origin/{default}", repo.state_path(ENABLE)
    path = story.worktrees(top).get(branch) or task._new_checkout(
        ENABLE, branch, f"fix-{ENABLE}", ref, {"kind": "fix", "why": close.WHY, "done_when": close.DONE},
        f"Start the fix: {close.WHY}")
    base = repo.git("merge-base", "HEAD", ref, cwd=path)
    files = set(repo.git("diff", "--name-only", base, cwd=path).splitlines())
    files.update(repo.git("diff", "--cached", "--name-only", base, cwd=path).splitlines())
    state = repo.read_state(ENABLE, path) or {}
    settings = _other_settings(repo.git("show", f"{base}:forge.toml", cwd=path))
    if (files - {rel, "forge.toml"} or (state.get("why"), state.get("done_when")) != (close.WHY, close.DONE)
            or _other_settings((path / "forge.toml").read_bytes().decode("utf-8")) != settings
            or _other_settings(repo.git("show", ":forge.toml", cwd=path)) != settings):
        repo.refuse(REFUSALS["taken"])
    remote_ref = f"refs/heads/{branch}"
    remote_tip = None
    if repo.git("ls-remote", "--heads", "origin", remote_ref, cwd=path):
        repo.git("fetch", "-q", "origin", remote_ref, cwd=path)
        remote_tip = repo.git("rev-parse", "FETCH_HEAD", cwd=path)
        remote_base = repo.git("merge-base", remote_tip, ref, cwd=path)
        history = f"{remote_base}..{remote_tip}"
        remote_state = story.json_of(story.show(path, remote_tip, rel))
        remote_files = repo.git("log", "-m", "--format=", "--name-only", history,
                                "--", ".", f":!{rel}", ":!forge.toml", cwd=path)
        remote_settings = _other_settings(repo.git("show", f"{remote_base}:forge.toml", cwd=path))
        if (remote_files or (remote_state.get("why"), remote_state.get("done_when"),
                             remote_state.get("kind"), remote_state.get("branch")) !=
                (close.WHY, close.DONE, "fix", branch) or any(
                    _other_settings(repo.git("show", f"{revision}:forge.toml", cwd=path)) != remote_settings
                    for revision in repo.git("rev-list", history, cwd=path).splitlines())):
            repo.refuse(REFUSALS["taken"])
    if base != repo.git("rev-parse", ref, cwd=path):
        # Save an interrupted edit before reset --keep, which refuses to overwrite local work.
        repo.commit_state('Set merge = "agent" in forge.toml', rel, "forge.toml", top=path)
        repo.git("reset", "--keep", ref, cwd=path)
        repo.write_state(ENABLE, {**state, "base": repo.git("rev-parse", ref, cwd=path)}, path)
    text = re.sub(r"""\A(?:(.*?^[ \t]*(?:merge|"merge"|'merge')[ \t]*=[ \t]*)(?:"[^"\n]*"|'[^'\n]*'|[^\s#]*)|((?:\#[^\n]*\n)*))""",
                  lambda m: m[1] + '"agent"' if m[1] else m[2] + 'merge = "agent"' + ("\r\n" if "\r\n" in m.string else "\n"),
                  (path / "forge.toml").read_bytes().decode("utf-8"), count=1, flags=re.S | re.M)  # bytes keep line endings
    if repo._config_text(text)["merge"] != "agent":  # pyright: ignore[reportPrivateUsage]
        repo.refuse(repo.REFUSALS["bad_config"], problem='Forge could not set merge = "agent" in it, so it left it alone')
    (path / "forge.toml").write_bytes(text.encode("utf-8"))
    repo.commit_state('Set merge = "agent" in forge.toml', rel, "forge.toml", top=path)
    if remote_tip and repo.run("git", "merge-base", "--is-ancestor", remote_tip, "HEAD", cwd=path).returncode:
        repo.git("push", f"--force-with-lease={remote_ref}:{remote_tip}", "origin", branch, cwd=path)
    close.close(argparse.Namespace(item=ENABLE, dismiss=None, because=None))
    print("Next: merge its pull request to switch on agent merges.")
    return 0


def _other_settings(text: str) -> dict:
    try:
        return {key: value for key, value in tomllib.loads(text).items() if key != "merge"}
    except tomllib.TOMLDecodeError as exc:
        repo.refuse(repo.REFUSALS["bad_config"], problem=exc)


def _save_ready(path: Path, receipt: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = path.with_suffix(".tmp")
    saved.write_text(json.dumps(receipt) + "\n", encoding="utf-8")
    os.replace(saved, path)


def red(top: Path, *, item: str = "") -> str:
    """Name the failed newest finished full run; fixes remain free to repair it."""
    if item and "/" not in item:
        return ""
    default = repo.default_branch(top)
    config = repo._config_text(story.show(top, f"origin/{default}", "forge.toml") or "")
    workflow = config.get("full_suite_workflow")
    if not workflow and repo.test_place(config) != "ci":
        return ""
    endpoint = f"repos/{{owner}}/{{repo}}/actions/workflows/{workflow or 'forge.yml'}/runs"
    runs = []
    for event in ("schedule", "workflow_dispatch"):
        done = repo.run("gh", "api", endpoint, "--method", "GET", "--raw-field", f"event={event}",
                        "--raw-field", f"branch={default}", "--raw-field", "per_page=20", cwd=top, timeout=60)
        try:
            found = json.loads(done.stdout)["workflow_runs"]
            if done.returncode or not isinstance(found, list) or any(not isinstance(run, dict) for run in found):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            repo.refuse(checks.REFUSALS["not_green"], item=item,
                        reason="GitHub did not answer: " + (done.stderr.strip() or done.stdout.strip()
                                                           or "no readable answer").rstrip("."))
        runs.extend(found)
    runs.sort(key=lambda run: run.get("created_at", ""), reverse=True)
    for run in runs:
        try:
            if (run := board_facts.finished_full_run(top, run, strict=True)) is None:
                continue
        except ValueError as error:  # an unreadable earlier attempt must not let an older run decide
            repo.refuse(checks.REFUSALS["not_green"], item=item,
                        reason=f"GitHub did not answer: {str(error).rstrip('.')}")
        if run.get("conclusion") != "failure":
            return ""
        name = run.get("display_title") or run.get("name") or "Full test suite"
        return name + (f" ({run['html_url']})" if run.get("html_url") else "")
    return ""


def _conversations(top: Path, item: str) -> set[str]:
    base = repo.forge_dir(top) / "threads" / ("task" if "/" in item else "fix") / item
    found = {saved} if isinstance(saved := codex.record(top, item).get("conversation"), str) else set()
    try:
        for line in base.with_suffix(".log").read_text(encoding="utf-8").splitlines():
            thread = json.loads(line).get("conversation")
            if isinstance(thread, str):
                found.add(thread)
    except (OSError, ValueError):
        pass
    return found
