"""forge close: close a task or fix by the close rule.

Bring the default and remote branches in. Publish early for CI screenshots when available.
Wait for the checks on the final pushed head.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Literal

from forge.workflows.close_remote import blocked_in_ci, gh as _gh, push_ready as _push_ready, reconcile, replay_backup_ref, replay_baseline, replay_lease, save_replay, squash_replay
from forge.pr_block import bounded_body as _bounded_body
from forge import __version__, app_baseline, ask_tool, autoreview, codex, db_boundaries, dependency_time, design, githooks, init, migration_warnings, owner_choices, pr_block, proof as done_when_proof, read_notes, repo, review, review_cause, review_skip, score, spotted, stops, story, sync, task, time_records
from forge.workflows import checks, merge_review, merge_timings

SWITCH_WORKER = {"claude": "codex", "codex": "claude", "antigravity": "claude"}
REFUSALS = {
    "not_started": ("Forge has not started {item} in any worktree of this repo.", "forge next"),
    "no_checks": ("forge.toml runs change tests in CI but names no checks.",
                  'name the checks in forge.toml or set test_place = "local"'),
    "publish": ("GitHub refused to update this pull request, so this command stopped.\n{problem}",
                "{action}, then retry this command"),
    "conflict": ("Merging {default} into {branch} conflicts in {files}.",
                 "forge work {item} to merge the default branch and continue this work, then forge close {item}"),
    "merge_failed": ("Merging {default} into {branch} failed; the merge was aborted: {problem}",
                     "forge close {item}"),
    "replay_conflict": ("Replaying this fix's own commits onto {default} conflicts in {files}.",
                        "forge work {item} to merge the default branch and continue this work, then forge close {item}"),
    "replay_remote": ("The remote branch has commits this checkout does not have, so Forge left it alone.",
                      "fetch and reconcile {branch}, then forge close {item}"),
    "base_merged_by_hand": ("{item} builds on {base}, which was merged on GitHub outside Forge, so its pull request still targets {base}'s branch.",
                            "gh pr edit {number} --base {default}, then forge close {item}"),
    "blocked": ("The review left serious findings open: {findings}.",
                'forge work {item}, or forge close {item} --dismiss <n> --because '
                '"<file:line> <reason>"'),
    "hotspot": ("Review round {round} of {item} reached the round limit with open findings, so Forge stopped. {question}",
                'forge close {item} --resolve <{choices}> --reason "<human\'s choice>"'),
    "bad_choice": ("Record the human's choice only on a stopped review loop, with a non-empty "
                   "--reason and no finding dismissals.",
                   'forge close {item} --resolve <{choices}> --reason "<human\'s choice>"'),
    "stuck": ("The worker can't get past the same problem, so Forge stopped sending it back. "
              "Ask the human:\n{question}",
              'forge close {item} --resolve <{choices}> --reason "<human\'s choice>"'),
    "chosen": ("The owner's choice is recorded; the worker's next round follows it.", "forge work {item}"),
    "unsynced": ("This {kind} changes Forge's version, but {files} {verb} what forge sync writes "
                 "for it.", "{sync_cmd} in {path}, commit what it wrote, then forge close {item}"),
    "unsynced_forge": ("This {kind} pins Forge {pinned}, but Forge {installed} is running close, "
                       "so it can't tell whether the {kind}'s files are what {pinned} writes.",
                       "uv tool install symphony-forge=={package_version}, "
                       "then forge close {item}"),
    "tests_failed": ("`{command}` failed on this machine; the "
                     "next worker round gets its output.", "forge work {item}"),
    "question": ("The worker is waiting for an answer:\n{question}",
                 'forge work {item} --note "<answer>"'),
    "merge_switch": ("The merge switch must change only forge.toml's top-level merge setting to agent; "
                     "it contains another change.",
                     "the repo owner removes the extra change, then forge close {item}"),
    "empty_branch": ("The branch holds no work.{detail}", "forge work {item}"),
}
REFUSALS.update(review_skip.REFUSALS)
# forge merge enable's fix is known by these; only the repo owner merges it.
WHY, DONE = "Let the agent merge this repo's ready pull requests.", 'The default branch\'s forge.toml sets merge = "agent".'


def close(args: argparse.Namespace) -> int:
    from forge.workflows import box_rounds, land
    if (tool := getattr(args, "tool", None)) and args.resolve != "switch":
        repo.refuse(REFUSALS["bad_choice"], item=args.item, choices="more|split|accept")
    with land.using_worktree(repo.root(), args.item):
        top = _worktree(args.item, tool=tool)
        with checks.track_close(top, args.item) as finish:
            box_rounds.clear_prepared(top, args.item, "review", f"forge close {args.item}")
            return checks.publish_on_exit(top, args.item, lambda: _close(args, top, finish))


def _close(args: argparse.Namespace, top: Path, finish: Callable[..., None]) -> int:
    from forge import backfill, nextstep
    from forge.workflows import land, records, review_retry, review_screens, routing
    from forge.workflows.merge import ENABLE

    item = args.item
    reviewer = getattr(args, "reviewer", None)
    state, cfg = repo.read_state(item, top) or {}, repo.config(top)
    skip = review_skip.requested(args, top, item, state)
    retried_history = (repo.forge_dir(top) / "backfill-pending").exists()
    if retried_history:
        backfill.run(top)
        state, cfg = repo.read_state(item, top) or {}, repo.config(top)
    merge_reviewer = ((state.get("review") or {}).get("family")
                      if getattr(args, "retry_review", False) else None)
    refreshed = migration_warnings.before_close(top)
    switch = (item == ENABLE and state.get("kind") == "fix" and
              (state.get("why"), state.get("done_when")) == (WHY, DONE))
    choice, reason = getattr(args, "resolve", None), getattr(args, "reason", None)
    continued = (os.environ.pop("FORGE_CLOSE_ACCEPTED", "") == "1" and choice == "accept"
                 and reason and (state.get("stop") or {}).get("choice") == choice
                 and state["stop"].get("reason") == reason.strip())
    if choice or reason is not None and not (skip or reviewer):
        if choice and not state.get("stop") and (branch := state.get("branch")):
            if (not repo.git("status", "--porcelain", cwd=top)
                    and repo.run("git", "fetch", "-q", "origin",
                                 f"+refs/heads/{branch}:refs/remotes/origin/{branch}", cwd=top).returncode == 0
                    and repo.run("git", "merge-base", "--is-ancestor", "HEAD", f"origin/{branch}", cwd=top).returncode == 0
                    and repo.run("git", "merge", "--ff-only", "-q", f"origin/{branch}", cwd=top).returncode == 0):
                state = repo.read_state(item, top) or state
        stuck = "question" in (state.get("stop") or {})
        if (not choice or not reason or not reason.strip() or
                not state.get("stop") or (state["stop"].get("choice") and not continued
                                          and state["stop"].get("by") != "default") or
                args.dismiss or args.because or choice == "split" and owner_choices.split_fix(state) or
                (choice in ("accept", "more") if stuck else choice in ("switch", "same", "narrow"))):
            repo.refuse(nextstep.resolve_refusal(item, state, top, stuck, choice), item=item, choices=owner_choices.review_choices(state, stuck=stuck))
        if not continued:
            resolve_token = ask_tool.verify_resolve(top, item, choice, kind="stuck" if stuck else "review", stop_at=state["stop"].get("at"), can_split=not owner_choices.split_fix(state), stop_tool=state["stop"].get("tool", ""), tool=getattr(args, "tool", "") or "", title=_title(top, item, state)[0])
            plan_updated, follow_up_task = False, ""
            if choice in ("narrow", "split") and "/" in item:
                result = state.get("review") or {}
                head = repo.resolve_commit(top, "HEAD")
                base = repo.resolve_commit(top, f"origin/{repo.default_branch(top)}")
                reviewed = result.get("branch_diff") == review.fingerprint(
                    head, item, top, state, base, branch_diff=True)
                plan_updated, follow_up_task = task.apply_review_choice(top, item, choice, reason.strip())
                # The owner's plan update does not require another code review. Keep any
                # earlier unreviewed work or product edits merged from the story stale.
                if reviewed and not repo.git("diff", "--name-only", head, "HEAD", "--", ".",
                                             *[f":(exclude){path}" for path in review.BOOKKEEPING],
                                             cwd=top):
                    review_cause.refresh_review(result, "HEAD", item, top, state, base)
            if choice == "switch":  # the next forge work runs this item on the other tool
                state["tool"] = getattr(args, "tool", None) or SWITCH_WORKER.get(state["stop"]["tool"], "claude")
            resolved = None
            if choice == "split" and (findings := score.open_findings(state.get("review") or {})):
                split_findings = [finding for finding in findings
                                  if finding.get("follow_up") != score.ROUND_LIMIT_FOLLOW_UP]
                if "/" in item:
                    if follow_up_task:
                        state["stop"]["follow_up_task"] = follow_up_task
                    for finding in split_findings:
                        finding.pop("required_done_when", None)
                        finding["follow_up"] = (f"Split into follow-up task {follow_up_task}"
                                                if follow_up_task else "Split into the follow-up task")
                elif split_findings:
                    details = "; ".join(f"{f['title']} ({f['file']}:{f['line']})" for f in split_findings)
                    follow_up = _start_follow_up(top, state, f"Review findings split from {item}: {details}",
                                                f"A review no longer finds: {details}")
                    state["stop"]["fixes"] = [follow_up]
                    for finding in split_findings:
                        finding.pop("required_done_when", None)
                        finding["follow_up"] = f"Split into follow-up fix {follow_up}"
                resolved = state["review"]
            if choice == "accept":
                resolved = result = state["review"]
                # Accept the current branch and plan. Changes after this choice need review.
                review_cause.refresh_review(result, "HEAD", item, top, state, f"origin/{repo.default_branch(top)}")
                dismissed = {d["finding"] for d in result["dismissals"]}
                result["dismissals"].extend(
                    {"finding": number, "because": f"Human accepted the remaining finding: {reason}",
                     "accepted": True}
                    for number, finding in enumerate(result["findings"], 1)
                    if number not in dismissed and not score.pending(finding)
                    and finding.get("follow_up") != score.ROUND_LIMIT_FOLLOW_UP)
            if resolved is not None:
                resolved["status"] = "clean"
                score.remember(_known(top, item, state, f"origin/{repo.default_branch(top)}", resolved),
                               resolved, sum(step["step"] == "review" for step in state.get("steps", [])), {})
                review.record_event(top, item, resolved, review.blocking(resolved))
            defaulted = state["stop"].get("by") == "default"
            # the next worker round hears the owner's choice, including one reversing the default
            state["stop"].update(by="owner", worker_round=state.get("round"))
            state["stop"].update(choice=choice, reason=reason.strip())
            state["status"] = "waiting for checks" if choice == "accept" else "fixing"
            from forge import owner_touches
            owner_touches.capture(top, item, state, f"review-choice:{item}:{state['stop'].get('wait_id') or state['stop'].get('at')}")
            _save(top, item, state, f"Record the human's review loop choice: {choice}")
            ask_tool.consume_resolve(top, resolve_token)
            if not defaulted:
                repo.record_event(top, item, "owner wait end", wait_id=state["stop"].get("wait_id"))
            if choice != "accept" and checks.push_after_checks(top, repo.current_branch(top), wait=False):
                finish()
                _refresh_record(top, item, state)
            if choice == "accept":
                print(f"Recorded the human's choice.\nNext: forge land {item}")
                return 0
        if choice in ("switch", "same", "more"):
            print(f"Recorded the human's choice.\nNext: forge work {item}")
            return 0
        if choice != "accept":
            print(f"Recorded the human's choice. {choice.capitalize()} the part as agreed.")
            if plan_updated:
                print("The worker gets the updated plan next round.")
            if choice == "split" and state["stop"].get("fixes"):
                print(f"Follow-up fix: {', '.join(state['stop']['fixes'])} owns the split findings.")
            elif choice == "split" and state["stop"].get("follow_up_task"):
                print(f"Follow-up task: {state['stop']['follow_up_task']} owns the split findings.")
            if "/" in item:
                print(f"Next: forge work {item}")
            else:
                print(f'Next: forge fix amend {item} --done "<done when>" --because "<why>"')
            return 0
    if not switch:
        check_stop(item, state, top)
    question = owner_choices.worker_question(top, item, branch_pr(top, state))
    branch_name = state.get("branch")
    if (branch_name and (question and state.get("worker_question") or stops.pending_failure(top, f"share-wait:{item}"))
            and repo.run("git", "rev-parse", f"origin/{branch_name}", cwd=top).stdout.strip()
            != repo.git("rev-parse", "HEAD", cwd=top)):
        share_wait(top, item, state, push=True)
    if question:
        repo.refuse(REFUSALS["question"], item=item, question=ask_tool.format_worker_question(question, target=item), choices=owner_choices.review_choices(state, stuck=True))
    if cfg["test_place"] == "ci" and not cfg["checks"]:
        repo.refuse(REFUSALS["no_checks"])
    branch, default = state["branch"], repo.default_branch(top)
    stacked_on = state.get("stacked_on") if "/" in item else ""
    pr = _pull_request(top, branch)
    adopting = state.get("kind") == "adopt"
    if pr and pr["state"] == "MERGED":
        if adopting:  # forge-pr-check can run now that the default branch has Forge, so require it
            init.protect(top, default, cfg["checks"])
        _attach(top, item, branch)
        finish()
        repo.record_event(top, item, "item finished")
        _refresh_record(top, item, state, pr)
        if not retried_history and backfill.upgrade_fix(top, item, state):
            backfill.run(top)
        return _merged(top, item)

    checks.required(top, default)
    if os.environ.get("FORGE_RUNNER") != "1":
        review_retry.close_config(top, routing.routed_reviews(top, cfg),
                                  state, item, reviewer, skip, merge_reviewer, check_installed=False, reviewer_reason=reason)
    repairs = bool(stacked_on and (state.get("review") or {}).get("commit") and
                   merge_review.repairs(top, state["review"]["commit"]))
    try:
        _merge_default(top, item, branch, default, pr, cfg, refreshed=refreshed, publish=False)
    except repo.Refused as error:
        from forge.workflows import land_repair
        worker_can_repair = land_repair.can_repair_conflict(top, item, default, error, args)
        if error.entry in (REFUSALS["conflict"], REFUSALS["replay_conflict"]) and not worker_can_repair:
            if not time_records.pending_merge_wait(top, item, (pr or {}).get("body") or "", reason="merge conflict"):
                repo.record_event(top, item, "owner wait start", reason="merge conflict")
            if blocked_in_ci(top, state):
                raise
            checks.push_after_checks(top, branch)
            finish("failed")
            if pr:  # keep its review block; only the shared time record changes
                _refresh_record(top, item, state, pr)
            else:
                _publish(top, item, state, branch, default, pr,
                         {"status": "reviewing", "findings": [], "dismissals": []}, ("", ""))
        raise
    reconcile(top, branch)
    state = repo.read_state(item, top) or state
    previous = state.get("review") or {}
    dismissals = review.dismissals(args.dismiss, args.because, item, previous)
    legacy_diff = None
    if (previous and "branch_diff" not in previous and previous.get("changed") ==
            review.fingerprint("HEAD", item, top, state, f"origin/{default}")):
        legacy_diff = review.fingerprint(previous["commit"], item, top, state,
                                         f"origin/{default}", branch_diff=True)
    stacked_waiting = bool(stacked_on and not task._merged(f"origin/{default}", stacked_on, top))
    released = stacked_on and not stacked_waiting and dependency_time.stacked_wait(
        top, item, stacked_on, state, f"origin/{default}", pr, blocked=False)
    review_ref, pr_target = f"origin/{default}", default
    if stacked_waiting:
        base = githooks.fix_base(top, state, review_ref, "HEAD")
        task.check_foreign_work(top, item, f"origin/{default}",
                                base if stacked_on.split("/")[0] == item.split("/")[0] else review_ref)
        repo.git("merge", "-q", "--no-edit", "-s", "ours", base, cwd=top)
        review_ref = f"forge-stack/{item.replace('/', '-')}"
        repo.git("update-ref", f"refs/remotes/{review_ref}", base, cwd=top)
        pr_target = f"task/{stacked_on.replace('/', '-')}"
    else:
        task.check_foreign_work(top, item, review_ref, review_ref)
    if pending := time_records.pending_merge_wait(top, item, (pr or {}).get("body") or "", reason="merge conflict"):
        repo.record_event(top, item, "owner wait end", wait_id=pending["id"])
        if cfg["test_place"] == "local":
            _refresh_record(top, item, state, pr)
    size_lines, size_files = time_records.change_size(top, review_ref)
    if "/" in item:
        key = item.split("/")[0]
        design.check(top, design.kept_plan(top, key), "HEAD", required=False)
        if size_lines > 400:
            print(f"Warning: This part changes {size_lines} lines outside tests and docs; aim for about 400.")
    task.check_settings_change(item, top, state, default)
    repo.resume_pin(top, cfg["version"], getattr(args, "land_rounds", None), accepted=choice == "accept",
                    before=getattr(args, "pin_before", None))
    cfg = review_retry.close_config(top, routing.routed_reviews(top, records.sample_data_off(top, item), backup=True),
                                    state, item, reviewer, skip, merge_reviewer, check_installed=False, reviewer_reason=reason)
    if reviewer and reviewer != state.get("reviewer"):
        state["reviewer"] = reviewer
        _save(top, item, state, "Save the reviewer for this item")
    local_tests = cfg["test_place"] == "local"
    if not local_tests and "tests" in state:
        state.pop("tests")
        _save(top, item, state, "Leave change tests to CI")
    if switch:
        base = repo.git("merge-base", "HEAD", f"origin/{default}", cwd=top)
        files = set(repo.git("diff", "--name-only", "--no-renames", f"origin/{default}...HEAD",
                             cwd=top).splitlines())
        if (files - {"forge.toml", repo.state_path(item)} or
                repo.git("diff", "--summary", f"origin/{default}...HEAD", "--", "forge.toml", cwd=top)):
            repo.refuse(REFUSALS["merge_switch"], item=item)
        settings = tomllib.loads(repo.git("show", "HEAD:forge.toml", cwd=top))
        original = tomllib.loads(repo.git("show", f"{base}:forge.toml", cwd=top))
        if (settings.pop("merge", None) != "agent" or
                settings != {key: value for key, value in original.items() if key != "merge"}):
            repo.refuse(REFUSALS["merge_switch"], item=item)
    for record in repo.git("diff", "--numstat", "-z", "--no-renames", "--diff-filter=A",
                           f"origin/{default}...HEAD", "--", "tests/", cwd=top).split("\0"):
        added, _, rest = record.partition("\t")
        _, _, path = rest.partition("\t")
        if added == "-" and path:
            print(f"Test fixture {path} is binary; replace it with plain text files.",
                  file=sys.stderr)
            return 1
    spotted.check(top, item)
    design.require_working_build(top, review_ref)
    head = repo.resolve_commit(top, "HEAD")
    base = repo.resolve_commit(top, review_ref)
    baseline = repo.git("merge-base", base, head, cwd=top)
    changed_files = repo.git("diff", "--name-only", "-z", "--no-renames", baseline, head, cwd=top).split("\0")
    app_baseline.check(top, cfg, baseline, changed_files, head=head)
    if cfg.get("repo") == "client":
        db_boundaries.check(top, head, changed_files)
    app_baseline.services(top, cfg, head=head)
    app_baseline.migrations(top, cfg, baseline)
    if not adopting:
        _synced(top, item, changed_files)
    if skip:
        review_skip.requested(args, top, item, state)
    task.warn_fix_kind(top, state, review_ref)
    light = review.blocking_level(top, item, state, review_ref) == "P0"
    result = previous
    classified = review.bound_review(top, item, state, result)
    changed = review.fingerprint(head, item, top, state, base)
    branch_diff = review.fingerprint(head, item, top, state, base,
                                     branch_diff=True)
    ancestor, files = baseline, changed_files
    if all(path.startswith(review.BOOKKEEPING) for path in files if path):
        scope = (review.cells(review.task(top, item, head)[2].get("scope", "")) if "/" in item
                 else state.get("scope", []))
        if any(not path.startswith((*review.BOOKKEEPING, "docs/")) and
               not path.lower().endswith(".md") for path in scope):
            detail = " The worktree has uncommitted changes." if done_when_proof.uncommitted(top) else ""
            repo.refuse(REFUSALS["empty_branch"], detail=detail, item=item)
    decisions = review.owner_decisions(top, ancestor, files, state)
    task.require_fix_changes(item, state, top, files, decisions)
    records_only = not decisions and all(
        path.startswith(review.BOOKKEEPING) or repo.SIGNOFF.fullmatch(path) for path in files if path)
    if records_only:
        print("nothing to review: only Forge's records changed", flush=True)
    replayed = bool(stacked_on and previous.get("commit") and repo.run(
        "git", "merge-base", "--is-ancestor", previous["commit"], "HEAD", cwd=top).returncode)
    fresh = (not replayed and (choice == "accept" or merge_review.covers(top, item, state, review_ref, result)) or
             (not replayed or not review.blocking(result)) and result.get("branch_diff", legacy_diff) == branch_diff)
    docs_check = (review_skip.docs_only(top, item, state, cfg, base, head, previous, live_plan=True,
                                        baseline=ancestor, changed_files=files)
                  if not (switch or records_only or skip) else review_skip.DocsCheck(False))
    if docs_check.refusal:
        repo.refuse((docs_check.refusal, f"update the release notes, then forge close {item}"))
    if repairs or records_only and review.blocking(result) or decisions and result.get("mechanical"):
        fresh = False
    if mechanical_invalid := bool(result and review_skip.mechanical_problem(top, item, state, cfg, base, head, result, live_plan=True)):
        fresh = False
    if switch:
        fresh = fresh and result.get("mechanical") is True and not review.blocking(result)
    if choice != "accept" and (review.blocking(result) or
                               any(d.get("accepted") for d in result.get("dismissals", []))):
        fresh = fresh and result.get("changed") == changed
    ci_repair = None
    if stale_migration := bool((fresh or not local_tests) and choice != "accept" and autoreview.stale_migration_floor(result, top, f"origin/{default}", head)):
        fresh = False
    elif not (fresh or local_tests or repairs or replayed or switch or skip or records_only):
        fresh = (ci_repair := review.ci_repair_review(top, item, state, base, head, (pr or {}).get("body") or "")) is True
    refreshed = classified or fresh and (result.get("changed") != changed or
                                         result.get("branch_diff") != branch_diff)
    if fresh:
        result.update(changed=changed, branch_diff=branch_diff)
        # Keep the historical review commit unless replay removed it from this branch.
        if (not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", str(result.get("commit", ""))) or
                repo.run("git", "merge-base", "--is-ancestor", result["commit"],
                         "HEAD", cwd=top).returncode != 0):
            result["commit"] = repo.git("rev-parse", "HEAD", cwd=top)
            refreshed = True
        if refreshed:
            result["review_inputs"] = review_cause.review_inputs(head, item, top, state, base)
    requested = []
    for number, because in dismissals:
        finding = previous["findings"][number - 1]
        requested.append((finding, because, review.dismissal_line(top, item, result["commit"] if fresh else head,
                                                       review_ref, because.split()[0])))
    evidence = ("\n\n".join(part for part in (
                    review.before_coding(top, base, head),
                    review.commit_paragraph(top, review_ref, "Functional check:")) if part),
                done_when_proof.for_close(top, item, review_ref, local_tests=local_tests))
    repo.record_event(top, item, "close result")  # a stuck worker counts failures once per close
    lead = pr_block.opening(top, item, base, head, _title(top, item, state)[2], branch_diff)
    failed, screen_run, deferred = 0, None, None
    if not fresh:
        if pending := time_records.pending_merge_wait(top, item, (pr or {}).get("body") or ""):
            repo.record_event(top, item, "owner wait end", wait_id=pending["id"])
        # Read after the merge, which may change the command.
        command = review.close_test(top, base, head=head) if local_tests else ""
        if pr and local_tests:
            pr = _publish(top, item, state, branch, pr_target, pr,
                          {"status": "reviewing", "findings": [], "dismissals": []}, evidence,
                          lead=lead, verification="Local tests: running.")
        docs_only = docs_check.eligible
        upgrade_only = not (switch or records_only or skip or docs_only) and review_skip.upgrade_only(
            top, item, cfg, ancestor, head, [p for p in files if p], previous)
        mechanical = bool(switch or records_only or skip or docs_only or upgrade_only)
        cause, after_clean, current_inputs = review_cause.classify(
            top, item, state, base, head, previous, switch=switch, records_only=records_only, skip=skip,
            docs_only=docs_only, upgrade_only=upgrade_only, replayed=replayed, repairs=repairs,
            stale_migration=stale_migration, mechanical_invalid=mechanical_invalid, decisions=decisions, ci_repair=ci_repair)
        cause_fields = {"cause": cause, "after_clean": after_clean, "mechanical": mechanical}
        if not mechanical:
            cfg = review_retry.close_config(top, cfg, state, item, reviewer, skip, merge_reviewer,
                                            check_installed=True, reviewer_reason=reason)
        if not mechanical and review_screens.enabled(top, cfg, head, files):
            _push_ready(top, branch, reviewed=True, for_screens=True)
            if not pr:
                pr = _publish(top, item, state, branch, pr_target, pr,
                              {"status": "reviewing", "findings": [], "dismissals": []}, evidence, lead=lead)
            run = checks.wait(top, item, head, ["tests"], branch=branch, tests_pr=pr["number"],
                              progress=getattr(args, "wait_for_progress", False),
                              slot=getattr(args, "check_slot", None))
            screen_run = (pr["number"], head, run)
        print(review_cause.announcement(item, cause, mechanical=mechanical, after_clean=after_clean), flush=True)
        start, clock = repo.now(), time.monotonic()
        outcome, recorded_failure = "failed", False
        selected: dict[str, str] = {}
        test_note = ("Tests are running alongside this review; close waits for "
                     f"both results before continuing. Command: `{command}`." if local_tests else
                     "The required pull request tests passed for this commit." if screen_run else
                     "CI runs the change's related tests on the pull request; "
                     "close waits for them after the review.")
        event_round = None if mechanical else review.round_number(top, item, state)
        # shortcut: an interrupted review waits for tests; add cancellation if immediate interruption is needed.
        with ThreadPoolExecutor(max_workers=1) as pool:
            testing = (pool.submit(review.test_run, top, command, review_ref, always=switch)
                       if local_tests else None)
            try:
                if mechanical:
                    result = review_cause.record_mechanical(
                        top, item, state, changed, branch_diff, current_inputs,
                        docs_only=docs_only, skip=skip, **cause_fields)
                else:
                    # Git retains earlier rounds; replay needs a full review of the integrated change.
                    result = review.run(top, item, state, cfg, review_ref, selected, {} if replayed or ci_repair is False or previous.get("skipped") else previous,
                                        light=light, tested=test_note, screen_run=screen_run, cause=cause, after_clean=after_clean)
                    result["review_inputs"] = review_cause.review_inputs(
                        result["commit"], item, top, state, base, result.get("blocking_level"), result.get("findings"))
                    recorded_failure = result.pop("event_recorded", False)
                    deferred = None if recorded_failure else (event_round, cause_fields)
                areas = _areas(top, result)
                outcome = "failed" if recorded_failure else "blocked" if review.blocking(result) else "clean"
            finally:
                if outcome == "failed" and not recorded_failure:
                    repo.record_event(top, item, "review result", outcome=outcome, findings=None,
                                      review_round=review.round_number(top, item, state), **cause_fields)
                repo.record_timing(top, item, "review", start, clock, outcome, selected, **cause_fields)
                if testing is not None:
                    failed, tested = testing.result()
                    print(tested, flush=True)
                    evidence = (evidence[0], done_when_proof.proof_list(top, review_ref, tested))
                    if failed:
                        state["tests"] = tested
                        if outcome == "failed":
                            state["status"] = "fixing"
                            _save(top, item, state, f"Tests of {item} failed")
                    else:
                        state.pop("tests", None)
        repo.add_step(state, "review")
    elif local_tests:
        command = review.close_test(top, review_ref)
        failed, tested = review.test_run(top, command, review_ref, always=switch)
        print(tested, flush=True)
        evidence = (evidence[0], done_when_proof.proof_list(top, review_ref, tested))
        if failed:
            state["tests"] = tested
        else:
            state.pop("tests", None)
        state["status"] = "fixing" if failed or review.blocking(result) else "waiting for checks"
        _save(top, item, state, f"Tests of {item}: {'failed' if failed else 'passed'}")
    refreshed = review.number_findings(top, item, result, previous) or refreshed
    recorded = review.record_dismissals(result, requested)
    refreshed = review.declines(top, review_ref, result) or refreshed
    round_number = sum(step["step"] == "review" for step in state.get("steps", []))
    serious, stopped, limited = owner_choices.review_limit(top, item, state, result, cfg, review_ref, round_number, fresh=fresh)
    refreshed = refreshed or limited
    if deferred is not None or (fresh and (dismissals or refreshed)):
        review.record_event(top, item, result, serious, deferred=deferred)
    if not fresh or dismissals or refreshed:
        score.remember(_known(top, item, state, review_ref, previous), result, round_number,
                       {} if fresh else areas,
                       repaired=previous if not (fresh or records_only or switch or replayed) else None)
    noted = (spotted.own_path(item),) if not switch and spotted.record(
        top, item, state, review_ref, result) else ()
    if not fresh or dismissals or refreshed or stopped:
        result["status"] = "blocked" if serious else "clean"
        state.update(review=result, status="hotspot" if stopped else
                     "fixing" if serious or failed else "waiting for checks")
        message = f"Review of {item}: {result['status']}"
        if stopped:
            message += "; Forge stopped at the round limit with open findings"
        _save(top, item, state, message, *noted)
        for number, title in recorded.items():
            print(f"Dismissal recorded for finding {number}. {title}", flush=True)
    elif released or noted or repo.git("diff", "--name-only", "HEAD", "--", repo.state_path(item), cwd=top):
        _save(top, item, state, f"Review of {item}: {result['status']}", *noted)
    local = ""
    if local_tests:
        outcome = ("failed" if failed else "skipped" if not command or tested.startswith(
            review.DOCS_ONLY.partition("{command}")[0]) else "passed")
        local = f"Local tests: {outcome}.\n\n"
    ci = "not run" if local_tests else "waiting"
    if local_tests or not serious:
        if screen_run or (not (serious or failed or stacked_waiting) and dependency_time.waiting_to_stack(top, item, f"origin/{default}")):
            _push_ready(top, branch, reviewed=True)
        else:
            checks.push_after_checks(top, branch, reviewed=True, slot=getattr(args, "check_slot", None))
        head = repo.git("rev-parse", "HEAD", cwd=top)
        if (failed and not stopped) or serious:
            finish("failed")
        elif stacked_waiting:
            finish()
            dependency_time.stacked_wait(top, item, stacked_on, state, f"origin/{default}", pr, blocked=True)
        if not serious:
            dependency_time.released(top, item, f"origin/{default}")
        pr = _publish(top, item, state, branch, pr_target, pr, result, evidence,
                      lead=lead, verification=local + f"CI: {ci}.")
        _attach(top, item, branch)

    print(f"Review: {review_skip.label(result)}.", flush=True)
    for number, finding in serious:
        print(f"{review.display_number(result, number)}. {score.severity(finding)}, blocks the merge. {finding['title']} "
              f"({finding['file']}:{finding['line']})\n{finding['body']}\n")
    if pending := pr_block.pending_lines(result["findings"]):
        print("Pending after merge:\n" + "\n".join(pending) + "\n")
    advice = [(n, f) for n, f in enumerate(result["findings"], 1)
              if not score.pending(f) and (not f.get("required_done_when") or score.split(f))
              and not score.holds(f, result.get("blocking_level"))]
    if advice:
        print("Advice that does not block the merge:" if serious else
              "Follow-ups that do not block the merge (recorded in the pull request):")
        for number, finding in advice:
            priority = f"{score.severity(finding)} " if serious else ""
            reason = finding.get("follow_up") or (
                "Rare case outside normal use" if score.RARE.search(finding["body"]) else
                "Light review holds only P0 findings" if result.get("blocking_level") == "P0"
                and score.holds(finding) else "Below the review bar")
            print(f"{review.display_number(result, number)}. {priority}{finding['title']} "
                  f"({finding['file']}:{finding['line']})\n"
                  f"Does not block: {reason.rstrip('.')}.\n{finding['body']}\n")
    if failed:
        print("Failed tests:\n" + tested.rsplit("Failed tests:\n", 1)[-1], flush=True)
    if failed and not stopped:
        repo.refuse(REFUSALS["tests_failed"], command=command, item=item)
    if serious:
        if stopped:
            repo.refuse(REFUSALS["hotspot"], item=item, round=round_number,
                        question=review.stop_question(top, item, state), choices=owner_choices.review_choices(state), **stopped)
        repo.refuse(REFUSALS["blocked"], item=item, findings="; ".join(
            f"finding {review.display_number(result, n)} ({f['title'].rstrip('.')})" for n, f in serious))
    # forge-pr-check runs from the base branch, which gets Forge when adoption merges.
    try:
        required = checks.required(top, default, head) if local_tests else None
        if (not local_tests or required is not None) and not stacked_waiting:
            names = required if required is not None else [
                name for name in cfg["checks"] if not (adopting and name == "forge-pr-check")]
            checks.wait(top, item, head, names,
                        branch=branch, progress=getattr(args, "wait_for_progress", False),
                        slot=getattr(args, "check_slot", None))
            ci = "passed" if names else "no required checks"
    except BaseException as error:
        finish("failed")
        ci_failed = isinstance(error, repo.Refused) and error.entry in (
            checks.REFUSALS["red"], checks.REFUSALS["timeout"])
        ci = "failed" if ci_failed else "waiting"
        _publish(top, item, state, branch, default, pr, result, evidence,
                 lead=lead, verification=local + f"CI: {ci}.")
        raise
    # Publish successful CI with Ready, or once before restarting on a refreshed head.
    if pr and pr.get("isDraft") and not stacked_waiting:  # a blocked review left it a draft
        if "/" in item:
            task.require_active(item, top)
        _gh(top, "pr", "ready", str(pr["number"]), item=item)
    # Main can move during checks; DRAFT also hides an up-to-date requirement until ready.
    pr = _pull_request(top, branch) or pr
    _merge_default(top, item, branch, default, pr, cfg, publish=False)
    if repo.git("rev-parse", "HEAD", cwd=top) != head:
        finish()
        _publish(top, item, state, branch, default, pr,
                 {"status": "reviewing", "findings": [], "dismissals": []}, ("", ""))
        repo.resume_pin(top, cfg["version"], getattr(args, "land_rounds", None),
                        accepted=choice == "accept", before=getattr(args, "pin_before", None))
        again = argparse.Namespace(**vars(args))
        again.dismiss = again.because = again.resolve = again.reason = again.by = None
        again.tool = None
        again.no_review = False
        return close(again)
    if stacked_waiting:
        finish()
        if not task._merged(f"origin/{default}", stacked_on, top):
            print(f"Reviewed {item}; it is tested and merges after {stacked_on} merges.")
            print("Next: forge next")
            return 0
        again = argparse.Namespace(**vars(args))
        again.dismiss = again.because = again.resolve = again.reason = again.by = None
        again.tool = None
        again.no_review = False
        return close(again)
    if "/" in item:
        task.require_active(item, top)
    merge = merger(top, state)
    path = repo.ready_path(item, top)
    path.parent.mkdir(parents=True, exist_ok=True)
    finish()
    if merge == "human":
        pending = time_records.pending_merge_wait(top, item, (pr or {}).get("body") or "")
        if not pending:
            repo.record_event(top, item, "owner wait start", reason="merge", commit=head)
    ready = {"commit": head, "review": "clean", "size": {"lines": size_lines, "files": size_files},
             **({"skipped": result["skipped"]} if result.get("skipped") else {})}
    if "/" in item and state.get("stacked_on"):
        ready["base"] = base
    _publish(top, item, state, branch, default, pr, result, evidence, ready=ready,
             lead=lead, verification=local + f"CI: {ci}.")
    temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False)
    try:
        with temp:
            temp.write(json.dumps(ready) + "\n")
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
    proof = "no tests or CI in sample-data mode" if repo.sample_data(top, cfg) else "its tests passed on this machine" if local_tests else "green checks"
    if merge == "agent":
        print(f"Ready: {item} has {review_skip.readiness(result)} and {proof}.")
        items = [item, *sorted(land.ready_items(top, item))]
        print("Next: forge land " + " ".join(items) if len(items) > 1 else f"Next: forge merge {item}")
    else:
        print(f"Ready: {item} has {review_skip.readiness(result)} and {proof}. A human merges its pull request.")
    if not retried_history and backfill.upgrade_fix(top, item, state):
        backfill.run(top)
    return 0


def _known(top: Path, item: str, state: dict[str, Any], base: str, previous: dict[str, Any]) -> list[Any]:
    """The item's known findings; an item reviewed before the list gets its saved rounds first."""
    if "known" not in state:
        state["known"] = []
        for number, old in enumerate(review._history(top, item, base, previous, state=state), 1):  # pyright: ignore[reportPrivateUsage] -- shares review history helper
            score.remember(state["known"], old, number, _areas(top, old))
    return state["known"]


