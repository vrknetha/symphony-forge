# Forge agent efficiency baseline

## Tool names in Python conditions

The source commit is `b509b0c7e2ef2977cb1a285533b74cc514414e2e`. The command reads
tracked Python blobs from that commit. Run it from the repository root with Python 3.11.

The count includes tests for `if`, `elif`, `while` and `assert`, plus conditional
expressions, comprehension filters and match guards. Each syntax node contributes
one count per condition, even if several tool names occur in it. A name matches
regardless of case when its neighbors are outside ASCII letters and digits.
This includes identifiers such as `on_codex` and paths such as `.claude/agents/`.
The command scans the condition expression and excludes comments and branch bodies.
Add `--details` after `python3 -` to list the source line and expression for each match.

- **Direct selection and readiness.** In `src/forge/ask.py`, `family == "codex"`
  chooses a tool and `codex.sdk_problem(reuse=True)` checks its readiness.
- **Other explicit mentions.** The count also includes checks on paths, stored sessions
  and messages. For example, `src/forge/githooks.py` checks for `CLAUDE.md`,
  and `src/forge/land.py` calls `codex._try_lock` to take a lock.
- **Indirect checks.** A condition can act on a tool without naming it. For example,
  `src/forge/roles.py` checks `not any(installed.values())` after it checks for
  available tools. That condition is outside the explicit count.

| Scope | Conditions | Files |
| --- | ---: | ---: |
| Forge runtime (`src/forge/` outside templates) | 216 | 37 |
| Forge runtime, exact tool-name string literals only | 108 | 21 |
| All tracked Python, including tests and fixtures | 1,266 | 258 |

The draft reports 127 conditions in 23 files. The runtime literal count is
19 conditions and two files lower. The runtime name count is 89 conditions and
14 files higher. Neither scan reproduces the draft. Neon's estimate of more
than 220 is above the explicit runtime count. Broader rules could include
indirect checks, but neither earlier count comes with a command or a list of
conditions in the story. The exact difference remains unresolved. Use the
216 runtime name matches as the repeatable baseline, with the categories above
to judge which matches are relevant to the work.

```sh
python3 - <<'PY'
import ast
import re
import subprocess
import sys
from collections import Counter
tree = "b509b0c7e2ef2977cb1a285533b74cc514414e2e"
def git(*args):
    return subprocess.check_output(["git", *args])
names = re.compile(r"(?<![a-z0-9])(?:codex|claude|antigravity)(?![a-z0-9])", re.I)
totals = Counter()
exact = Counter()
for path in git("ls-tree", "-rz", "--name-only", tree).decode().split("\0"):
    if not path.endswith(".py"):
        continue
    source = git("show", f"{tree}:{path}")
    module = ast.parse(source, filename=path)
    for node in ast.walk(module):
        tests = ([node.test] if isinstance(node,(ast.If,ast.IfExp,ast.While,ast.Assert))
                 else node.ifs if isinstance(node,ast.comprehension)
                 else [node.guard] if isinstance(node,ast.match_case) and node.guard
                 else [])
        for test in tests:
            if any(isinstance(part, ast.Constant) and isinstance(part.value, str)
                   and part.value.lower() in {"codex", "claude", "antigravity"}
                   for part in ast.walk(test)):
                exact[path] += 1
            if names.search(ast.unparse(test)):
                totals[path] += 1
                if "--details" in sys.argv:
                    print(f"{path}:{test.lineno}: {ast.unparse(test)}")
for path, count in sorted(totals.items()):
    print(f"| `{path}` | {count} |")
runtime = {path: count for path, count in totals.items()
           if path.startswith("src/forge/") and not path.startswith("src/forge/templates/")}
print(f"All Python: {sum(totals.values())} conditions in {len(totals)} files")
print(f"Forge runtime: {sum(runtime.values())} conditions in {len(runtime)} files")
exact_runtime = {path: count for path, count in exact.items() if path in runtime}
print(f"Forge runtime, exact literals: {sum(exact_runtime.values())} conditions "
      f"in {len(exact_runtime)} files")
PY
```

<details>
<summary>Counts by file</summary>

