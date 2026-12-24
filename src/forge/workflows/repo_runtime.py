"""Workflow runtime re-exports for repository, state, run, event, and pin helpers (no upgrade)."""
from __future__ import annotations

from typing import Any

from forge import __version__ as __version__
from forge.git import transport as transport
from forge.git.git_objects import blob_hash as blob_hash, commit_log as commit_log
from forge.git.item_records import (
    _item_file as _item_file, _work_branch as _work_branch, commit_state as commit_state,
    read_state as read_state, ready_path as ready_path, roadmap as roadmap, write_state as write_state,
)
from forge.git.settings import (
    _config_text as _config_text, _pin as _pin, _sample_settings as _sample_settings,
    _signoff_texts as _signoff_texts, _with_local as _with_local, config as config,
    default_config as default_config, grouped as grouped, is_prototype as is_prototype,
    merge_setting as merge_setting, pytest_split as pytest_split, review_settings as review_settings,
    sample_data as sample_data, set_version as set_version,
)
from forge.git.transport import (
    CACHES as CACHES, NETWORK as NETWORK, TEST_PATHS as TEST_PATHS, WORK_BRANCH_REFS as WORK_BRANCH_REFS,
    _blob_lock as _blob_lock, _common_path as _common_path, _immutable_git_read as _immutable_git_read,
    _land_command as _land_command, blob_bytes as blob_bytes, blob_texts as blob_texts,
    checkout_changes as checkout_changes, command_cache as command_cache, command_fact as command_fact,
    current_branch as current_branch, default_branch as default_branch, fetch_tags as fetch_tags,
    forge_dir as forge_dir, generated_files as generated_files, git as git,
    land_fetch_recovery as land_fetch_recovery, merge_open as merge_open, quote as quote,
    read_blob as read_blob, replayed_tags as replayed_tags, require_finished_merge as require_finished_merge,
    resolve_commit as resolve_commit, root as root,
)
from forge.state import Refused as Refused, refuse as refuse
from forge.state.item_records import (
    ITEM as ITEM, add_step as add_step, date_transitions as date_transitions, now as now,
    state_path as state_path, without_size_stop as without_size_stop,
)
from forge.state.settings import (
    CHOICES as CHOICES, CLAUDE_GRILL_DEFAULT as CLAUDE_GRILL_DEFAULT, DEFAULTS as DEFAULTS,
    DESIGN_DEFAULTS as DESIGN_DEFAULTS, EXPLORE_DEFAULTS as EXPLORE_DEFAULTS, FAMILIES as FAMILIES,
    KEYS as KEYS, KINDS as KINDS, LOCAL as LOCAL, REFUSALS as REFUSALS, SIGNOFF as SIGNOFF,
    SUBAGENTS as SUBAGENTS, SUBAGENT_DEFAULT as SUBAGENT_DEFAULT, VERSION as VERSION,
    WORKER_DEFAULTS as WORKER_DEFAULTS, _config_problem as _config_problem, _models_problem as _models_problem,
    design_models as design_models, model_source as model_source, models as models,
    setting_sources as setting_sources, subagent_budget as subagent_budget, test_place as test_place,
    user_facing as user_facing, worker as worker, worker_family as worker_family, worker_models as worker_models,
)
from forge.workflows.event_log import (
    record_event as record_event, record_progress as record_progress, record_run as record_run,
    record_timing as record_timing, work_log as work_log,
)
from forge.workflows.pins import (
    _older as _older, _starts_work as _starts_work, run_release as run_release,
    start_base as start_base, uv_env as uv_env,
)
from forge.workflows.run_records import (
    _is_same_or_inside as _is_same_or_inside, claude_output as claude_output,
    claude_tokens as claude_tokens, coordinator as coordinator, leave_folder as leave_folder,
    route as route, run as run, worker_step as worker_step,
)


def __getattr__(name: str) -> Any:
    if name == "_command_cache":
        return transport._command_cache
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