def _areas(top: Path, result: dict[str, Any]) -> dict[tuple[str, str], str]:
    return {score.identity(f["file"], f["title"]): review.area(top, result["commit"], f["file"], f["line"])
            for f in result.get("findings", [])}


def _start_follow_up(top: Path, state: dict[str, Any], why: str, done: str) -> str:
    out, here = io.StringIO(), os.getcwd()
    try:
        os.chdir(top)
        with contextlib.redirect_stdout(out):
            task.fix_start(argparse.Namespace(why=why, done=done, slug=None, parent=repo.current_branch(top),
                                              kind=state.get("fix_kind") or "mechanical", split_fix=True))
    finally:
        os.chdir(here)
    return re.search(r"Started fix (\S+)", out.getvalue())[1]


def check_stop(item: str, state: dict[str, Any], top: Path | None = None) -> None:
    """A recorded choice releases a stop; a clean review does not."""
    if (stop := state.get("stop")) and "question" in stop:
        if not stop.get("choice"):
            repo.refuse(REFUSALS["stuck"], item=item, question=stop["question"] if stop.get("predicted_files") else ask_tool.format_stuck_question(stop["question"], item=item, tool=stop.get("tool") or state.get("tool") or "", can_split=not owner_choices.split_fix(state)), choices=owner_choices.review_choices(state, stuck=True))
        return
    if state.get("stop") and not state["stop"].get("choice"):
        repo.refuse(REFUSALS["hotspot"], item=item,
                    question=review.stop_question(top or _worktree(item), item, state),
                    **{"round": sum(step["step"] == "review" for step in state.get("steps", [])),
                       **state["stop"]}, choices=owner_choices.review_choices(state))


