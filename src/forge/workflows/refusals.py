"""Shared refusal tables imported across workflow layers (acyclic leaf)."""
from __future__ import annotations

CLI = {
    "usage": ("{problem}.", "{prog} --help"),
    "failed": ("{command} failed: {problem}", "forge doctor"),
}

MERGE_CHECKS = {
    "mixed_removal": ("Removed checks: {names}. Close refuses check removal with other changes.",
                      "land the removal in its own fix. Change only the checks list and test_place, "
                      "and keep only the changes from forge sync in the workflows and AGENTS.md. "
                      "Then close this change."),
    "connection": ("GitHub did not answer while Forge was checking status.", "forge close {item}"),
    "not_green": ("The checks are not green yet: {reason}.", "forge close {item}"),
    "red": ("Checks failed on the pull request: {names}.", "forge work {item}"),
    "evidence_pending": ("Evidence is pending: {reason}.", "forge {command} {item}"),
    "wait_ended": ("The check wait ended: {reason}. No decision is needed. "
                   "Run forge land again to resume without restarting checks.", "forge land {item}"),
    "item_locked": ("Another land run is working on {item}.", "wait for it to end, then forge land {item}"),
    "red_default": ("The full run {run} failed. Hold this task.",
                    "merge the repair fix that forge next shows. Forge starts the full suite on the default branch "
                    "after that fix merges, and this task continues when the suite passes."),
    "pending": ("GitHub has not finished merging the pull request for {item}.", "check the pull request, then forge merge {item}"),
    "retest_failed": ("The combined change failed its tests.\n{tests}", "forge work {item}"),
    "dirty_retest": ("The worktree has uncommitted changes:\n{files}",
                     "commit or set aside these changes, then forge merge {item}"),
}



_REMOTE_REFUSALS = {
    "publish": ("GitHub refused to update this pull request, so this command stopped.\n{problem}",
                "{action}, then retry this command"),
    "conflict": ("Merging {default} into {branch} conflicts in {files}.",
                 "forge work {item} to merge the default branch and continue this work, then forge close {item}"),
    "replay_conflict": ("Replaying this fix's own commits onto {default} conflicts in {files}.",
                        "forge work {item} to merge the default branch and continue this work, then forge close {item}"),
    "tests_failed": ("`{command}` failed on this machine; the "
                     "next worker round gets its output.", "forge work {item}"),
    "question": ("The worker is waiting for an answer:\n{question}",
                 'forge work {item} --note "<answer>"'),
    "empty_branch": ("The branch holds no work.{detail}", "forge work {item}"),
}
CLOSE_REMOTE = _REMOTE_REFUSALS


CHECKS = {
    "timeout": ("On the pull request, the tests ran out of time{duration}.",
                "rerun the tests job, or split the suite, then forge close {item}"),
    **MERGE_CHECKS,
    "no_start": ("The review check failed to start on GitHub.",
                 "push a new commit or reopen the pull request on GitHub, so the check starts again"),
    "conflict": ("GitHub reports this pull request clashes with the default branch, so it runs no checks on it.",
                 "forge close {item}, which brings the default branch in"),
    "head_changed": ("The pull request has a new commit.", "forge close {item}, to check the new commit"),
}


CLOSE = {
    "not_started": ("Forge has not started {item} in any worktree of this repo.", "forge next"),
    "no_checks": ("forge.toml runs change tests in CI but names no checks.",
                  'name the checks in forge.toml or set test_place = "local"'),
    **_REMOTE_REFUSALS,
    "merge_failed": ("Merging {default} into {branch} failed; the merge was aborted: {problem}",
                     "forge close {item}"),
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
    "merge_switch": ("The merge switch must change only forge.toml's top-level merge setting to agent; "
                     "it contains another change.",
                     "the repo owner removes the extra change, then forge close {item}"),
}


MERGE = {
    "red_default": MERGE_CHECKS["red_default"],
    "disabled": ("forge merge is disabled by merge = \"human\" in the default branch's forge.toml.",
                 "the repo owner runs forge merge enable in their own terminal"),
    "owner_only": ("Only the repo owner switches on agent merges, on {default}, from a terminal outside Claude Code or Codex.", "the repo owner runs forge merge enable on {default} in a terminal outside Claude Code or Codex"),
    "enabled": ("The default branch's forge.toml already lets the agent merge.", "forge next"),
    "taken": ("The fix let-the-agent-merge holds other work, so Forge left it alone.", "finish or remove that fix, then forge merge enable"),
    "owner_merges": ("{item} changes the merge setting in forge.toml, so only the repo owner merges its pull request.", "the repo owner merges its pull request, then forge next"),
    "not_ready": ("Forge has no clean ready record for {item}.", "forge close {item}"),
    "docs_stale": ("The mechanical review for {item} is no longer valid: {problem}", "forge close {item}"),
    "changed": ("The pull request's head changed since Forge recorded {item} ready.", "forge close {item}"),
    "retest_failed": MERGE_CHECKS["retest_failed"],
    "dirty_retest": MERGE_CHECKS["dirty_retest"],
    "pr": ("Forge needs an open pull request for {item} targeting {default} from {branch}.",
           "open or correct its pull request, then forge close {item}"),
    "draft": ("The pull request for {item} is a draft, so GitHub cannot merge it.",
              "mark the pull request ready for review, then forge merge {item}"),
    "queue_removed": ("GitHub removed the pull request after its queue checks failed: {url}.",
                      "open the pull request timeline, fix the failure, then run forge close {item}"),
    "merge_failed": ("GitHub did not merge the pull request for {item}: {reason}.", "check the pull request, then forge merge {item}"),
    "pending": MERGE_CHECKS["pending"],
    "stacked": ("{item} builds on {base}, which hasn't merged yet.", "forge merge {base}"),
    "retarget": ("Forge could not point {other}'s pull request at {default}, so it kept {item}'s branch.",
                 "check that pull request, then forge merge {item}"),
    "remote_branch": ("Forge could not delete the remote branch for {item}.",
                      "check the branch on GitHub, then forge merge {item}"),
}


TASK_IDEAS = "plans/ideas.md"

TASK = {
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

WORKER = {
    "merged": ("The pull request for {item} is already merged. Start a new fix for follow-up work.",
               'forge fix start "<why>" --done "<done when>"'),
    "no_checkout": ("{item} has no checkout here, so it hasn't been started.", "forge next"),
    "failed": ("The worker stopped with exit code {status}; its log is {log}.", "forge work {item}"),
    "claude_buffer": ("A Claude message exceeded the {limit} MiB buffer limit. "
                      "If the message contains an image, reduce the image size before you retry.",
                      "forge work {item}"),
    "no_turn": ("Claude ended without running a turn, so no worker ran; it may be waiting on a "
                "prompt such as a hooks review. Its log is {log}.",
                "forge doctor --fix, then forge work {item}"),
    "sdk": ("{problem}", "forge doctor --fix"),
    "claude_sdk": ("{problem}", "cd {top} && forge doctor --fix"),
    "turn": ("The Codex turn didn't complete: {why}; its log is {log}.", "forge work {item}"),
    "brief": ('"What changes for you" or "Done when" in the story doc of {item}\'s checkout isn\'t '
              "what story {key} approved, so Forge sends no brief from it.",
              "git -C {top} checkout {base} -- {doc}, commit it, then forge work {item}"),
    "empty_note": ("The --note text is empty.", 'forge work {item} --note "<text>"'),
    "question": ("The worker is waiting for an answer:\n{question}",
                 'forge work {item} --note "<answer>"'),
}