| Python file | Conditions |
| --- | ---: |
| `src/forge/agychat.py` | 2 |
| `src/forge/approval.py` | 4 |
| `src/forge/ask.py` | 9 |
| `src/forge/autoreview.py` | 3 |
| `src/forge/board.py` | 6 |
| `src/forge/box_ssh.py` | 2 |
| `src/forge/checks.py` | 1 |
| `src/forge/close.py` | 3 |
| `src/forge/codex.py` | 12 |
| `src/forge/codex_turn.py` | 1 |
| `src/forge/contextsize.py` | 1 |
| `src/forge/doctor.py` | 21 |
| `src/forge/githooks.py` | 1 |
| `src/forge/github.py` | 2 |
| `src/forge/init.py` | 6 |
| `src/forge/intake.py` | 8 |
| `src/forge/land.py` | 3 |
| `src/forge/machine.py` | 9 |
| `src/forge/merge.py` | 2 |
| `src/forge/migrate.py` | 4 |
| `src/forge/native.py` | 10 |
| `src/forge/owner_choices.py` | 1 |
| `src/forge/planrun.py` | 4 |
| `src/forge/records.py` | 1 |
| `src/forge/repo.py` | 6 |
| `src/forge/review.py` | 5 |
| `src/forge/review_process.py` | 1 |
| `src/forge/review_retry.py` | 6 |
| `src/forge/roles.py` | 16 |
| `src/forge/runner.py` | 7 |
| `src/forge/spotted.py` | 1 |
| `src/forge/stops.py` | 3 |
| `src/forge/story.py` | 17 |
| `src/forge/sync.py` | 8 |
| `src/forge/task.py` | 6 |
| `src/forge/upgrade.py` | 6 |
| `src/forge/worker.py` | 18 |
| `tests/conftest.py` | 2 |
| `tests/fixtures/forge-v1.2.2/src/forge/approval.py` | 1 |
| `tests/fixtures/forge-v1.2.2/src/forge/close.py` | 1 |
| `tests/fixtures/forge-v1.2.2/src/forge/doctor.py` | 5 |
| `tests/fixtures/forge-v1.2.2/src/forge/githooks.py` | 1 |
| `tests/fixtures/forge-v1.2.2/src/forge/nextstep.py` | 1 |
| `tests/fixtures/forge-v1.2.2/src/forge/repo.py` | 1 |
| `tests/fixtures/forge-v1.2.2/src/forge/review.py` | 4 |
| `tests/fixtures/forge-v1.2.2/src/forge/roles.py` | 3 |
| `tests/fixtures/forge-v1.2.2/src/forge/story.py` | 4 |
| `tests/fixtures/forge-v1.2.2/src/forge/worker.py` | 11 |
| `tests/fixtures/forge-v1.2.45/upgrade.py` | 1 |
| `tests/fixtures/pr-check-before-branch-diff/close.py` | 1 |
| `tests/fixtures/pr-check-before-branch-diff/review.py` | 4 |
| `tests/stubs/claude_agent_sdk.py` | 8 |
| `tests/test_after_another_story_task.py` | 1 |
| `tests/test_aha_review.py` | 6 |
| `tests/test_antigravity_approval.py` | 5 |
| `tests/test_antigravity_build.py` | 16 |
| `tests/test_antigravity_chat.py` | 9 |
| `tests/test_antigravity_guard.py` | 3 |
| `tests/test_antigravity_native.py` | 3 |
| `tests/test_antigravity_review.py` | 7 |
| `tests/test_antigravity_setup.py` | 16 |
| `tests/test_approval.py` | 1 |
| `tests/test_ask_command.py` | 30 |
| `tests/test_ask_effort.py` | 1 |
| `tests/test_board.py` | 1 |
| `tests/test_board_dependency_timelines.py` | 2 |
| `tests/test_board_graph.py` | 1 |
| `tests/test_board_runway.py` | 1 |
| `tests/test_builders_edits_need_no_new_read.py` | 1 |
| `tests/test_busy_codex_conversation.py` | 2 |
| `tests/test_chat_bindings_follow_current_branch.py` | 2 |
| `tests/test_chatview_attach.py` | 4 |
| `tests/test_chatview_start.py` | 9 |
| `tests/test_checkout_forge_for_land_and_hooks.py` | 1 |
| `tests/test_claude_agent_sdk_smoke.py` | 1 |
| `tests/test_claude_diagnostic_model_defaults.py` | 2 |
| `tests/test_claude_implementation_defaults.py` | 15 |
| `tests/test_claude_sign_in.py` | 5 |
| `tests/test_claude_subagent_defaults.py` | 3 |
| `tests/test_claude_subagents.py` | 6 |
| `tests/test_claude_worker_recovery.py` | 2 |
| `tests/test_client_rules_apply_to_every_repo.py` | 1 |
| `tests/test_close.py` | 4 |
| `tests/test_close_reviews_only_product_changes.py` | 1 |
| `tests/test_close_waits_for_review_loop_choice.py` | 2 |
| `tests/test_codex_capacity_recovery.py` | 2 |
| `tests/test_codex_fast_when_work_waits.py` | 4 |
| `tests/test_codex_model_upgrade_notice.py` | 2 |
| `tests/test_codex_project_paths_and_pr_links.py` | 2 |
| `tests/test_codex_reader.py` | 8 |
| `tests/test_codex_record.py` | 10 |
| `tests/test_codex_record_retry.py` | 4 |
| `tests/test_codex_registered_roles.py` | 3 |
| `tests/test_codex_resume.py` | 7 |
| `tests/test_codex_review_defaults.py` | 2 |
| `tests/test_codex_runs_without_fast_by_default.py` | 8 |
| `tests/test_codex_setup.py` | 7 |
| `tests/test_codex_turn_speed_receipts.py` | 1 |
| `tests/test_codex_turns_trust_forge_hooks.py` | 3 |
| `tests/test_codex_worker.py` | 12 |
| `tests/test_contracts.py` | 7 |
| `tests/test_coordinating_session_retry.py` | 2 |
| `tests/test_design_context.py` | 2 |
| `tests/test_design_docs.py` | 13 |
| `tests/test_design_first.py` | 1 |
| `tests/test_design_models.py` | 2 |
| `tests/test_design_redraw_keeps_approval.py` | 1 |
| `tests/test_design_route.py` | 33 |
| `tests/test_desktop_pane_finds_installed_forge.py` | 5 |
| `tests/test_doctor_fix.py` | 5 |
| `tests/test_doctor_fix_files.py` | 12 |
| `tests/test_doctor_preserves_rules_outside_forge_block.py` | 4 |
| `tests/test_doctor_reports_only_used_worker_speed.py` | 4 |
| `tests/test_effort_change_keeps_conversation.py` | 1 |
| `tests/test_effort_defaults.py` | 5 |
| `tests/test_effort_ladder.py` | 27 |
| `tests/test_effort_records.py` | 4 |
| `tests/test_feature_remove.py` | 1 |
| `tests/test_file_helpers_wait_out_a_locked_file.py` | 1 |
| `tests/test_fix_a_codex_turn_that_fails_because_the_mode.py` | 3 |
| `tests/test_fix_both_ui_skills.py` | 1 |
| `tests/test_fix_claude_code_sessions_in_client_repos_ask.py` | 1 |
| `tests/test_fix_claude_workers_start_a_fresh_session_eve.py` | 3 |
| `tests/test_fix_codex_config_full_access.py` | 3 |
| `tests/test_fix_codex_test_home.py` | 2 |
| `tests/test_fix_codex_worker_turns_decline_every_approva.py` | 2 |
| `tests/test_fix_every_fix_round_resends_the_whole_worker.py` | 1 |
| `tests/test_fix_forge_records_no_timings_so_nobody_can_t.py` | 2 |
| `tests/test_fix_forge_s_questions_and_story_docs_are_har.py` | 1 |
| `tests/test_fix_gpt_6_1_sol_is_out_and_about_40_cheaper.py` | 7 |
| `tests/test_fix_hooks_find_forge_in_uv_tool_folder.py` | 1 |
| `tests/test_fix_macos_app_server.py` | 1 |
| `tests/test_fix_new_repos_get_claude_as_their_worker_by.py` | 3 |
| `tests/test_fix_plain_english_skill.py` | 2 |
| `tests/test_fix_plan_reads_capped.py` | 1 |
| `tests/test_fix_reviews_always_run_on_codex_so_a_team_wi.py` | 3 |
| `tests/test_fix_reviews_and_reads_record_their_cost.py` | 4 |
| `tests/test_fix_routing.py` | 4 |
| `tests/test_fix_settings_from_main.py` | 2 |
| `tests/test_fix_the_owner_moved_this_repo_s_workers_from.py` | 9 |
| `tests/test_fix_two_process_tests_fail_intermittently_on.py` | 1 |
| `tests/test_fix_upgrade_untracked_hooks.py` | 2 |
| `tests/test_forge_writes_both_agents_md_and_claude_m.py` | 5 |
| `tests/test_git_process_ceiling.py` | 1 |
| `tests/test_handback_message_retry.py` | 2 |
| `tests/test_host_setup.py` | 7 |
| `tests/test_init_uses_signed_in_tools.py` | 5 |
| `tests/test_item_builder_choice.py` | 17 |
| `tests/test_item_reviewer_choice.py` | 5 |
| `tests/test_journey_next.py` | 4 |
| `tests/test_known_findings_need_a_repair.py` | 1 |
| `tests/test_land.py` | 1 |
| `tests/test_land_builds_before_merge.py` | 2 |
| `tests/test_land_checks.py` | 2 |
| `tests/test_land_recovers_routine_stops.py` | 2 |
| `tests/test_lanes_agents.py` | 4 |
| `tests/test_lanes_ci.py` | 2 |
| `tests/test_lanes_tests.py` | 3 |
| `tests/test_lanes_view.py` | 7 |
| `tests/test_live_adopt.py` | 3 |
| `tests/test_live_skill.py` | 1 |
| `tests/test_live_stage.py` | 5 |
| `tests/test_live_status.py` | 17 |
| `tests/test_machine_views.py` | 1 |
| `tests/test_merge_command.py` | 1 |
| `tests/test_merge_enable.py` | 1 |
| `tests/test_merge_enable_requires_an_external_terminal.py` | 1 |
| `tests/test_migrate.py` | 4 |
| `tests/test_mod_install.py` | 3 |
| `tests/test_mod_sync.py` | 10 |
| `tests/test_models_per_family.py` | 6 |
| `tests/test_next.py` | 4 |
| `tests/test_next_names_a_failed_scheduled_run.py` | 1 |
| `tests/test_next_never_waits_for_itself.py` | 1 |
| `tests/test_next_warns_about_other_coordinators.py` | 4 |
| `tests/test_no_plugin.py` | 3 |
| `tests/test_one_plan_guide.py` | 1 |
| `tests/test_outside_scope_and_runtime_tests.py` | 1 |
| `tests/test_owner_list_reaches_chats.py` | 1 |
| `tests/test_pane_decision_and_test_output.py` | 2 |
| `tests/test_pane_session.py` | 4 |
| `tests/test_parallel_planning.py` | 2 |
| `tests/test_personal_reader_sdk.py` | 4 |
| `tests/test_personal_worker_choice.py` | 14 |
| `tests/test_plan_edits_on_the_default_branch.py` | 2 |
| `tests/test_plan_read_names_shared_files.py` | 2 |
| `tests/test_proto_signoff.py` | 1 |
| `tests/test_prototype_build.py` | 2 |
| `tests/test_prototype_build_worker.py` | 2 |
| `tests/test_queue_land_all.py` | 1 |
| `tests/test_read_only_model_selection.py` | 9 |
| `tests/test_readloop_gates.py` | 4 |
| `tests/test_readloop_rounds.py` | 27 |
| `tests/test_reviewchoice_skip.py` | 1 |
| `tests/test_reviewchoice_words.py` | 1 |
| `tests/test_reviews_receive_done_when_proof.py` | 1 |
| `tests/test_reviews_use_repository_tool.py` | 1 |
| `tests/test_round_usage_totals.py` | 2 |
| `tests/test_run_records.py` | 7 |
| `tests/test_runner_moves_approved_work_to_merge.py` | 7 |
| `tests/test_runner_plans_a_story_to_approval.py` | 2 |
| `tests/test_runner_restart_repeats_nothing.py` | 3 |
| `tests/test_runner_stops_one_item_and_tells_the_owner.py` | 1 |
| `tests/test_sales_checklist.py` | 1 |
| `tests/test_sales_install.py` | 7 |
| `tests/test_sdk_cache_publication.py` | 5 |
| `tests/test_sdk_probe_reports_silent_process_failures.py` | 1 |
| `tests/test_security_audit_skill.py` | 1 |
| `tests/test_setup.py` | 17 |
| `tests/test_shortplan_docs.py` | 6 |
| `tests/test_signoff_refuses_the_old_review_model.py` | 2 |
| `tests/test_signoff_reuse.py` | 8 |
| `tests/test_source_split_workers.py` | 4 |
| `tests/test_spec_chat_upgrade_amendment.py` | 2 |
| `tests/test_split_ships.py` | 2 |
| `tests/test_splitreview_plan.py` | 1 |
| `tests/test_spotted.py` | 1 |
| `tests/test_stack_status.py` | 1 |
| `tests/test_standards.py` | 1 |
| `tests/test_start_uses_builder_explorer.py` | 11 |
| `tests/test_steer_resume.py` | 3 |
| `tests/test_story.py` | 1 |
| `tests/test_story_hold.py` | 2 |
| `tests/test_story_reads_limit_done_when_items.py` | 2 |
| `tests/test_story_without_a_spec.py` | 2 |
| `tests/test_stuck_worker_asks.py` | 7 |
| `tests/test_subagent_roles.py` | 13 |
| `tests/test_sync_drops_a_claude_md_whose_lines_moved_to_agents_md.py` | 1 |
| `tests/test_sync_in_any_worktree.py` | 1 |
| `tests/test_sync_moves_claude_md_into_agents_md.py` | 6 |
| `tests/test_sync_not_blocked_by_other_runs.py` | 2 |
| `tests/test_sync_preserved_spec_chats.py` | 2 |
| `tests/test_sync_preserves_task_pin.py` | 1 |
| `tests/test_theme_guide.py` | 1 |
| `tests/test_thinreview_family.py` | 8 |
| `tests/test_thinreview_reads.py` | 1 |
| `tests/test_tools_agent_sdk.py` | 17 |
| `tests/test_tools_guide.py` | 3 |
| `tests/test_tools_missing.py` | 13 |
| `tests/test_tools_native_reads.py` | 8 |
| `tests/test_tools_native_work.py` | 13 |
| `tests/test_tools_questions.py` | 1 |
| `tests/test_tools_reviews.py` | 3 |
| `tests/test_tools_session_hold.py` | 4 |
| `tests/test_tools_setting.py` | 18 |
| `tests/test_upgrade_command.py` | 4 |
| `tests/test_upgrade_files_agree.py` | 1 |
| `tests/test_upgrade_proof_reaches_review.py` | 1 |
| `tests/test_upgrade_synced.py` | 4 |
| `tests/test_upgrade_to_installed_release.py` | 3 |
| `tests/test_upgrade_updates_agent_tools.py` | 5 |
| `tests/test_which_worker_builds.py` | 43 |
| `tests/test_windows_checklist_reaches_workers.py` | 1 |
| `tests/test_work_starts_fresh.py` | 2 |
| `tests/test_worker.py` | 2 |
| `tests/test_worker_and_reader_chats_survive_rounds.py` | 59 |
| `tests/test_worker_approval_requests.py` | 1 |
| `tests/test_workers_delegate_independent_work.py` | 3 |