def stuck_round(top: Path, item: str, state: dict[str, Any], cfg: dict[str, Any]) -> None:
    """Stop after two rounds leave the same test failure or P0; a choice buys one more round."""
    check_stop(item, state, top)
    stop = state.get("stop") or {}
    keys = ["close's tests failing"] if state.get("tests") else []
    for _, finding in review.blocking(state.get("review") or {}):
        if score.holds(finding, "P0"):
            file, title = score.identity(finding["file"], finding["title"])
            keys.append(f"the open P0 {title} in {file}")
    # Each failure counts the rounds in a row that left it; a cleared one drops out. It counts only
    # with both a new close and a worker round since the last count, so reruns count once.
    # ponytail: close events live on this machine; a round on another machine counts once more.
    stuck = state.get("stuck") or {}
    closed = next((e["id"] for e in reversed(time_records.read(top, "events"))
                   if e.get("item") == item and e.get("event") == "close result"), None)
    if stuck and (stuck.get("close") == closed or stuck.get("round") == state.get("round")):
        if "question" in stop:
            state.pop("stop")
        return
    before = stuck.get("keys") or {}
    counts = {key: before.get(key, 0) + 1 for key in keys}
    same = [key for key, count in counts.items() if count >= 2]
    if "question" in stop:
        state.pop("stop")
    elif same and not (stop.get("choice") == "more" and stop.get("worker_round") == state.get("round")):
        stuck_stop(top, item, state, cfg, "\n".join(f"Two rounds in a row left {key}." for key in same))
    state["stuck"] = {"keys": counts, "head": repo.git("rev-parse", "HEAD", cwd=top), "close": closed,
                      "round": state.get("round")}


