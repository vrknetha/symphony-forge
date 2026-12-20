"""Shared refusal tables imported across workflow layers (acyclic leaf)."""
from __future__ import annotations

from forge.workflows import merge_checks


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
    **merge_checks.REFUSALS,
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
    "red_default": merge_checks.REFUSALS["red_default"],
    "disabled": ("forge merge is disabled by merge = \"human\" in the default branch's forge.toml.",
                 "the repo owner runs forge merge enable in their own terminal"),
    "owner_only": ("Only the repo owner switches on agent merges, on {default}, from a terminal outside Claude Code or Codex.", "the repo owner runs forge merge enable on {default} in a terminal outside Claude Code or Codex"),
    "enabled": ("The default branch's forge.toml already lets the agent merge.", "forge next"),
    "taken": ("The fix let-the-agent-merge holds other work, so Forge left it alone.", "finish or remove that fix, then forge merge enable"),
    "owner_merges": ("{item} changes the merge setting in forge.toml, so only the repo owner merges its pull request.", "the repo owner merges its pull request, then forge next"),
    "not_ready": ("Forge has no clean ready record for {item}.", "forge close {item}"),
    "docs_stale": ("The mechanical review for {item} is no longer valid: {problem}", "forge close {item}"),
    "changed": ("The pull request's head changed since Forge recorded {item} ready.", "forge close {item}"),
    "retest_failed": merge_checks.REFUSALS["retest_failed"],
    "dirty_retest": merge_checks.REFUSALS["dirty_retest"],
    "pr": ("Forge needs an open pull request for {item} targeting {default} from {branch}.",
           "open or correct its pull request, then forge close {item}"),
    "draft": ("The pull request for {item} is a draft, so GitHub cannot merge it.",
              "mark the pull request ready for review, then forge merge {item}"),
    "queue_removed": ("GitHub removed the pull request after its queue checks failed: {url}.",
                      "open the pull request timeline, fix the failure, then run forge close {item}"),
    "merge_failed": ("GitHub did not merge the pull request for {item}: {reason}.", "check the pull request, then forge merge {item}"),
    "pending": merge_checks.REFUSALS["pending"],
    "stacked": ("{item} builds on {base}, which hasn't merged yet.", "forge merge {base}"),
    "retarget": ("Forge could not point {other}'s pull request at {default}, so it kept {item}'s branch.",
                 "check that pull request, then forge merge {item}"),
    "remote_branch": ("Forge could not delete the remote branch for {item}.",
                      "check the branch on GitHub, then forge merge {item}"),
}

