"""Compatibility names for repository operations and the remaining workflow helpers."""
from __future__ import annotations

from typing import Any

from forge.workflows import repo_runtime as _runtime
from forge.workflows.repo_runtime import (  # noqa: F401 -- compatibility re-exports
    CACHES, CHOICES, CLAUDE_GRILL_DEFAULT, DEFAULTS, DESIGN_DEFAULTS, EXPLORE_DEFAULTS, FAMILIES,
    ITEM, KEYS, KINDS, LOCAL, NETWORK, REFUSALS, Refused, SIGNOFF, SUBAGENTS, SUBAGENT_DEFAULT,
    TEST_PATHS, VERSION, WORKER_DEFAULTS, WORK_BRANCH_REFS, __version__, _blob_lock, _common_path,
    _config_problem, _config_text, _immutable_git_read, _is_same_or_inside, _item_file,
    _land_command, _models_problem, _older, _pin, _sample_settings, _signoff_texts, _starts_work,
    _with_local, _work_branch, add_step, blob_bytes, blob_hash, blob_texts, checkout_changes,
    claude_output, claude_tokens, command_cache, command_fact, commit_log, commit_state, config,
    coordinator, current_branch, date_transitions, default_branch, default_config, design_models,
    fetch_tags, forge_dir, generated_files, git, grouped, is_prototype, land_fetch_recovery,
    leave_folder, merge_open, merge_setting, model_source, models, now, pytest_split, quote,
    read_blob, read_state, ready_path, record_event, record_progress, record_run, record_timing,
    refuse, replayed_tags, require_finished_merge, resolve_commit, review_settings, roadmap, root,
    route, run, run_release, sample_data, set_version, setting_sources, start_base, state_path,
    subagent_budget, test_place, transport, user_facing, uv_env, without_size_stop, work_log,
    worker, worker_family, worker_models, worker_step, write_state,
)


def __getattr__(name: str) -> Any:
    if name == "_command_cache":
        return _runtime.transport._command_cache
    if name == "resume_pin":
        from forge.workflows import pins

        return pins.resume_pin
    if name in ("_start_pin", "check_pin"):
        from forge.workflows import upgrade

        return getattr(upgrade, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