def stuck_stop(top: Path, item: str, state: dict[str, Any], cfg: dict[str, Any], what: str) -> None:
    """Stop the item and refuse with a question the coordinator can ask the owner as it is."""
    title, _, delivers = _title(top, item, state)
    tool = state.get("tool") or state.get("worker") or repo.worker(cfg, "build", False)[0]
    since = (state.get("stuck") or {}).get("head") or f"origin/{repo.default_branch(top)}"
    tried = repo.git("log", "--first-parent", "--no-merges", "--format=%s", f"{since}..HEAD",
                     "--", ".", ":(exclude).factory", cwd=top).splitlines()
    other = SWITCH_WORKER.get(tool, "claude")
    choices = [f"switch this item to {other.title()}", f"keep {tool.title()} for one more round",
               "or narrow it" if owner_choices.split_fix(state) else "or narrow or split it"]
    question = (f"{title} is stuck. It should deliver: {delivers}\n{what}\n"
                f"The worker tried: {'; '.join(dict.fromkeys(tried)) or 'no new commits'}.\n"
                f"Choose one: {'; '.join(choices)}.")
    state.update(stop={"question": question, "tool": tool, "at": repo.now()}, status="hotspot")
    state["stop"]["wait_id"] = repo.record_event(top, item, "owner wait start", reason="stuck")
    _save(top, item, state, f"{item} is stuck; Forge asks the owner")
    share_wait(top, item, state, push=True)
    repo.refuse(REFUSALS["stuck"], item=item, question=ask_tool.format_stuck_question(question, item=item, tool=tool, can_split=not owner_choices.split_fix(state)), choices=owner_choices.review_choices(state, stuck=True))


