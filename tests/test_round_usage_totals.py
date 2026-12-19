"""Round receipts count both model responses, including a resumed conversation.

Command-boundary coverage of src/forge/codex_turn.py and src/forge/codex.py.
"""
import json
import subprocess
import sys

import pytest

from conftest import ROOT, _install
from test_close import env, report  # noqa: F401
from test_codex_worker import _codex_repo, sdk_data  # noqa: F401
from test_fix_reviews_and_reads_record_their_cost import CODEX, CLAUDE, HELPER, run_end
from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
from test_read_only_model_selection import _sdk
from test_run_records import configure
from test_story import DOC, new_story, setup

STORY = "round-token-totals"
TOKEN_FIELDS = (
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_5m_tokens",
    "cache_write_1h_tokens",
    "cache_write_tokens",
    "output_tokens",
    "reasoning_tokens",
)


def usage_attempts(repo, item):
    """Merge 'usage attempt' event-log rows by attempt_id, matching the receipt contract."""
    path = repo.path / ".git/forge/events.jsonl"
    if not path.is_file():
        return []
    merged = {}
    for line in path.read_text("utf-8").splitlines():
        row = json.loads(line)
        if row.get("event") != "usage attempt" or row.get("item") != item:
            continue
        aid = row["attempt_id"]
        if aid not in merged:
            merged[aid] = dict(row)
        else:
            current = merged[aid]
            for key, value in row.items():
                if key in TOKEN_FIELDS:
                    if value is not None:
                        current[key] = value
                elif key == "billing":
                    if value != "unknown":
                        current[key] = value
                elif value is not None:
                    current[key] = value
    return list(merged.values())


def has_usage(receipt):
    return any(type(receipt.get(field)) is int for field in TOKEN_FIELDS)


def two_responses(repo):
    # The provider's `last` describes one model response; `total` includes earlier
    # responses and earlier rounds. Repeated snapshots must not count twice.
    source = (ROOT / 'tests/stubs/codex-app-server').read_text('utf-8')
    start = source.index('        last = {"inputTokens"')
    end = source.index('    turn = {', start)
    source = source[:start] + '''        prior = json.loads(os.environ.get("ROUND_PRIOR", "{}"))
        if prior:
            notify("thread/tokenUsage/updated", threadId=THREAD, turnId=TURN,
                   tokenUsage={"last": prior, "total": prior})
        for last, total in (
            ((100, 50, 10, 4), (100, 50, 10, 4)),
            ((200, 80, 30, 6), (300, 130, 40, 10)),
            ((200, 80, 30, 6), (300, 130, 40, 10))):
            keys = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens")
            last = dict(zip(keys, last))
            total = {key: value + prior.get(key, 0) for key, value in zip(keys, total)}
            last["totalTokens"] = last["inputTokens"] + last["outputTokens"]
            total["totalTokens"] = total["inputTokens"] + total["outputTokens"]
            notify("thread/tokenUsage/updated", threadId=THREAD, turnId=TURN,
                   tokenUsage={"last": last, "total": total})
        os.environ["ROUND_PRIOR"] = json.dumps(total)
''' + source[end:]
    source = source.replace('if method == "thread/resume":',
                            'if method == "thread/resume":\n'
                            '            old = {key: 10000 for key in ("inputTokens", "cachedInputTokens",\n'
                            '                "outputTokens", "reasoningOutputTokens", "totalTokens")}\n'
                            '            os.environ["ROUND_PRIOR"] = json.dumps(old)\n'
                            '            notify("thread/tokenUsage/updated", threadId=THREAD,\n'
                            '                turnId="previous-turn", tokenUsage={"last": old, "total": old})')
    source = source.replace('def main():', 'def main():\n    global TURN').replace(
        'turns += 1', 'turns += 1\n            TURN = "turn-stub-" + str(turns)')
    _install(repo.bin, 'codex-app-server', source)


