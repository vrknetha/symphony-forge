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
    # Uncommitted file triggers a commit nudge turn; helpers run on separate thread IDs.
    monkeypatch.setenv('STUB_CODEX_TOUCH', 'uncommitted.txt')
    monkeypatch.setenv('STUB_CODEX_COMMIT_FROM', '2')
    monkeypatch.setenv('STUB_CODEX_HELPERS', json.dumps([
        {'threadId': 'thr-helper-1', 'model': 'gpt-6-mini',
         'usage': {'inputTokens': 400, 'cachedInputTokens': 100, 'outputTokens': 50,
                   'reasoningOutputTokens': 0, 'totalTokens': 450}},
        {'threadId': 'thr-helper-2', 'model': 'gpt-6-mini', 'usage': None},
    ]))
    done = repo.forge('work', 'BOARD/PAGE')
    assert done.returncode == 0, done.stdout + done.stderr

    receipts = usage_attempts(repo, 'BOARD/PAGE')
    roles = [r['role'] for r in receipts]
    assert roles.count('primary') == 1
    assert roles.count('nudge') == 1
    assert roles.count('helper') == 4  # 2 helpers on primary turn + 2 on nudge turn
    assert all(r['billing'] == 'unknown' for r in receipts)
    primary = next(r for r in receipts if r['role'] == 'primary')
    # Parent keeps its own counts (1200-1000=200 uncached, 1000 cached, 300 out, 0 reasoning).
    assert (primary['uncached_input_tokens'], primary['cache_read_tokens'],
            primary['output_tokens'], primary['reasoning_tokens']) == (200, 1000, 300, 0)
    measured_helper = next(r for r in receipts if r['role'] == 'helper' and r['thread_id'] == 'thr-helper-1')
    assert measured_helper['parent_attempt_id'] == primary['attempt_id']
    assert measured_helper['model'] == 'gpt-6-mini'
    assert (measured_helper['uncached_input_tokens'], measured_helper['cache_read_tokens'],
            measured_helper['output_tokens'], measured_helper['reasoning_tokens']) == (300, 100, 50, 0)
    missing_helper = next(r for r in receipts if r['role'] == 'helper' and r['thread_id'] == 'thr-helper-2')
    assert not has_usage(missing_helper)

    # Interrupted turn remains visible with unknown counts.
    monkeypatch.delenv('STUB_CODEX_HELPERS')
    monkeypatch.delenv('STUB_CODEX_TOUCH')
    monkeypatch.delenv('STUB_CODEX_COMMIT_FROM')
    monkeypatch.setenv('STUB_CODEX_ACCOUNT', 'plan')
    monkeypatch.setenv('STUB_CODEX_STATUS', 'vanish')
    before_count = len(receipts)
    vanished = repo.forge('work', 'BOARD/PAGE')
    assert vanished.returncode != 0
    after_vanish = usage_attempts(repo, 'BOARD/PAGE')
    assert len(after_vanish) == before_count + 1
    assert after_vanish[-1]['status'] == 'interrupted'
    assert after_vanish[-1]['billing'] == 'plan'
    assert not has_usage(after_vanish[-1])

    # Resumed thread with prior turns and no replayed baseline must not fabricate deltas.
    monkeypatch.setenv('STUB_CODEX_STATUS', 'completed')
    monkeypatch.setenv('STUB_CODEX_RESUME_TURNS', '1')
    resumed = repo.forge('work', 'BOARD/PAGE')
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    after_resume = usage_attempts(repo, 'BOARD/PAGE')
    assert len(after_resume) == before_count + 2
    assert after_resume[-1]['status'] == 'completed'
    assert not has_usage(after_resume[-1])

    # Planning calls through planrun.planner use kind="Build" on Codex and must emit no receipts.
    # Also verify run_usage.totals is idempotent under replay and ignores run-end summaries
    # for runs that already emitted receipts while preserving legacy run-end summaries.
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
         'assert t1["attempts"] == 8 and t1["with_usage"] == 4 and t1["unknown"] == 4; '
         'legacy = [{"event": "run end", "id": "leg-1", "run_id": "leg-run", "item": "BOARD/PAGE", '
         '"kind": "work", "input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 5}]; '
         't2 = run_usage.totals(rows + legacy, item="BOARD/PAGE"); '
         'assert t2["attempts"] == 9 and t2["tokens"]["uncached_input_tokens"] == t1["tokens"]["uncached_input_tokens"] + 40'],
        cwd=plan_tree, capture_output=True, text=True, check=False,
    )
    assert plan_check.returncode == 0, plan_check.stdout + plan_check.stderr
    assert usage_attempts(repo, 'PLAN') == []