def branch_pr(top: Path, state: dict[str, Any]) -> dict[str, Any] | None:
    """The item's open pull request, found on GitHub by its branch; None without one, without
    GitHub or when the branch was never pushed."""
    branch = state.get("branch") or repo.current_branch(top)
    if repo.run("git", "rev-parse", "-q", "--verify", f"refs/remotes/origin/{branch}", cwd=top).returncode:
        return None
    with contextlib.suppress(repo.Refused, subprocess.CalledProcessError, ValueError):
        pr = _pull_request(top, branch)
        return pr if pr and pr.get("state") == "OPEN" else None
    return None


def share_wait(top: Path, item: str, state: dict[str, Any], push: bool = False, *,
               question: tuple[str, str] | None = None, clear_question: str | None = None) -> None:
    """Publish a person wait: on the pull request once open, or in branch state before one exists."""
    if blocked_in_ci(top, state):
        return
    branch = state.get("branch") or repo.current_branch(top)
    current = repo.read_state(item, top) or state
    what = "answered question clearance" if clear_question else "worker question"
    if clear_question and (current.get("worker_question") or {}).get("wait_id") == clear_question:
        current.pop("worker_question", None)
        repo.commit_state(f"Clear the answered question for {item}", repo.write_state(item, current, top), top=top)
        state.pop("worker_question", None)
        push = True
    if pr := branch_pr(top, state):
        if push:
            checks.push_after_checks(top, branch)
            stops.clear_failure(top, f"share-wait:{item}", remove_matching=f"for {item} ({branch}):")
        _refresh_record(top, item, state, pr)
        return
    if question:
        current["worker_question"] = {"question": question[0], "wait_id": question[1], "at": repo.now()}
        repo.commit_state(f"{item} waits for an answer", repo.write_state(item, current, top), top=top)
        state["worker_question"], push = current["worker_question"], True
    if push and repo.run("git", "remote", "get-url", "origin", cwd=top).returncode == 0:
        try:
            checks.push_after_checks(top, branch)
            stops.clear_failure(top, f"share-wait:{item}", remove_matching=f"for {item} ({branch}):")
        except (repo.Refused, subprocess.CalledProcessError) as exc:
            stops.share_wait_failed(top, item, branch, what, exc)