@pytest.mark.parametrize('family,kind', [
    ('codex', 'worker'), ('codex', 'read'), ('codex', 'review'),
    ('claude', 'worker'), ('claude', 'read'), ('claude', 'review'),
    ('codex', 'worker_retry'),
])
def test_1_round_records_total_input_cached_output_and_reasoning_tokens(
        env, monkeypatch, request, tmp_path, family, kind):
    # Existing receipt tests exercise only one response per provider run. This
    # command-boundary regression supplies provider facts, never Forge receipts.
    env.repo.enable_claude_sdk()
    repo = env.repo
    if kind == 'review':
        helper = HELPER.format(python=sys.executable, report=report())
        if family == 'codex':
            (tmp_path / 'autoreview/scripts/autoreview').write_text(helper, 'utf-8')
            source = CODEX.format(python=sys.executable).replace(
                'print(json.dumps(event), flush=True)',
                'if event["type"] == "turn.completed":\n'
                '        print(json.dumps({"type": "turn.completed", "usage": {\n'
                '            "input_tokens": 100, "cached_input_tokens": 50,\n'
                '            "output_tokens": 10, "reasoning_output_tokens": 4}}), flush=True)\n'
                '    print(json.dumps(event), flush=True)')
            _install(repo.bin, 'codex', source)
            expected = (1800, 1200, 240, 80)
        else:
            _claude_only(tmp_path, monkeypatch, repo.bin, helper)
            _install(repo.bin, 'claude', CLAUDE.format(python=sys.executable))
            expected = (1800, 1600, 240, None)
        item, _ = env.start_fix()
        result = repo.forge('close', item)
        assert result.returncode == 0, result.stdout + result.stderr
        end = run_end(repo, 'review')
    elif family == 'codex':
        request.getfixturevalue('claude_session')
        if kind.startswith('worker'):
            _codex_repo(repo, monkeypatch, request.getfixturevalue('sdk_data'))
            command = ('work', 'BOARD/PAGE')
            if kind == 'worker_retry':
                monkeypatch.setenv('STUB_CODEX_OVERLOADED', '1')
                monkeypatch.setenv('FORGE_CODEX_RETRY_WAIT', '0')
        else:
            setup(repo)
            where = new_story(repo, 'SHOP')
            (where / 'plans/SHOP.md').write_text(DOC, 'utf-8')
            config = where / 'forge.toml'
            config.write_text(config.read_text('utf-8') +
                              '\n[models.grill.codex]\nmodel = "gpt-6-sol"\neffort = "high"\n',
                              'utf-8')
            _sdk(repo, monkeypatch, request.getfixturevalue('sdk_data'), repo.path)
            monkeypatch.setenv('STUB_CODEX_TEXT', 'No findings.')
            command = ('read', 'SHOP')
        two_responses(repo)
        monkeypatch.setenv('STUB_CODEX_ACCOUNT', 'plan' if kind == 'read' else 'api_key')
        item_key = 'BOARD/PAGE' if kind.startswith('worker') else 'SHOP'
        expected_activity = 'build' if kind.startswith('worker') else 'read'
        expected_billing = 'plan' if kind == 'read' else 'api_key'
        # The second round resumes a conversation with earlier token use.
        for round_index in range(1, 3):
            result = repo.forge(*command)
            assert result.returncode == 0, result.stdout + result.stderr
            end = run_end(repo, 'work' if kind.startswith('worker') else 'read')
            assert tuple(end[key] for key in (
                'input_tokens', 'cached_input_tokens', 'output_tokens',
                'reasoning_output_tokens')) == ((600, 260, 80, 20) if kind == 'worker_retry'
                                                else (300, 130, 40, 10))
            receipts = usage_attempts(repo, item_key)
            per_round = 2 if kind == 'worker_retry' else 1
            assert len(receipts) == round_index * per_round
            latest = receipts[-per_round:]
            for receipt in latest:
                assert receipt['activity'] == expected_activity
                assert receipt['billing'] == expected_billing
                assert receipt['run_id'] == end['run_id']
                assert receipt['starter']
                assert receipt['model']
                assert receipt['started_at'] and receipt['ended_at']
                assert receipt['duration_seconds'] is not None and receipt['duration_seconds'] >= 0
                assert tuple(receipt[f] for f in TOKEN_FIELDS) == (170, 130, None, None, None, 40, 10)
            if kind == 'worker_retry':
                assert [r['status'] for r in latest] == ['failed', 'completed']
                assert [r['role'] for r in latest] == ['primary', 'retry']
            assert sum(r['uncached_input_tokens'] for r in receipts) == 170 * round_index * per_round
            assert sum(r['cache_read_tokens'] for r in receipts) == 130 * round_index * per_round
            assert sum(r['output_tokens'] for r in receipts) == 40 * round_index * per_round
            assert sum(r['reasoning_tokens'] for r in receipts) == 10 * round_index * per_round
        return
    else:
        # Claude emits one cumulative ResultMessage after its two model turns.
        sdk = repo.bin / 'claude_agent_sdk/__init__.py'
        source = sdk.read_text('utf-8').replace(
            'yield ResultMessage(session_id=session, result=os.environ.get(',
            'yield AssistantMessage([TextBlock("Second response")], options.model)\n'
            '    yield ResultMessage(num_turns=2, session_id=session, usage={\n'
            '        "input_tokens": 30, "cache_read_input_tokens": 130,\n'
            '        "cache_creation_input_tokens": 140, "output_tokens": 40},\n'
            '        result=os.environ.get(')
        sdk.write_text(source, 'utf-8')
        if kind == 'worker':
            configure(env)
            item, _ = env.start_fix()
            result = repo.forge('work', item)
        else:
            setup(repo)
            where = new_story(repo, 'SHOP')
            (where / 'plans/SHOP.md').write_text(DOC, 'utf-8')
            result = repo.forge('read', 'SHOP')
        assert result.returncode == 0, result.stdout + result.stderr
        end = run_end(repo, 'worker' if kind == 'worker' else 'read')
        expected = (300, 130, 40, None)
    assert tuple(end[key] for key in (
        'input_tokens', 'cached_input_tokens', 'output_tokens',
        'reasoning_output_tokens')) == expected


