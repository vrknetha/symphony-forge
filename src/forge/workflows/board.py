"""`forge board`: public entry points and shared board helpers.

The shared read helpers and Git cache live in `board_reads.py`, the `machine_board`
snapshot builder lives in `board_item_time.py`, and `COMMANDS`, `board`, and the live
HTTP server live in `board_server.py`. All original names are re-exported here with
identical object identity.
"""
from __future__ import annotations

from forge.workflows.board_item_time import machine_board
from forge.workflows.board_reads import (
    CHECK_DATE,
    FORGE_FILES,
    PREFIXES,
    STATE,
    STATUS,
    Item,
    _GIT_CACHE,
    _GIT_CACHE_LOCK,
    _blob_texts,
    _checks,
    _copies,
    _day,
    _display_names,
    _event_history,
    _green_at,
    _item_readiness,
    _machine_history,
    _machine_prs,
    _native_round,
    _numbers,
    _numbers_prs,
    _parsed_time,
    _read,
    _read_rounds,
    _report_config,
    _review_ref,
    _rollup,
    _stage_seconds,
    _starters,
    _step,
    _steps,
    _task,
    _times,
    _took,
    _when,
    active_runs,
    at_ref,
    invalidate_git_cache,
    landed_history_facts,
    numbers_line,
    person_waits,
    read_ref_snapshot,
    remote_state,
    repo_root,
    review_ref,
    stopped_worker,
    wait_records,
)
from forge.workflows.board_server import board

COMMANDS = [{
    "words": "board", "run": "board", "changes_state": False,
    "help": "Open the live board page on this computer",
    "args": [(('--json',), {"action": "store_true", "help": "Print the machine view"}),
             (('--out',), {"metavar": "PATH", "help": "write every item's facts here as JSON instead"})],
    "position": 60,
    "listing": "| `forge board` | Opens the live board page on this computer; stops after 30 minutes with no page open or Ctrl-C (`--out <path>` writes every item's facts as JSON instead) |",
}]

__all__ = [
    "CHECK_DATE", "COMMANDS", "FORGE_FILES", "PREFIXES", "STATE", "STATUS", "Item",
    "_GIT_CACHE", "_GIT_CACHE_LOCK", "_blob_texts", "_checks", "_copies", "_day",
    "_display_names", "_event_history", "_green_at", "_item_readiness",
    "_machine_history", "_machine_prs", "_native_round", "_numbers", "_numbers_prs",
    "_parsed_time", "_read", "_read_rounds", "_report_config", "_review_ref",
    "_rollup", "_stage_seconds", "_starters", "_step", "_steps", "_task", "_times",
    "_took", "_when", "active_runs", "at_ref", "board", "invalidate_git_cache",
    "landed_history_facts", "machine_board", "numbers_line", "person_waits",
    "read_ref_snapshot", "remote_state", "repo_root", "review_ref", "stopped_worker",
    "wait_records",
]