def merger(top: Path, state: dict[str, Any]) -> str:
    """"human" for adoption and the merge switch's fix, else the repo's merge setting."""
    return "human" if state.get("kind") == "adopt" or state.get("why") == WHY else repo.merge_setting(top)


def _worktree(item: str, *, tool: str | None = None) -> Path:
    """Find the item's checkout, including work published on another machine."""
    task.require_active(item)
    branches = [f"task/{item.replace('/', '-')}"] if "/" in item else [f"fix/{item}", f"forge/{item}"]
    if tree := task.pick_up(item, branches, tool=tool):
        return tree
    repo.refuse(REFUSALS["not_started"], item=item)


def _merge_default(top: Path, item: str, branch: str, default: str,
                   pr: dict[str, Any] | None, cfg: dict[str, Any], refreshed: bool = False,
                   *, publish: bool = True) -> None:
    migration_warnings.fetch_default(top, default, refreshed=refreshed)
    repo.command_fact(("fetch default", default), top, lambda: None)
    state = repo.read_state(item, top) or {}
    base, parent = str(state.get("base", "")), str(state.get("stacked_on", ""))
    target, original = f"origin/{default}", repo.git("rev-parse", "HEAD", cwd=top)
    parent_branch = f"task/{parent.replace('/', '-')}" if parent else ""
    if "/" in item and parent and not task._merged(target, parent, top):
        return
    if ((state.get("land") or {}).get("conflict")
            and not repo.run("git", "rev-parse", "-q", "--verify", "MERGE_HEAD", cwd=top).returncode):
        files = repo.git("diff", "--name-only", "--diff-filter=U", "-z", cwd=top).rstrip("\0")
        repo.refuse(REFUSALS["conflict"], item=item, default=default, branch=branch,
                    files=", ".join(files.split("\0")) if files else "the unfinished merge")
    stacked_part = "/" in item and bool(parent) and task._merged(target, parent, top)
    if (stacked_part and not task.forge_merged(target, parent, top)
            and (pr or {}).get("baseRefName") == parent_branch):
        repo.refuse(REFUSALS["base_merged_by_hand"], item=item, base=parent,
                    number=(pr or {}).get("number"), default=default)
    if repo.run("git", "merge-base", "--is-ancestor", target, "HEAD", cwd=top).returncode == 0:
        return
    trial = repo.run("git", "merge-tree", "--write-tree", "--no-messages", "HEAD", target, cwd=top)
    if trial.returncode not in (0, 1):
        trial.check_returncode()
    # Once the part includes the landed parent, replay would discard its merge resolutions.
    clean_update = stacked_part and trial.returncode == 0 and task._merged(
        repo.git("merge-base", "HEAD", target, cwd=top), parent, top)
    if (not clean_update and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base) and (stacked_part or trial.returncode
            and state.get("kind") == "fix" and repo.ITEM.fullmatch(parent) and task._merged(target, parent, top))
            and repo.run("git", "merge-base", "--is-ancestor", base, "HEAD", cwd=top).returncode == 0):
        target = repo.git("rev-parse", target, cwd=top)
        baseline = replay_baseline(top, item, base, target, original)
        lease = replay_lease(top, item, branch, original, REFUSALS["replay_remote"])
        from forge import runner_claim
        if (claim := runner_claim.active_for(branch)) and lease != claim.head:
            claim.aborted = True
            raise runner_claim.ClaimLost("The remote branch moved before replay.")
        merged = repo.run("git", "merge-tree", "--write-tree", "--name-only", "-z",
                          "--no-messages", baseline, original, cwd=top)
        if merged.returncode not in (0, 1):
            merged.check_returncode()
        tree, *files = merged.stdout.rstrip("\0").split("\0")
        if merged.returncode and not (tree := merge_timings.resolve(
                top, tree=tree, files=files, ours=original, incoming=target)):
            repo.refuse(REFUSALS["replay_conflict"], default=default, files=", ".join(files),
                        item=item)
        # The original commits need a ref even if close stops before making the remote tag.
        repo.git("update-ref", replay_backup_ref(branch, original), original, cwd=top)
        # Pin the rebase against the developer's Git settings: no recreated merges, the engine that
        # keeps empty commits, no autostash and no moving of other branches.
        done = repo.run("git", "rebase", "--merge", "--no-rebase-merges", "--no-autostash",
                        "--no-update-refs", "--onto", target, baseline, cwd=top)
        if done.returncode and not merge_timings.resolve(
                top, replay=True, ours=":3", incoming=":2"):
            conflicts = repo.git("diff", "--name-only", "--diff-filter=U", cwd=top).splitlines()
            repo.run("git", "rebase", "--abort", cwd=top)
            if not conflicts:
                done.check_returncode()
            # The final merge is clean even though an intermediate commit clashes.
            replayed = squash_replay(top, baseline, original, target, tree)
            repo.git("reset", "--keep", replayed, cwd=top)
        if repo.git("rev-parse", "HEAD^{tree}", cwd=top) != tree:
            evidence = (review.commit_paragraph(top, baseline, "Functional check:", original) or
                        review.commit_paragraph(top, baseline, "Proof list:", original))
            repo.git("read-tree", "-u", "-m", tree, cwd=top)
            repo.git("commit", "-q", "-m", "Keep the follow-up's merge edits", "-m", evidence, cwd=top)
        if task.show(original, ".factory/client-signoff.json", top) is not None:
            repo.git("checkout", original, "--", ".factory/client-signoff.json", cwd=top)
            repo.commit_state("Keep the sign-off rounds after replay", ".factory/client-signoff.json", top=top)
        sync.refresh_merged_guides(top, original)
        save_replay(top, branch, original, lease)
        if publish:
            checks.push_after_checks(top, branch)
        return
    parent_behind = clean_update and (pm := task._merge_commit(target, parent, top)) and repo.run("git", "merge-base", "--is-ancestor", pm, "HEAD", cwd=top).returncode
    if not parent_behind and trial.returncode == 0 and (pr or {}).get("mergeable") != "CONFLICTING" and (pr or {}).get("mergeStateStatus") != "BEHIND":
        return
    done = repo.run("git", "merge", "-q", "--no-edit", f"origin/{default}", cwd=top,
                    env={**os.environ, "LC_ALL": "C"})
    if done.returncode == 0:
        return sync.refresh_merged_guides(top, original)
    files = repo.git("diff", "--name-only", "--diff-filter=U", cwd=top).splitlines()
    if not files:
        raise subprocess.CalledProcessError(done.returncode, ["git", "merge"], done.stdout,
                                            done.stderr)
    try:
        if merge_timings.resolve(top):
            return sync.refresh_merged_guides(top, original)
        # Read sync's inventory from a clean tree: conflicted adapters may not even parse.
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "default"
            repo.git("worktree", "add", "-q", "--detach", str(base), f"origin/{default}", cwd=top)
            try:
                ours = Path(__file__).resolve().parent.parent
                generated = set() if any((top / path).resolve().is_relative_to(ours) for path in files) \
                    else set(sync.files(base, cfg, ui_paths=files))
                if folder := githooks.husky_folder(base):
                    # Sync adds Forge's line, but the rest of these hooks belongs to the user.
                    generated.difference_update((folder.resolve() / hook).relative_to(base.resolve()).as_posix()
                                                for hook in ("pre-commit", "pre-push"))
                if cfg.get("repo") == "forge-source":
                    generated.add("docs/commands.md")
            finally:
                repo.git("worktree", "remove", "-f", str(base), cwd=top)
        if not {githooks.ANTIGRAVITY_SKILLS, githooks.ANTIGRAVITY_HOOKS}.intersection(files) and set(files) <= generated:
            repo.git("restore", f"--source=origin/{default}", "--staged", "--worktree", "--",
                     *files, cwd=top)
            release = "v" + repo._pin((top / "forge.toml").read_text(encoding="utf-8"))  # pyright: ignore[reportPrivateUsage] -- reads pinned version from forge.toml
            # Keep argv on one line for uv's Windows .cmd shims.
            script = ("from forge import repo, sync, githooks; "
                      "top = repo.root(); cfg = repo.config(top); folder = githooks.husky_folder(top); "
                      "keep = frozenset((folder.resolve() / hook).relative_to(top.resolve()).as_posix() "
                      "for hook in ('pre-commit', 'pre-push')) if folder else frozenset(); "
                      f"sync.write(top, cfg, keep, **({{'ui_paths': {files!r}}} if hasattr(sync, 'ui_candidates') else {{}})); "
                      "sync.write_file(top, 'docs/commands.md', sync.command_page()) "
                      "if cfg.get('repo') == 'forge-source' else None")
            if (cfg.get("repo") != "forge-source" and release != cfg["version"]
                    and repo.VERSION.fullmatch(release)):
                # Isolate Python imports too: the old checkout may have set PYTHONPATH.
                done = repo.run("uv", "run", "--isolated", "--no-project", "--with",
                                f"symphony-forge=={release.removeprefix('v')}",
                                "--python", sys.executable, "python", "-I", "-c", script, cwd=top,
                                env=repo.uv_env())
            else:
                package = json.dumps((top / "src" if cfg.get("repo") == "forge-source"
                                      else Path(__file__).resolve().parents[2]).as_posix())
                done = repo.run(sys.executable, "-c",
                                f"import sys; sys.path.insert(0, {package}); {script}", cwd=top)
            done.check_returncode()
            changed = [path for path in synced_changes(top) if path in generated]
            if changed:
                repo.git("add", "-A", "--", *changed, cwd=top)
            repo.git("commit", "-q", "--no-edit", cwd=top)
            return
    except Exception as error:
        repo.git("merge", "--abort", cwd=top)
        repo.refuse(REFUSALS["merge_failed"], default=default, branch=branch,
                    problem=(getattr(error, "stderr", "") or str(error)).strip(), item=item)
    repo.git("merge", "--abort", cwd=top)
    repo.refuse(REFUSALS["conflict"], default=default, branch=branch, files=", ".join(files),
                path=top, item=item)