def test_2_codex_receipts_cover_nudges_helpers_interrupted_billing_and_exclude_planrun(
        repo, monkeypatch, request, sdk_data):
    request.getfixturevalue('claude_session')
    _codex_repo(repo, monkeypatch, sdk_data)
    # An API key in the environment alone must not establish API billing when provider reports none.
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-test-env-only')
    monkeypatch.setenv('STUB_CODEX_ACCOUNT', 'none')
    # Uncommitted file triggers a commit nudge (turn 2) resuming the same conversation.
    monkeypatch.setenv('STUB_CODEX_TOUCH', 'uncommitted.txt')
    monkeypatch.setenv('STUB_CODEX_COMMIT_FROM', '2')
    monkeypatch.setenv('STUB_CODEX_USAGE_BY_TURN', json.dumps({
        '1': {'total': {'inputTokens': 1200, 'cachedInputTokens': 1000, 'outputTokens': 300,
                        'reasoningOutputTokens': 0, 'totalTokens': 1500}},
        '2': {'replay': {'inputTokens': 1200, 'cachedInputTokens': 1000, 'outputTokens': 300,
                         'reasoningOutputTokens': 0, 'totalTokens': 1500},
              'total': {'inputTokens': 1700, 'cachedInputTokens': 1300, 'outputTokens': 380,
                        'reasoningOutputTokens': 10, 'totalTokens': 2080}},
    }))
    monkeypatch.setenv('STUB_CODEX_HELPERS_BY_TURN', json.dumps({
        '1': [
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-1', 'model': 'gpt-6-mini',
             'usage': {'inputTokens': 400, 'cachedInputTokens': 100, 'outputTokens': 50,
                       'reasoningOutputTokens': 0, 'totalTokens': 450}},
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-2', 'model': 'gpt-6-mini', 'usage': None},
            # Forked helper (detected via thread/read forkedFromId) carries inherited parent usage.
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-forked', 'forkedFromId': 'thr-stub-1',
             'model': 'gpt-6-mini',
             'usage': {'inputTokens': 101200, 'cachedInputTokens': 101000, 'outputTokens': 2300,
                       'reasoningOutputTokens': 50, 'totalTokens': 103500}},
            # Forked helper announced via thread/started notification with inherited parent usage.
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-forked-event', 'forkedFromId': 'thr-stub-1',
             'threadStarted': True, 'model': 'gpt-6-mini',
             'usage': {'inputTokens': 100500, 'cachedInputTokens': 100200, 'outputTokens': 150,
                       'reasoningOutputTokens': 20, 'totalTokens': 100650}},
        ],
        '2': [
            # Reused helper omits model on sendInput (matching Codex) and grows 450 vs prior 400.
            {'tool': 'sendInput', 'threadId': 'thr-helper-1',
             'usage': {'inputTokens': 450, 'cachedInputTokens': 120, 'outputTokens': 60,
                       'reasoningOutputTokens': 2, 'totalTokens': 510}},
            # Passive observations of existing helpers must not create new attempts.
            {'tool': 'wait', 'threadId': 'thr-helper-2',
             'agentsStates': {'thr-helper-2': {'status': 'completed'}}},
            {'tool': 'closeAgent', 'threadId': 'thr-helper-2',
             'agentsStates': {'thr-helper-2': {'status': 'shutdown'}}},
            {'tool': 'listAgents', 'threadIds': ['thr-helper-1', 'thr-helper-2'],
             'agentsStates': {'thr-helper-1': {'status': 'completed'},
                              'thr-helper-2': {'status': 'shutdown'}}},
            # Distinct new helper spawned during the nudge.
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-3', 'model': 'gpt-6-mini',
             'usage': {'inputTokens': 200, 'cachedInputTokens': 50, 'outputTokens': 25,
                       'reasoningOutputTokens': 5, 'totalTokens': 225}},
            # Reused helper with no prior baseline must stay unknown instead of counting 900.
            {'tool': 'sendInput', 'threadId': 'thr-helper-unseen',
             'usage': {'inputTokens': 900, 'cachedInputTokens': 300, 'outputTokens': 100,
                       'reasoningOutputTokens': 0, 'totalTokens': 1000}},
            # Reused forked helper now has a verified prior snapshot (101200 -> 101400).
            {'tool': 'sendInput', 'threadId': 'thr-helper-forked',
             'usage': {'inputTokens': 101400, 'cachedInputTokens': 101050, 'outputTokens': 2320,
                       'reasoningOutputTokens': 55, 'totalTokens': 103720}},
        ],
        '3': [
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-vanish-used', 'model': 'gpt-6-mini',
             'threadStarted': True, 'before_vanish': True,
             'usage': {'inputTokens': 250, 'cachedInputTokens': 50, 'outputTokens': 30,
                       'reasoningOutputTokens': 4, 'totalTokens': 280}},
            {'tool': 'spawnAgent', 'threadId': 'thr-helper-vanish-empty', 'model': 'gpt-6-mini',
             'before_vanish': True, 'usage': None},
        ],
    }))
    done = repo.forge('work', 'BOARD/PAGE')
    assert done.returncode == 0, done.stdout + done.stderr

    receipts = usage_attempts(repo, 'BOARD/PAGE')
    assert len(receipts) == 10
    assert [r['role'] for r in receipts].count('primary') == 1
    assert [r['role'] for r in receipts].count('nudge') == 1
    assert [r['role'] for r in receipts].count('helper') == 8
    assert all(r['billing'] == 'unknown' for r in receipts)
    primary = next(r for r in receipts if r['role'] == 'primary')
    nudge = next(r for r in receipts if r['role'] == 'nudge')
    assert tuple(primary[f] for f in TOKEN_FIELDS) == (200, 1000, None, None, None, 300, 0)
    assert tuple(nudge[f] for f in TOKEN_FIELDS) == (200, 300, None, None, None, 80, 10)
    helpers = [r for r in receipts if r['role'] == 'helper']
    by_parent_thread = {(r['parent_attempt_id'], r['thread_id']): r for r in helpers}
    assert set(by_parent_thread) == {
        (primary['attempt_id'], 'thr-helper-1'),
        (primary['attempt_id'], 'thr-helper-2'),
        (primary['attempt_id'], 'thr-helper-forked'),
        (primary['attempt_id'], 'thr-helper-forked-event'),
        (nudge['attempt_id'], 'thr-helper-1'),
        (nudge['attempt_id'], 'thr-helper-3'),
        (nudge['attempt_id'], 'thr-helper-unseen'),
        (nudge['attempt_id'], 'thr-helper-forked'),
    }
    assert tuple(by_parent_thread[(primary['attempt_id'], 'thr-helper-1')][f]
                 for f in TOKEN_FIELDS) == (300, 100, None, None, None, 50, 0)
    assert by_parent_thread[(primary['attempt_id'], 'thr-helper-1')]['model'] == 'gpt-6-mini'
    assert not has_usage(by_parent_thread[(primary['attempt_id'], 'thr-helper-2')])
    assert by_parent_thread[(primary['attempt_id'], 'thr-helper-forked')]['model'] == 'gpt-6-mini'
    assert not has_usage(by_parent_thread[(primary['attempt_id'], 'thr-helper-forked')])
    assert by_parent_thread[(primary['attempt_id'], 'thr-helper-forked-event')]['model'] == 'gpt-6-mini'
    assert not has_usage(by_parent_thread[(primary['attempt_id'], 'thr-helper-forked-event')])
    # Reused helper preserves spawn model and counts only its 50-token delta.
    assert by_parent_thread[(nudge['attempt_id'], 'thr-helper-1')]['model'] == 'gpt-6-mini'
    assert tuple(by_parent_thread[(nudge['attempt_id'], 'thr-helper-1')][f]
                 for f in TOKEN_FIELDS) == (30, 20, None, None, None, 10, 2)
    assert tuple(by_parent_thread[(nudge['attempt_id'], 'thr-helper-3')][f]
                 for f in TOKEN_FIELDS) == (150, 50, None, None, None, 25, 5)
    assert by_parent_thread[(nudge['attempt_id'], 'thr-helper-unseen')]['model'] is None
    assert not has_usage(by_parent_thread[(nudge['attempt_id'], 'thr-helper-unseen')])
    # Reused forked helper preserves spawn model and counts only its 200-token delta.
    assert by_parent_thread[(nudge['attempt_id'], 'thr-helper-forked')]['model'] == 'gpt-6-mini'
    assert tuple(by_parent_thread[(nudge['attempt_id'], 'thr-helper-forked')][f]
                 for f in TOKEN_FIELDS) == (150, 50, None, None, None, 20, 5)
    # Exact combined token totals across primary + nudge + measured helpers.
    assert sum(r['uncached_input_tokens'] or 0 for r in receipts) == 1030
    assert sum(r['cache_read_tokens'] or 0 for r in receipts) == 1520
    assert sum(r['output_tokens'] or 0 for r in receipts) == 485
    assert sum(r['reasoning_tokens'] or 0 for r in receipts) == 22

    # Interrupted turn preserves both the parent attempt and any started helpers (with or without usage).
    monkeypatch.delenv('STUB_CODEX_TOUCH')
    monkeypatch.delenv('STUB_CODEX_COMMIT_FROM')
    monkeypatch.setenv('STUB_CODEX_ACCOUNT', 'plan')
    monkeypatch.setenv('STUB_CODEX_STATUS', 'vanish')
    vanished = repo.forge('work', 'BOARD/PAGE')
    assert vanished.returncode != 0
    after_vanish = usage_attempts(repo, 'BOARD/PAGE')
    assert len(after_vanish) == 13
    vanish_group = after_vanish[10:]
    vanish_primary = next(r for r in vanish_group if r['role'] == 'primary')
    assert vanish_primary['status'] == 'interrupted'
    assert vanish_primary['billing'] == 'plan'
    assert not has_usage(vanish_primary)
    vanish_helpers = {r['thread_id']: r for r in vanish_group if r['role'] == 'helper'}
    assert set(vanish_helpers) == {'thr-helper-vanish-used', 'thr-helper-vanish-empty'}
    assert vanish_helpers['thr-helper-vanish-used']['status'] == 'interrupted'
    assert vanish_helpers['thr-helper-vanish-used']['billing'] == 'plan'
    assert vanish_helpers['thr-helper-vanish-used']['parent_attempt_id'] == vanish_primary['attempt_id']
    assert tuple(vanish_helpers['thr-helper-vanish-used'][f]
                 for f in TOKEN_FIELDS) == (200, 50, None, None, None, 30, 4)
    assert vanish_helpers['thr-helper-vanish-empty']['status'] == 'interrupted'
    assert vanish_helpers['thr-helper-vanish-empty']['billing'] == 'plan'
    assert vanish_helpers['thr-helper-vanish-empty']['parent_attempt_id'] == vanish_primary['attempt_id']
    assert not has_usage(vanish_helpers['thr-helper-vanish-empty'])

    # Resumed thread with prior turns and no replayed baseline must not fabricate deltas.
    monkeypatch.delenv('STUB_CODEX_USAGE_BY_TURN')
    monkeypatch.delenv('STUB_CODEX_HELPERS_BY_TURN')
    monkeypatch.setenv('STUB_CODEX_STATUS', 'completed')
    monkeypatch.setenv('STUB_CODEX_RESUME_TURNS', '1')
    resumed = repo.forge('work', 'BOARD/PAGE')
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    after_resume = usage_attempts(repo, 'BOARD/PAGE')
    assert len(after_resume) == 14
    assert after_resume[-1]['status'] == 'completed'
    assert not has_usage(after_resume[-1])

    # Planning calls through planrun.planner use kind="Build" on Codex and must emit no receipts.
    # Also verify run_usage.totals matches the exact combined attempt deltas, is idempotent under
    # replay, and counts legacy run-end summaries only for runs without receipts.
    plan_tree = new_story(repo, 'PLAN')
    plan_check = subprocess.run(
        [sys.executable, '-c',
         'from pathlib import Path; from forge import event_log, planrun, repo, run_usage; '
         'top = Path.cwd(); cfg = repo.config(top); '
         'out = planrun.planner("PLAN", top, "codex", cfg, '
         '{"model": "gpt-6-sol", "effort": "high"}, "Plan the story."); '
         'assert out; '
         'rows = event_log.read(top); '
         't1 = run_usage.totals(rows, item="BOARD/PAGE"); '
         'assert t1 == run_usage.totals(rows + rows, item="BOARD/PAGE"); '
         'assert t1["attempts"] == 14 and t1["with_usage"] == 7 and t1["unknown"] == 7; '
         'assert t1["tokens"]["uncached_input_tokens"] == 1230; '
         'assert t1["tokens"]["cache_read_tokens"] == 1570; '
         'assert t1["tokens"]["output_tokens"] == 515; '
         'assert t1["tokens"]["reasoning_tokens"] == 26; '
         'legacy = [{"event": "run end", "id": "leg-1", "run_id": "leg-run", "item": "BOARD/PAGE", '
         '"kind": "work", "input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 5}]; '
         't2 = run_usage.totals(rows + legacy, item="BOARD/PAGE"); '
         'assert t2["attempts"] == 15 and t2["tokens"]["uncached_input_tokens"] == 1270'],
        cwd=plan_tree, capture_output=True, text=True, check=False,
    )
    assert plan_check.returncode == 0, plan_check.stdout + plan_check.stderr
    assert usage_attempts(repo, 'PLAN') == []