</details>

## Historical release-note review

The round-one Antigravity review for `the-v1-2-58-release-notes-miss-the-main`
completed at `2026-12-06T18:10:59.282957+00:00`. Run
`0f10cd32-6ca8-49a2-a857-a21a4bc49d26` used `gemini-4-neon` at high effort.

| Input tokens | Cached input tokens (part of input) | Output tokens |
| ---: | ---: | ---: |
| 898,649 | 807,438 | 9,309 |

The next review result at `2026-12-06T18:11:00.712760+00:00` was clean with zero
findings. Its head was `a33dbc905c83085f8248883a38e2088789ceb177`.

Run both Git commands from the repository root. The first shows two paths.
The second shows the three added release-note bullets.

```sh
git diff --name-status 8af97a9331167ca02a337fca88ae6e636ef5bc43 a33dbc905c83085f8248883a38e2088789ceb177
git diff 8af97a9331167ca02a337fca88ae6e636ef5bc43 a33dbc905c83085f8248883a38e2088789ceb177 -- src/forge/release-notes/v1.2.58.md
```

```text
A       .factory/fixes/the-v1-2-58-release-notes-miss-the-main.json
M       src/forge/release-notes/v1.2.58.md
```

Run the command below in the original repository with access to the shared
Forge event log. It prints the review identity and usage fields.

```sh
python3 - <<'PY'
import json
import subprocess
from pathlib import Path

common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], text=True).strip()
run = "0f10cd32-6ca8-49a2-a857-a21a4bc49d26"
item = "the-v1-2-58-release-notes-miss-the-main"
head = "a33dbc905c83085f8248883a38e2088789ceb177"
with (Path(common) / "forge/events.jsonl").open(encoding="utf-8") as events:
    rows = (json.loads(line) for line in events)
    end = next(row for row in rows if row.get("event") == "run end"
               and row.get("run_id") == run and row.get("item") == item)
    result = next(row for row in rows if row.get("event") == "review result"
                  and row.get("commit") == head and row.get("item") == item
                  and row.get("round") == end["round"])
for row, fields in (
    (end, "event run_id at outcome family round model effort input_tokens cached_input_tokens output_tokens"),
    (result, "event at outcome commit round"),
):
    print({field: row[field] for field in fields.split()})
print("Findings:", len(result["findings"]))
PY
```