def _synced(top: Path, item: str, changed_files: list[str]) -> None:
    """An upgrade is ready only once forge sync, run by the Forge it pins on a copy of the commit
    close pushes, changes and deletes nothing."""
    toml = story.show(top, "HEAD", "forge.toml") or ""
    pinned = repo._pin(toml)  # pyright: ignore[reportPrivateUsage] -- reads pinned version from forge.toml
    if pinned == (release := repo._pin(story.show(top, f"origin/{repo.default_branch(top)}", "forge.toml") or "")):  # pyright: ignore[reportPrivateUsage] -- reads pinned version from forge.toml
        return sync.check_guides(top, changed_files)
    kind = "task" if "/" in item else "fix"
    if (behind := repo._older(pinned, release)) or pinned != __version__:  # pyright: ignore[reportPrivateUsage] -- compares pinned release versions
        repo.refuse(("This {kind} pins Forge {pinned}, but the default branch pins Forge {release}.", "forge work {item} to merge the default branch, then forge close {item}") if behind else REFUSALS["unsynced_forge"], kind=kind, pinned=f"v{pinned}", package_version=pinned,
                    installed=f"v{__version__}", item=item, release=f"v{release}")
    # forge sync refuses a detached HEAD, so the throwaway checkout gets a throwaway branch.
    check, branch = Path(tempfile.mkdtemp()) / "sync", f"forge-synced-{os.getpid()}"
    repo.git("worktree", "add", "-q", "-b", branch, str(check), "HEAD", cwd=top)
    try:
        cfg = repo.config(check)
        is_source = cfg.get("repo") == "forge-source"
        if is_source:
            script = ("from forge import repo, sync; top = repo.root(); "
                      "sync.write(top, repo.config(top)); "
                      "sync.write_file(top, 'docs/commands.md', sync.command_page())")
            repo.run(sys.executable, "-B", "-c",
                     f"import sys; sys.path.insert(0, {json.dumps((check / 'src').as_posix())}); {script}",
                     cwd=check).check_returncode()
        else:
            sync.write(check, cfg)
        stale = synced_changes(check)
    finally:
        repo.git("worktree", "remove", "-f", str(check), cwd=top)
        repo.git("branch", "-D", branch, cwd=top)
    if stale:
        repo.refuse(REFUSALS["unsynced"], kind=kind, files=", ".join(stale),
                    verb="aren't" if len(stale) > 1 else "isn't",
                    sync_cmd="uv run --frozen forge sync" if is_source else "forge sync",
                    path=top, item=item)


def generated_fix_proof(done: str, evidence: str, item: str) -> str:
    """Generated fixes give their first review the same proof as a worker commit."""
    return (f"Proof list:\n- {done} Evidence: {evidence} "
            f"forge close {item} reports the review result and test evidence from the repo's chosen test place "
            "(including any skip reason).")


def synced_changes(top: Path) -> list[str]:
    """The files forge sync changed in a checkout, deletions included, without its new hook shims."""
    # No rename detection, so each entry is one plain path; a rename lists its deletion and addition.
    status = repo.run("git", "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all",
                      cwd=top).stdout
    # sync's new hook shims are never committed, even when the hooks folder is in the checkout (husky).
    hooks = repo.git("rev-parse", "--git-path", "hooks/", cwd=top)
    return [entry[3:] for entry in status.split("\0") if entry and not entry.startswith(f"?? {hooks}")]


def _save(top: Path, item: str, state: dict[str, Any], message: str, *paths: str) -> None:
    repo.write_state(item, state, top)
    repo.commit_state(message, repo.state_path(item), *paths, top=top)


def _draft(top: Path, *args: str, item: str) -> str:
    """A gh call that makes the pull request a draft. Where the repo allows no drafts (a private
    repo on GitHub's free plan) it says so and returns ""; any other refusal still fails."""
    try:
        return _gh(top, *args, item=item)
    except subprocess.CalledProcessError as error:
        if "draft pull requests are not supported" not in error.stderr.lower():
            raise
    print("This repo doesn't allow draft pull requests, so the pull request is ready for review; "
          "forge-pr-check still blocks its merge.")
    return ""


def _pull_request(top: Path, branch: str) -> dict[str, Any] | None:
    """The branch's open pull request, else its merged one, else None."""
    from forge import release

    production = release.setting(top)
    prs = json.loads(_gh(top, "pr", "list", "--head", branch, "--state", "all",
                         "--json", "number,state,body,isDraft,mergeable,mergeStateStatus,baseRefName,mergedAt,mergeCommit,mergedBy,headRefOid"))
    return next((pr for state in ("OPEN", "MERGED") for pr in prs
                 if pr.get("state") == state and (production is None or pr.get("baseRefName") != production)),
                None)


def _refresh_record(top: Path, item: str, state: dict[str, Any], pr: dict[str, Any] | None = None,
                    *, runner_stop: dict[str, Any] | None | Literal[False] = False) -> str:
    from forge import owner_touches

    if blocked_in_ci(top, state):
        return (pr or {}).get("body") or ""
    pr = pr or _pull_request(top, state.get("branch") or repo.current_branch(top))
    if not pr:
        return ""
    if runner_stop is False and (repo.forge_dir(top) / "backfill-pending").exists() and not time_records.from_body(pr.get("body") or ""):
        return pr.get("body") or ""  # A partial local record would make the retry skip older evidence.
    ended_at = pr.get("mergedAt") if pr.get("state") == "MERGED" else None
    if ended_at:
        state = {**state, "status": "merged", "touch_merge": owner_touches.merge_status(top, item, pr)}
    if runner_stop is False:
        from forge.workflows import pr_block
        body = pr_block.replace_history(pr.get("body") or "", time_records.how_it_went(top, item, state, pr.get("body") or "", preserve_ready=True, ended_at=ended_at))
    else:
        from forge import runner_recovery

        body = runner_recovery.stop_body(pr.get("body") or "", runner_stop)
    if not ended_at and runner_stop is False:
        body = _bounded_body(body)
    elif len(body.encode("utf-8")) > 65536:
        repo.refuse(REFUSALS["publish"], problem="the pull request description is too long",
                    action="shorten the notes outside How it went")
    if body != (pr.get("body") or ""):
        path = repo.forge_dir(top) / f"pr-body-{item.replace('/', '-')}.md"
        path.write_bytes(body.encode("utf-8"))
        _gh(top, "pr", "edit", str(pr["number"]), "--body-file", str(path), item=item)
    return body


