"""Compatibility names for repository operations and the remaining workflow helpers."""
from __future__ import annotations

from typing import Any

from forge import __version__
from forge.git import transport
from forge.git.git_objects import blob_hash, commit_log
from forge.git.item_records import _item_file, _work_branch, commit_state, read_state, ready_path, roadmap, write_state
from forge.git.settings import (
    _config_text, _pin, _sample_settings, _signoff_texts, _with_local, config, default_config,
    grouped, is_prototype, merge_setting, pytest_split, review_settings, sample_data, set_version,
)
from forge.git.transport import (
    CACHES, NETWORK, TEST_PATHS, WORK_BRANCH_REFS, _blob_lock, _common_path, _immutable_git_read,
    _land_command, blob_bytes, blob_texts, checkout_changes, command_cache, command_fact, current_branch,
    default_branch, fetch_tags, forge_dir, generated_files, git, land_fetch_recovery, merge_open, quote,
    read_blob, replayed_tags, require_finished_merge, resolve_commit, root,
)
from forge.state import Refused, refuse
from forge.state.item_records import ITEM, add_step, date_transitions, now, state_path, without_size_stop
from forge.state.settings import (
    CHOICES, CLAUDE_GRILL_DEFAULT, DEFAULTS, DESIGN_DEFAULTS, EXPLORE_DEFAULTS, FAMILIES, KEYS, KINDS,
    LOCAL, REFUSALS, SIGNOFF, SUBAGENTS, SUBAGENT_DEFAULT, VERSION, WORKER_DEFAULTS, _config_problem,
    _models_problem, design_models, model_source, models, setting_sources, subagent_budget, test_place,
    user_facing, worker, worker_family, worker_models,
)
from forge.workflows.run_records import (
    _is_same_or_inside, claude_output, claude_tokens, coordinator, leave_folder, route, run, worker_step,
)


def __getattr__(name: str) -> Any:
    if name == "_command_cache":
        return transport._command_cache
    if name in ("work_log", "record_timing", "record_event", "record_progress", "record_run"):
        from forge.workflows import event_log
        return getattr(event_log, name)
    if name in ("start_base", "_starts_work", "run_release", "uv_env", "_older"):
        from forge.workflows import pins
        return getattr(pins, name)
    if name in ("_start_pin", "check_pin", "resume_pin"):
        from forge.workflows import upgrade
        return getattr(upgrade, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