def _publish(top: Path, item: str, state: dict[str, Any], branch: str, default: str,
             pr: dict[str, Any] | None, result: dict[str, Any],
             evidence: tuple[str, str], *, ready: dict[str, Any] | None = None,
             lead: str = "", verification: str = "Checks: waiting.") -> dict[str, Any]:
    """Open the pull request, or refresh its contract and Forge's block. While the review is
    blocked or the local tests failed, the pull request is a draft."""
    check, proof = evidence
    published = (pr or {}).get("body") or ""
    rebuilding = not time_records.from_body(published)
    rebuilt = None
    if rebuilding:
        from forge import backfill
        head = repo.git("rev-parse", "HEAD", cwd=top)
        def reconstruct():
            try:
                rebuilt = backfill.rebuild(top, {**(pr or {}), "headRefName": branch}, pushed_head=head)
                return rebuilt[2] if rebuilt else None
            except (repo.Refused, subprocess.CalledProcessError, OSError, ValueError, KeyError, TypeError):
                backfill.failed(top)
                return None
        rebuilt = repo.command_fact(("first publish history", branch, head), top, reconstruct)
        if rebuilt:
            published = backfill.seed(published, rebuilt)
    history = time_records.how_it_went(top, item, state, published, ready=ready)
    if rebuilding and rebuilt is None:
        # Keep rendered local observations, but no record that would retire the missing-history retry.
        history = re.sub(r"\n<!-- forge:time-record \{.*?\} -->", "", history, flags=re.S)
    title, why, summary = _title(top, item, state)
    if not lead:
        lead = pr_block.opening(top, item, f"origin/{default}", repo.resolve_commit(top, "HEAD"), summary)
    block = pr_block.render(result, lead, verification, f"Why: {why}\nDone when: {summary}",
                            "\n\n".join(part for part in (history, proof, check) if part))
    draft = pr is None or result["status"] == "blocked" or bool(state.get("tests"))
    # The body goes through a file under .git/forge/: in argv it meets length limits, and a
    # multi-line argument can't pass through a Windows .cmd shim.
    body_file = repo.forge_dir(top) / f"pr-body-{item.replace('/', '-')}.md"
    if pr is None:
        notes = f"\n\n{state['notes']}" if state.get("notes") else ""
        body_file.write_bytes(_bounded_body(f"{block}{notes}\n").encode("utf-8"))
        create = ("--base", default, "--head", branch, "--title", title, "--body-file",
                  str(body_file))
        if "/" in item:
            task.require_active(item, top)
        url = _draft(top, "pr", "create", "--draft", *create, item=item) if draft else ""
        is_draft = bool(url)
        url = url or _gh(top, "pr", "create", *create, item=item)
        print(f"Opened the pull request: {url.strip()}")
        number = int(url.strip().rsplit("/", 1)[1])
        repo.record_event(top, item, "pull request published", number=number)
        # Share the publication event, which did not exist when the initial body was rendered.
        return _publish(top, item, state, branch, default,
                        {"number": number, "state": "OPEN",
                         "body": body_file.read_text(encoding="utf-8"), "isDraft": is_draft},
                        result, evidence, ready=ready, lead=lead, verification=verification)
    if not any(event.get("item") == item and event.get("event") == "pull request published"
               and event.get("number") == pr["number"] for event in time_records.read(top, "events")):
        repo.record_event(top, item, "pull request published", number=pr["number"])
    if draft and not pr.get("isDraft"):
        _draft(top, "pr", "ready", str(pr["number"]), "--undo", item=item)
    body = pr.get("body") or ""
    new = _bounded_body(pr_block.replace(body, block))
    if new != body:
        body_file.write_bytes(new.encode("utf-8"))
        _gh(top, "pr", "edit", str(pr["number"]), "--body-file", str(body_file), item=item)
        print("Updated the pull request's review block.")
    return {**pr, "body": new}


def _title(top: Path, item: str, state: dict[str, Any]) -> tuple[str, str, str]:
    """A short title and the why and done-when lines for a new pull request."""
    if "/" in item:
        _, doc, row = review.task(top, item)
        story_title = re.search(r"^# (.+)$", (top / "plans" / f"{item.split('/')[0]}.md").read_text(encoding="utf-8"), re.M)
        title = f"{story_title[1]}: {row.get('name', '')}" if story_title else row.get("name", "")
        why, summary = doc.get("Why", ""), row.get("what it delivers", "")
    else:
        why, summary = state.get("why", ""), state.get("done_when", "")
        # The first sentence: it ends at . ! or ? (and any closing quote or bracket) before a
        # space or the end, never in v1.2.10. The closing quote or bracket stays.
        first = re.split(r"[.!?]([\"')\]]?)(?=\s|$)", why, maxsplit=1)
        title = " ".join("".join(first[:2]).split())
        if len(title) > 70:  # a title the owner reads at a glance; no space: a hard cut
            title = title[:title.rfind(" ", 0, 71) if " " in title[:71] else 70].rstrip(",;:.!?")
    return " ".join(title.split()) or item, " ".join(why.split()), " ".join(summary.split())


def _attach(top: Path, item: str, branch: str) -> None:
    """Link the pull request in the item's recorded Codex chat; a failure never stops the close."""
    if (repo.read_state(item, top) or {}).get("worker") == "claude":
        return
    try:
        if codex.record(top, item).get("conversation") and not codex.attach(top, item, json.loads(
                _gh(top, "pr", "view", branch, "--json", "number,url,headRefName"))):
            raise RuntimeError(f"see {repo.work_log(top, item)}")
    except Exception as error:
        print(f"Could not link the pull request in its Codex chat "
              f"({(getattr(error, 'stderr', '') or str(error)).strip()}). The next forge close tries again.")


def _merged(top: Path, item: str) -> int:
    """A merged task needs no outcome step when its merge already recorded completion."""
    print(f"The pull request for {item} is merged.")
    key, _, name = item.partition("/")
    if name:
        if story.completed(top, key, story.landed_ref(top)).get("status") == "done":
            print("Next: forge next")
            return 0
        tasks = review.rows(review.task(top, item)[1].get("Tasks", ""))
        # ponytail: the newest 1,000 merged pull requests; search by branch when a repo has more.
        merged = {pr.get("headRefName") for pr in json.loads(_gh(
            top, "pr", "list", "--state", "merged", "--limit", "1000", "--json", "headRefName"))}
        if all(f"task/{key}-{row.get('id', '').strip('`')}" in merged for row in tasks):
            print(f'Every part of {key} is merged.\nNext: forge story done {key} "<outcome>"')
    return 0


COMMANDS = [{
    "words": "close", "run": "close", "changes_state": True,
    "help": "Close a task or fix by the close rule",
    "args": [(('--show',), {"action": "store_true"}), (('--no-review',), {"action": "store_true"}), (('--by',), {"metavar": "NAME"}),
             (('item',), {}), (('--dismiss',), {"type": int, "action": "append", "metavar": "N"}),
             (('--because',), {"action": "append", "metavar": "FILE:LINE_REASON"}),
             (('--resolve',), {"choices": ["more", "narrow", "split", "accept", "switch", "same"]}),
             (('--tool',), {"choices": ["claude", "codex", "antigravity"], "metavar": "FAMILY",
                            "help": "With --resolve switch, choose claude, codex, or antigravity"}),
             (('--reviewer',), {"choices": ["claude", "codex", "antigravity"], "metavar": "FAMILY",
                                "help": "Choose an installed reviewer (claude, codex, or antigravity) who did not "
                                        "build any round. The choice lasts until you choose another."}),
             (('--reason',), {"help": "The person's reason for a skip or choice after a review loop stop"})],
    "position": 150,
    "listing": "| `forge close <item>` | Closes a task or fix; `--reviewer <family>` saves an eligible reviewer for the item; `--show` prints the latest saved review in full, with each finding's open, dismissed or follow-up state, and runs no tests or review; `--no-review --by \"<name>\" --reason \"<why>\"` skips only the model review when a person asks, unless an earlier review blocked the item; fixes get one full review; story parts use task_review_rounds, two by default; ordinary findings become named follow-ups at the limit; an open P0 or required finding after two reviews (two blocked reviews for a fix) waits for `--resolve more`, `split` or `accept` with `--reason \"<human's choice>\"`; use `--resolve switch --tool <family>` with `--reason` to choose a builder for a stuck item; docs-only changes skip local and generated CI tests, and the required tests check passes with a docs-only note |",
}]
