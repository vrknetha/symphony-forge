"""Every review and plan read records its model, effort, chat and token use when it ends."""
import json
import subprocess
import sys

import pytest

import conftest
from test_close import report, env  # noqa: F401  (env is a fixture)
from test_codex_worker import sdk_data  # noqa: F401
from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
from test_run_records import _readers_inherit_worker_environment, records
from test_story import DOC, approved_constitution, new_story, setup, worktree
from test_upgrade_command import (NAME, RELEASE, _repo_adopted_on_the_previous_release,
                                  unsynced_up)  # noqa: F401
from test_worker import calls

STORY = "record-review-usage"

# The pinned helper names its model and thinking, then runs the engine once per pass of a review
# it splits in two, keeping its output (Codex always with --json).
HELPER = '''#!{python}
import json, subprocess, sys, tempfile
args = sys.argv[1:]
engine = args[args.index("--engine") + 1]
print("model: review-model", flush=True)
print("thinking: high", flush=True)
if engine == "codex":
    command = [args[args.index("--codex-bin") + 1], "exec", "--json", "-C", tempfile.mkdtemp(), "-"]
else:
    command = [args[args.index("--claude-bin") + 1], "--print", "--output-format", "json"]
for _ in range(2):
    subprocess.run(command, input="Review the change.", capture_output=True, text=True, check=True)
with open(args[args.index("--json-output") + 1], "w", encoding="utf-8") as out:
    json.dump({report!r}, out)
'''
# What `codex exec --json` and `claude --output-format json|stream-json` print.
CODEX = '''#!{python}
import json, sys
sys.stdin.read()
for event in ({{"type": "thread.started", "thread_id": "thread-review"}}, {{"type": "turn.started"}},
              {{"type": "turn.completed", "usage": {{"input_tokens": 900, "cached_input_tokens": 600,
                                                   "output_tokens": 120, "reasoning_output_tokens": 40}}}}):
    print(json.dumps(event), flush=True)
'''
CLAUDE = '''#!{python}
import json, sys
sys.stdin.read()
print(json.dumps({{"type": "result", "subtype": "success", "result": "No blocking notes.",
                  "session_id": "session-claude",
                  "usage": {{"input_tokens": 10, "cache_read_input_tokens": 800,
                            "cache_creation_input_tokens": 90, "output_tokens": 120}}}}), flush=True)
'''
# Both passes of a review count.
CODEX_REVIEW_SPENT = {"chat": "thread-review", "input_tokens": 1800, "cached_input_tokens": 1200,
                      "output_tokens": 240, "reasoning_output_tokens": 80}
CLAUDE_SPENT = {"chat": "session-claude", "input_tokens": 900, "cached_input_tokens": 800,
                "output_tokens": 120, "reasoning_output_tokens": None}
CODEX_SERVER_SPENT = {"input_tokens": 1200, "cached_input_tokens": 1000, "output_tokens": 300,
                      "reasoning_output_tokens": 0}


def run_end(repo, kind):
    return [row for row in records(repo, 'events.jsonl')
            if row['event'] == 'run end' and row['kind'] == kind][-1]


def read_usage(repo):
    repo.enable_claude_sdk()
    edge = repo.bin / 'claude_agent_sdk/__init__.py'
    edge.write_text(edge.read_text('utf-8').replace(
        '"input_tokens": 10, "output_tokens": 5',
        '"input_tokens": 10, "cache_read_input_tokens": 800, '
        '"cache_creation_input_tokens": 90, "output_tokens": 120'), encoding='utf-8')


def assert_read_usage(repo):
    end = run_end(repo, 'read')
    spent = {**CLAUDE_SPENT, 'chat': calls(repo.bin / 'claude-calls.jsonl')[-1]['session_id']}
    assert end | spent == end


@pytest.mark.parametrize('case', ['review_codex', 'review_claude', 'read_codex', 'read_claude',
                                  'existing_repo'])
def test_1_reviews_and_reads_record_model_effort_chat_and_tokens(env, monkeypatch, request,
                                                                 tmp_path, case):
    repo = env.repo
    if case.startswith('review'):
        helper = HELPER.format(python=sys.executable, report=report())
        if case == 'review_codex':
            (tmp_path / 'autoreview' / 'scripts' / 'autoreview').write_text(helper, 'utf-8')
            conftest._install(repo.bin, 'codex', CODEX.format(python=sys.executable))
            spent = CODEX_REVIEW_SPENT
        else:
            _claude_only(tmp_path, monkeypatch, repo.bin, helper)
            conftest._install(repo.bin, 'claude', CLAUDE.format(python=sys.executable))
            spent = {**CLAUDE_SPENT, "input_tokens": 1800, "cached_input_tokens": 1600,
                     "output_tokens": 240}
        item, _ = env.start_fix()
        closed = repo.forge('close', item)
        assert closed.returncode == 0, closed.stderr
        assert run_end(repo, 'review') | spent == run_end(repo, 'review')
        assert (run_end(repo, 'review')['model'], run_end(repo, 'review')['effort']) == (
            'review-model', 'high')
    elif case == 'read_codex':
        _readers_inherit_worker_environment(repo, monkeypatch, request, 'codex')
        end = run_end(repo, 'read')
        assert end | CODEX_SERVER_SPENT == end and end['chat']
        assert (end['model'], end['effort']) == ('gpt-6-sol', 'high')
    elif case == 'read_claude':
        setup(repo)
        where = new_story(repo, 'SHOP')
        (where / 'plans' / 'SHOP.md').write_text(DOC, 'utf-8')
        read_usage(repo)
        read = repo.forge('read', 'SHOP')
        assert read.returncode == 0, read.stderr
        end = run_end(repo, 'read')
        assert_read_usage(repo)
        assert (end['model'], end['effort']) == ('opus', 'high')
    else:
        # The old proof checked only a worker round. The upgraded release must record both
        # its close review and an actual plan read, without changing the adopted settings.
        up = request.getfixturevalue('unsynced_up')
        (tmp_path / 'autoreview' / 'scripts' / 'autoreview').write_text(
            HELPER.format(python=sys.executable, report=report()), 'utf-8')
        conftest._install(repo.bin, 'codex', CODEX.format(python=sys.executable))
        _repo_adopted_on_the_previous_release(up)
        # A pure upgrade is checked without a model, so it records no review. A hand edit in the
        # fix brings the upgraded release's model review back.
        (up.folder / 'docs').mkdir(exist_ok=True)
        (up.folder / 'docs' / 'notes.md').write_text('hand edit\n', 'utf-8')
        repo.git('add', 'docs/notes.md', cwd=up.folder)
        repo.git('-c', f'core.hooksPath={tmp_path / "no-hooks"}', 'commit', '-q', '-m', 'Add a note',
                 cwd=up.folder)
        reviewed = repo.forge('close', NAME, cwd=up.folder)
        assert reviewed.returncode == 0, reviewed.stdout + reviewed.stderr
        end = run_end(repo, 'review')
        spent = CODEX_REVIEW_SPENT
        assert end | spent == end
        assert (end['model'], end['effort']) == ('review-model', 'high')

        # Land the upgraded fixture so a new story starts with the upgraded release.
        repo.git('-c', f'core.hooksPath={tmp_path / "no-hooks"}',
                 'merge', '-q', '--ff-only', f'fix/{NAME}')
        repo.git('-c', f'core.hooksPath={tmp_path / "no-hooks"}', 'push', '-q', 'origin', 'main')
        approved_constitution(repo)
        read_usage(repo)
        release = [sys.executable, str(up.tmp / 'releases' / RELEASE / 'forge')]
        made = subprocess.run([*release, 'story', 'new', 'SHOP', 'Shoppers can save a basket'],
                              cwd=up.folder, capture_output=True, text=True, timeout=60)
        assert made.returncode == 0, made.stdout + made.stderr
        (worktree(repo, 'story/SHOP') / 'plans' / 'SHOP.md').write_text(DOC, 'utf-8')
        read = subprocess.run([*release, 'read', 'SHOP'], cwd=up.folder,
                              capture_output=True, text=True, timeout=60)
        assert read.returncode == 0, read.stdout + read.stderr
        end = run_end(repo, 'read')
        assert_read_usage(repo)
        assert (end['model'], end['effort']) == ('opus', 'high')


def test_2_headless_claude_receipts_record_cache_split_nudges_and_failures(env, monkeypatch):
    """Done-when 1: headless Claude builds, helpers, nudges, billing and failures emit receipts."""
    from test_round_usage_totals import TOKEN_FIELDS, has_usage, usage_attempts

    repo = env.repo
    setup(repo)
    where = new_story(repo, 'SHOP')
    (where / 'plans' / 'SHOP.md').write_text(DOC, 'utf-8')
    repo.enable_claude_sdk()
    edge = repo.bin / 'claude_agent_sdk/__init__.py'
    edge.write_text(
        edge.read_text('utf-8')
        .replace(
            'class AssistantMessage:\n    content: list\n    model: str',
            'class AssistantMessage:\n    content: list\n    model: str\n'
            '    parent_tool_use_id: str | None = None\n'
            '    usage: dict | None = None\n'
            '    message_id: str | None = None\n'
            '    session_id: str | None = None',
        )
        .replace(
            '    usage: dict = dataclasses.field(default_factory=lambda: {\n'
            '        "input_tokens": 10, "output_tokens": 5})',
            '    usage: dict | None = dataclasses.field(default_factory=lambda: {\n'
            '        "input_tokens": 10, "output_tokens": 5})\n'
            '    model_usage: dict | None = None\n'
            '    uuid: str | None = None',
        )
        .replace(
            '    yield SystemMessage("init", {"session_id": session, "model": options.model})',
            '    yield SystemMessage("init", {\n'
            '        "session_id": session,\n'
            '        "model": options.model,\n'
            '        "apiKeySource": os.environ.get("STUB_CLAUDE_API_KEY_SOURCE", "none"),\n'
            '    })',
        )
        .replace(
            '    yield ResultMessage(session_id=session, result=os.environ.get(\n'
            '        "STUB_CLAUDE_RESULT", "stub claude: built it\\n"))',
            '    n = len(log.read_text("utf-8").splitlines())\n'
            '    if n == int(os.environ.get("STUB_CLAUDE_EVENTS_CALL", "1")):\n'
            '        for extra in json.loads(os.environ.get("STUB_CLAUDE_EVENTS", "[]")):\n'
            '            if extra["kind"] == "system":\n'
            '                yield SystemMessage(extra["subtype"], extra["data"])\n'
            '            elif extra["kind"] == "assistant":\n'
            '                yield AssistantMessage(\n'
            '                    [TextBlock(extra.get("text", "helper"))],\n'
            '                    extra.get("model", options.model),\n'
            '                    parent_tool_use_id=extra.get("parent_tool_use_id"),\n'
            '                    usage=extra.get("usage"),\n'
            '                    message_id=extra.get("message_id"),\n'
            '                    session_id=extra.get("session_id"),\n'
            '                )\n'
            '    extra_results = json.loads(os.environ.get("STUB_CLAUDE_RESULTS", "[]")) if n == 1 else []\n'
            '    is_error = bool(int(os.environ.get("STUB_CLAUDE_EXIT", "0")))\n'
            '    text = os.environ.get("STUB_CLAUDE_RESULT", "stub claude: built it\\n")\n'
            '    if extra_results:\n'
            '        for item in extra_results:\n'
            '            yield ResultMessage(session_id=session, result=text, usage=item.get("usage"),\n'
            '                                uuid=item.get("uuid"), is_error=is_error)\n'
            '    else:\n'
            '        usage_seq = json.loads(os.environ.get("STUB_CLAUDE_USAGES", "[]"))\n'
            '        if os.environ.get("STUB_CLAUDE_NO_USAGE"):\n'
            '            picked = None\n'
            '        else:\n'
            '            picked = usage_seq[min(n - 1, len(usage_seq) - 1)] if usage_seq else '
            '{"input_tokens": 10, "output_tokens": 5}\n'
            '        yield ResultMessage(session_id=session, result=text, usage=picked,\n'
            '                            uuid=f"res-{n}", is_error=is_error)',
        ),
        encoding='utf-8')

    # Plan read with explicit 5m and 1h cache-write split plus unsplit remainder.
    # apiKeySource="none" is inconclusive (claude.ai login or third-party cloud provider), so billing stays unknown.
    monkeypatch.setenv('STUB_CLAUDE_API_KEY_SOURCE', 'none')
    monkeypatch.setenv('STUB_CLAUDE_USAGES', json.dumps([{
        'input_tokens': 10,
        'cache_read_input_tokens': 800,
        'cache_creation_input_tokens': 110,
        'cache_creation': {'ephemeral_5m_input_tokens': 30, 'ephemeral_1h_input_tokens': 60},
        'output_tokens': 120,
    }]))
    read = repo.forge('read', 'SHOP')
    assert read.returncode == 0, read.stdout + read.stderr
    read_receipts = usage_attempts(repo, 'SHOP')
    assert len(read_receipts) == 1
    r = read_receipts[0]
    assert (r['item'], r['activity'], r['family'], r['model'], r['role'], r['billing'], r['status']) == (
        'SHOP', 'read', 'claude', 'opus', 'primary', 'unknown', 'completed')
    assert r['run_id'] and r['starter'] and r['duration_seconds'] is not None and r['thread_id']
    assert {k: r[k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 10,
        'cache_read_tokens': 800,
        'cache_write_5m_tokens': 30,
        'cache_write_1h_tokens': 60,
        'cache_write_tokens': 20,
        'output_tokens': 120,
        'reasoning_tokens': None,
    }

    # Build with unspecified cache write, ANTHROPIC_API_KEY in env with apiKeySource="none" (must stay unknown),
    # two helper agents (one with a duplicate parallel message_id, placeholder output_tokens and a second turn;
    # one failing with only placeholder output_tokens), one ignored bash task, two distinct parent ResultMessages
    # (plus a duplicate uuid replay), then a commit nudge reporting measured zero usage.
    item, folder = env.start_fix()
    monkeypatch.setenv('STUB_CLAUDE_API_KEY_SOURCE', 'none')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-test-not-proof')
    monkeypatch.setenv('STUB_CLAUDE_LEAVE', str(folder / 'dirty.txt'))
    monkeypatch.setenv('STUB_CLAUDE_COMMIT_FROM', '2')
    monkeypatch.setenv('STUB_CLAUDE_EVENTS', json.dumps([
        {'kind': 'system', 'subtype': 'task_started',
         'data': {'task_id': 't1', 'tool_use_id': 'toolu_h1', 'task_type': 'local_agent',
                  'description': 'Explore'}},
        {'kind': 'system', 'subtype': 'task_started',
         'data': {'task_id': 'tb', 'tool_use_id': 'toolu_bash', 'task_type': 'local_bash',
                  'description': 'Shell'}},
        {'kind': 'assistant', 'model': 'sonnet', 'parent_tool_use_id': 'toolu_h1',
         'message_id': 'msg_h1_1', 'session_id': 'helper-sess',
         'usage': {'input_tokens': 40, 'cache_read_input_tokens': 100,
                   'cache_creation_input_tokens': 20,
                   'cache_creation': {'ephemeral_5m_input_tokens': 12,
                                      'ephemeral_1h_input_tokens': 8},
                   'output_tokens': 999}},
        # Duplicate parallel block for the same message_id must count once.
        {'kind': 'assistant', 'model': 'sonnet', 'parent_tool_use_id': 'toolu_h1',
         'message_id': 'msg_h1_1', 'session_id': 'helper-sess',
         'usage': {'input_tokens': 40, 'cache_read_input_tokens': 100,
                   'cache_creation_input_tokens': 20,
                   'cache_creation': {'ephemeral_5m_input_tokens': 12,
                                      'ephemeral_1h_input_tokens': 8},
                   'output_tokens': 999}},
        {'kind': 'assistant', 'model': 'sonnet', 'parent_tool_use_id': 'toolu_h1',
         'message_id': 'msg_h1_2', 'session_id': 'helper-sess',
         'usage': {'input_tokens': 10, 'output_tokens': 555}},
        {'kind': 'system', 'subtype': 'task_notification',
         'data': {'task_id': 't1', 'tool_use_id': 'toolu_h1', 'status': 'completed',
                  'usage': {'total_tokens': 999, 'tool_uses': 2, 'duration_ms': 1500}}},
        {'kind': 'system', 'subtype': 'task_notification',
         'data': {'task_id': 'tb', 'tool_use_id': 'toolu_bash', 'status': 'completed'}},
        {'kind': 'system', 'subtype': 'task_started',
         'data': {'task_id': 't2', 'tool_use_id': 'toolu_h2', 'task_type': 'local_agent',
                  'description': 'Check'}},
        # Only provisional output_tokens on AssistantMessage must not count as measured usage.
        {'kind': 'assistant', 'model': 'sonnet', 'parent_tool_use_id': 'toolu_h2',
         'message_id': 'msg_h2_1', 'session_id': 'helper-sess-2',
         'usage': {'output_tokens': 77}},
        {'kind': 'system', 'subtype': 'task_notification',
         'data': {'task_id': 't2', 'status': 'failed'}},
    ]))
    monkeypatch.setenv('STUB_CLAUDE_RESULTS', json.dumps([
        {'uuid': 'res-1', 'usage': {'input_tokens': 100, 'cache_creation_input_tokens': 50, 'output_tokens': 20}},
        {'uuid': 'res-1', 'usage': {'input_tokens': 100, 'cache_creation_input_tokens': 50, 'output_tokens': 20}},
        {'uuid': 'res-2', 'usage': {'input_tokens': 25, 'cache_read_input_tokens': 40, 'output_tokens': 15}},
    ]))
    monkeypatch.setenv('STUB_CLAUDE_USAGES', json.dumps([
        {'input_tokens': 100, 'cache_creation_input_tokens': 50, 'output_tokens': 20},
        {'input_tokens': 0, 'output_tokens': 0},
    ]))
    repo.write('forge.local.toml', 'workers = "claude"\n')
    monkeypatch.delenv('CLAUDECODE', raising=False)
    monkeypatch.delenv('CODEX_THREAD_ID', raising=False)
    monkeypatch.setenv('FORGE_RUNNER', '1')
    built = repo.forge('work', item)
    assert built.returncode == 0, built.stdout + built.stderr
    build_receipts = usage_attempts(repo, item)
    assert len(build_receipts) == 4
    assert [b['role'] for b in build_receipts] == ['primary', 'helper', 'helper', 'nudge']
    primary, helper_ok, helper_failed, nudge = build_receipts
    assert all(b['item'] == item and b['activity'] == 'build' and b['family'] == 'claude'
               and b['billing'] == 'unknown' and b['run_id'] and b['starter']
               for b in build_receipts)
    assert helper_ok['parent_attempt_id'] == primary['attempt_id']
    assert helper_failed['parent_attempt_id'] == primary['attempt_id']
    assert helper_ok['status'] == 'completed' and helper_ok['model'] == 'sonnet'
    assert helper_ok['duration_seconds'] == 1.5 and helper_ok['thread_id'] == 'helper-sess'
    assert {k: helper_ok[k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 50,
        'cache_read_tokens': 100,
        'cache_write_5m_tokens': 12,
        'cache_write_1h_tokens': 8,
        'cache_write_tokens': None,
        'output_tokens': None,
        'reasoning_tokens': None,
    }
    assert helper_failed['status'] == 'failed' and not has_usage(helper_failed)
    assert {k: primary[k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 125,
        'cache_read_tokens': 40,
        'cache_write_5m_tokens': None,
        'cache_write_1h_tokens': None,
        'cache_write_tokens': 50,
        'output_tokens': 35,
        'reasoning_tokens': None,
    }
    assert nudge['uncached_input_tokens'] == 0 and nudge['output_tokens'] == 0
    assert has_usage(nudge)
    assert sum(1 for b in build_receipts if has_usage(b)) == 3
    assert sum(1 for b in build_receipts if not has_usage(b)) == 1
    assert {
        field: (sum(b[field] for b in build_receipts if type(b[field]) is int)
                if any(type(b[field]) is int for b in build_receipts) else None)
        for field in TOKEN_FIELDS
    } == {
        'uncached_input_tokens': 175,
        'cache_read_tokens': 140,
        'cache_write_5m_tokens': 12,
        'cache_write_1h_tokens': 8,
        'cache_write_tokens': 50,
        'output_tokens': 35,
        'reasoning_tokens': None,
    }

    # Failed Claude invocation with confirmed apiKeySource billing and no usage stays visible and unknown.
    monkeypatch.setenv('STUB_CLAUDE_API_KEY_SOURCE', 'ANTHROPIC_API_KEY')
    monkeypatch.setenv('STUB_CLAUDE_NO_USAGE', '1')
    monkeypatch.setenv('STUB_CLAUDE_EXIT', '1')
    monkeypatch.delenv('STUB_CLAUDE_RESULTS', raising=False)
    monkeypatch.delenv('STUB_CLAUDE_LEAVE', raising=False)
    monkeypatch.delenv('STUB_CLAUDE_COMMIT_FROM', raising=False)
    monkeypatch.setenv('STUB_CLAUDE_EVENTS_CALL', '3')
    monkeypatch.setenv('STUB_CLAUDE_EVENTS', json.dumps([
        {'kind': 'system', 'subtype': 'task_started',
         'data': {'task_id': 't3', 'tool_use_id': 'toolu_h3', 'task_type': 'local_agent',
                  'description': 'Helper'}},
    ]))
    failed = repo.forge('work', item)
    assert failed.returncode != 0
    failed_receipts = usage_attempts(repo, item)[-2:]
    failed_receipt, failed_helper = failed_receipts
    assert (failed_receipt['item'], failed_receipt['activity'], failed_receipt['family'],
            failed_receipt['role'], failed_receipt['billing'], failed_receipt['status']) == (
        item, 'build', 'claude', 'primary', 'api_key', 'failed')
    assert not has_usage(failed_receipt)
    assert failed_helper['role'] == 'helper' and failed_helper['billing'] == 'api_key'
    assert failed_helper['parent_attempt_id'] == failed_receipt['attempt_id']

    # Invalid provider apiKeySource value is never persisted verbatim.
    monkeypatch.setenv('STUB_CLAUDE_API_KEY_SOURCE', 'sk-secret-value')
    monkeypatch.setenv('STUB_CLAUDE_EXIT', '0')
    monkeypatch.delenv('STUB_CLAUDE_NO_USAGE', raising=False)
    monkeypatch.delenv('STUB_CLAUDE_COMMIT_FROM', raising=False)
    monkeypatch.delenv('STUB_CLAUDE_EVENTS', raising=False)
    monkeypatch.delenv('STUB_CLAUDE_EVENTS_CALL', raising=False)
    sanitized = repo.forge('work', item)
    assert sanitized.returncode == 0, sanitized.stdout + sanitized.stderr
    assert usage_attempts(repo, item)[-1]['billing'] == 'unknown'


@pytest.mark.platform
def test_3_antigravity_plan_read_records_receipt_and_skips_ask(env, tmp_path, monkeypatch):
    """Done-when 1: Antigravity grill reads emit receipts; ask does not; failed resume keeps a gap."""
    from test_antigravity_build import setup as agy_setup
    from test_review_runs_keep_partial_token_counts import use_real_autoreview
    from test_round_usage_totals import TOKEN_FIELDS, has_usage, usage_attempts

    repo = env.repo
    log = agy_setup(repo, env.gh, monkeypatch)
    use_real_autoreview(repo, tmp_path, monkeypatch)
    settings = (repo.path / 'forge.toml').read_text('utf-8')
    repo.write('forge.toml', 'reviews = "antigravity"\n' + settings)
    repo.git('add', 'forge.toml')
    repo.git('commit', '-qm', 'Use Antigravity for reads')
    repo.git('push', '-q', 'origin', 'main')
    monkeypatch.setenv('STUB_AGY_REVIEW', 'No findings.')

    asked = repo.forge('ask', 'What changed?', '--model', 'gemini-4-argon')
    assert asked.returncode == 0, asked.stdout + asked.stderr
    assert usage_attempts(repo, 'BOARD') == []

    monkeypatch.setenv('STUB_AGY_CACHE_WRITE', '50')
    read = repo.forge('read', 'BOARD', cwd=worktree(repo, 'task/BOARD-API'))
    assert read.returncode == 0, read.stdout + read.stderr
    read_receipts = usage_attempts(repo, 'BOARD')
    assert len(read_receipts) == 1
    first = read_receipts[0]
    assert (first['item'], first['activity'], first['family'], first['role'],
            first['model'], first['billing'], first['status']) == (
        'BOARD', 'read', 'antigravity', 'primary', 'gemini-4-argon', 'unknown', 'completed')
    assert first['run_id'] and first['starter'] and first['duration_seconds'] is not None
    assert first['thread_id']
    assert {k: first[k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 200,
        'cache_read_tokens': 1000,
        'cache_write_5m_tokens': None,
        'cache_write_1h_tokens': None,
        'cache_write_tokens': 50,
        'output_tokens': 300,
        'reasoning_tokens': 120,
    }

    monkeypatch.delenv('STUB_AGY_CACHE_WRITE', raising=False)
    monkeypatch.setenv('STUB_AGY_FORGET', '1')
    monkeypatch.setenv('STUB_AGY_NO_CACHE', '1')
    reread = repo.forge('read', 'BOARD', cwd=worktree(repo, 'task/BOARD-API'))
    assert reread.returncode == 0, reread.stdout + reread.stderr
    all_receipts = usage_attempts(repo, 'BOARD')
    assert len(all_receipts) == 3
    failed_resume, replacement = all_receipts[1], all_receipts[2]
    assert (failed_resume['activity'], failed_resume['role'], failed_resume['status'],
            failed_resume['model'], failed_resume['thread_id']) == (
        'read', 'primary', 'failed', None, None)
    assert not has_usage(failed_resume)
    assert replacement['activity'] == 'read' and replacement['status'] == 'completed'
    assert replacement['thread_id'] and replacement['thread_id'] != first['thread_id']
    assert {k: replacement[k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 200,
        'cache_read_tokens': None,
        'cache_write_5m_tokens': None,
        'cache_write_1h_tokens': None,
        'cache_write_tokens': None,
        'output_tokens': 300,
        'reasoning_tokens': 120,
    }
    assert sum(1 for r in calls(log) if r.get('method') == 'session/prompt') == 3


def _usage_totals(repo, events, item):
    result = subprocess.run(
        [sys.executable, '-c',
         'import json, sys; from forge import run_usage; '
         'events = json.load(sys.stdin); '
         'print(json.dumps(run_usage.totals(events, item=sys.argv[1])))',
         item],
        input=json.dumps(events), capture_output=True, text=True, check=True, cwd=repo.path,
    )
    return json.loads(result.stdout)


@pytest.mark.platform
def test_4_autoreview_receipts_record_parallel_passes_retries_failures_and_billing(
        env, monkeypatch, tmp_path):
    """Done-when 1: Autoreview emits one receipt per launched engine process without double counting."""
    import os
    import signal
    import time
    from test_lanes_agents import alive
    from test_round_usage_totals import TOKEN_FIELDS, has_usage, usage_attempts

    repo = env.repo
    item, _ = env.start_fix()

    # 1. Parallel Codex passes with distinct counts plus a sandbox --version probe (no receipt).
    parallel_helper = f'''#!{sys.executable}
from concurrent.futures import ThreadPoolExecutor
import json, subprocess, sys, tempfile
args = sys.argv[1:]
codex = args[args.index("--codex-bin") + 1]
print("model: review-model", flush=True)
print("thinking: high", flush=True)
subprocess.run([codex, "sandbox", "--", codex, "--version"],
               capture_output=True, text=True, check=True)
def run_pass(label):
    subprocess.run([codex, "exec", "--json", "-C", tempfile.mkdtemp(), "-"],
                   input=label, capture_output=True, text=True, check=True)
with ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(run_pass, ("pass-1", "pass-2")))
with open(args[args.index("--json-output") + 1], "w", encoding="utf-8") as out:
    json.dump({report()!r}, out)
'''
    parallel_codex = f'''#!{sys.executable}
import json, sys
if "--version" in sys.argv:
    sys.exit(0)
label = sys.stdin.read().strip()
if label == "pass-1":
    thread, usage = "thread-pass-1", {{"input_tokens": 400, "cached_input_tokens": 100,
                                        "output_tokens": 50, "reasoning_output_tokens": 10}}
elif label == "pass-2":
    thread, usage = "thread-pass-2", {{"input_tokens": 1100, "cached_input_tokens": 700,
                                        "output_tokens": 180, "reasoning_output_tokens": 45}}
else:
    sys.exit(2)
for event in ({{"type": "thread.started", "thread_id": thread}},
              {{"type": "turn.started"}},
              {{"type": "turn.completed", "usage": usage}}):
    print(json.dumps(event), flush=True)
'''
    (tmp_path / 'autoreview' / 'scripts' / 'autoreview').write_text(parallel_helper, 'utf-8')
    conftest._install(repo.bin, 'codex', parallel_codex)
    closed = repo.forge('close', item)
    assert closed.returncode == 0, closed.stdout + closed.stderr

    receipts = usage_attempts(repo, item)
    assert len(receipts) == 2
    assert len({r['attempt_id'] for r in receipts}) == 2
    assert len({r['run_id'] for r in receipts}) == 1
    by_thread = {r['thread_id']: r for r in receipts}
    assert set(by_thread) == {'thread-pass-1', 'thread-pass-2'}
    for r in receipts:
        assert (r['item'], r['activity'], r['family'], r['model'], r['role'],
                r['billing'], r['status']) == (
            item, 'review', 'codex', 'review-model', 'primary', 'unknown', 'completed')
        assert r['starter'] and r['started_at'] and r['ended_at'] and r['duration_seconds'] is not None
    assert {k: by_thread['thread-pass-1'][k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 300,
        'cache_read_tokens': 100,
        'cache_write_5m_tokens': None,
        'cache_write_1h_tokens': None,
        'cache_write_tokens': None,
        'output_tokens': 50,
        'reasoning_tokens': 10,
    }
    assert {k: by_thread['thread-pass-2'][k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 400,
        'cache_read_tokens': 700,
        'cache_write_5m_tokens': None,
        'cache_write_1h_tokens': None,
        'cache_write_tokens': None,
        'output_tokens': 180,
        'reasoning_tokens': 45,
    }
    events = records(repo, 'events.jsonl')
    outer_ends = [
        e for e in events
        if e.get('item') == item and e.get('event') == 'run end' and e.get('kind') == 'review'
    ]
    assert len(outer_ends) == 1 and outer_ends[0]['input_tokens'] == 1500
    assert outer_ends[0]['run_id'] == receipts[0]['run_id']
    parallel_totals = _usage_totals(repo, events, item)
    assert parallel_totals == {
        'attempts': 2,
        'with_usage': 2,
        'unknown': 0,
        'tokens': {
            'uncached_input_tokens': 700,
            'cache_read_tokens': 800,
            'cache_write_5m_tokens': None,
            'cache_write_1h_tokens': None,
            'cache_write_tokens': None,
            'output_tokens': 230,
            'reasoning_tokens': 55,
        },
    }
    assert _usage_totals(repo, events + events, item) == parallel_totals

    # 2. Failed Codex engine process without usage followed by a retry.
    item_retry, _ = env.start(
        "retry-review", "fix/retry-review", ".factory/fixes/retry-review.json",
        {"kind": "fix", "worker": "claude", "why": "Retry a failed review",
         "done_when": "The retry review completes"},
        {"notes.txt": "retry\n"})
    marker = tmp_path / 'review-attempt-count'
    retry_helper = f'''#!{sys.executable}
import json, pathlib, subprocess, sys, tempfile
args = sys.argv[1:]
codex = args[args.index("--codex-bin") + 1]
counter = pathlib.Path({str(marker)!r})
n = int(counter.read_text("utf-8")) + 1 if counter.exists() else 1
counter.write_text(str(n), "utf-8")
print("model: review-model", flush=True)
proc = subprocess.run([codex, "exec", "--json", "-C", tempfile.mkdtemp(), "-"],
                      input=str(n), capture_output=True, text=True)
if proc.returncode != 0:
    print("engine crashed", file=sys.stderr, flush=True)
    sys.exit(proc.returncode)
with open(args[args.index("--json-output") + 1], "w", encoding="utf-8") as out:
    json.dump({report()!r}, out)
'''
    retry_codex = f'''#!{sys.executable}
import json, sys
n = sys.stdin.read().strip()
if n == "1":
    sys.exit(1)
for event in ({{"type": "thread.started", "thread_id": "thread-retry"}},
              {{"type": "turn.completed", "usage": {{"input_tokens": 500, "cached_input_tokens": 200,
                                                   "output_tokens": 80, "reasoning_output_tokens": 10}}}}):
    print(json.dumps(event), flush=True)
'''
    (tmp_path / 'autoreview' / 'scripts' / 'autoreview').write_text(retry_helper, 'utf-8')
    conftest._install(repo.bin, 'codex', retry_codex)
    retried = repo.forge('close', item_retry)
    assert retried.returncode == 0, retried.stdout + retried.stderr

    assert int(marker.read_text('utf-8')) == 2
    retry_receipts = usage_attempts(repo, item_retry)
    assert len(retry_receipts) == 2
    first, second = retry_receipts
    assert first['status'] == 'failed' and first['role'] == 'primary' and not has_usage(first)
    assert second['status'] == 'completed' and second['role'] == 'retry' and has_usage(second)
    assert first['attempt_id'] != second['attempt_id']
    assert first['run_id'] != second['run_id']
    retry_events = records(repo, 'events.jsonl')
    retry_ends = [
        e for e in retry_events
        if e.get('item') == item_retry and e.get('event') == 'run end' and e.get('kind') == 'review'
    ]
    assert len(retry_ends) == 2
    assert {e['run_id'] for e in retry_ends} == {r['run_id'] for r in retry_receipts}
    retry_totals = _usage_totals(repo, retry_events, item_retry)
    assert retry_totals == {
        'attempts': 2,
        'with_usage': 1,
        'unknown': 1,
        'tokens': {
            'uncached_input_tokens': 300,
            'cache_read_tokens': 200,
            'cache_write_5m_tokens': None,
            'cache_write_1h_tokens': None,
            'cache_write_tokens': None,
            'output_tokens': 80,
            'reasoning_tokens': 10,
        },
    }
    assert _usage_totals(repo, retry_events + retry_events, item_retry) == retry_totals

    # 3. Actual OSError launch failure retains one failed receipt with unknown counts per launch.
    item_launch, _ = env.start(
        "launch-fail", "fix/launch-fail", ".factory/fixes/launch-fail.json",
        {"kind": "fix", "worker": "claude", "why": "Fail to launch review engine",
         "done_when": "Failed launches keep unknown receipts"},
        {"notes.txt": "launch-fail\n"})
    launch_marker = tmp_path / 'launch-fail-count'
    launch_helper = f'''#!{sys.executable}
import pathlib, subprocess, sys, tempfile
args = sys.argv[1:]
codex = args[args.index("--codex-bin") + 1]
counter = pathlib.Path({str(launch_marker)!r})
n = int(counter.read_text("utf-8")) + 1 if counter.exists() else 1
counter.write_text(str(n), "utf-8")
proc = subprocess.run([codex, "exec", "--json", "-C", tempfile.mkdtemp(), "-"],
                      input="Review.", capture_output=True, text=True)
sys.stderr.write(proc.stderr)
sys.stderr.flush()
sys.exit(proc.returncode)
'''
    (tmp_path / 'autoreview' / 'scripts' / 'autoreview').write_text(launch_helper, 'utf-8')
    if os.name == 'nt':
        (repo.bin / 'codex.cmd').unlink(missing_ok=True)
        (repo.bin / 'codex').unlink(missing_ok=True)
        (repo.bin / 'codex.exe').write_text('not an executable\n', encoding='utf-8')
    else:
        bad_codex = repo.bin / 'codex'
        bad_codex.write_text('#!/nonexistent/forge-missing-interpreter\n', encoding='utf-8')
        bad_codex.chmod(0o755)
    launch_failed = repo.forge('close', item_launch)
    assert launch_failed.returncode == 1, launch_failed.stdout + launch_failed.stderr
    assert int(launch_marker.read_text('utf-8')) == 2
    launch_receipts = usage_attempts(repo, item_launch)
    assert len(launch_receipts) == 2
    assert [r['role'] for r in launch_receipts] == ['primary', 'retry']
    assert all(r['status'] == 'failed' and r['family'] == 'codex' and not has_usage(r)
               for r in launch_receipts)
    assert len({r['attempt_id'] for r in launch_receipts}) == 2
    launch_events = records(repo, 'events.jsonl')
    launch_ends = [
        e for e in launch_events
        if e.get('item') == item_launch and e.get('event') == 'run end' and e.get('kind') == 'review'
    ]
    assert len(launch_ends) == 2
    assert {e['run_id'] for e in launch_ends} == {r['run_id'] for r in launch_receipts}
    assert _usage_totals(repo, launch_events, item_launch) == {
        'attempts': 2,
        'with_usage': 0,
        'unknown': 2,
        'tokens': dict.fromkeys(TOKEN_FIELDS),
    }

    # 4. Terminating Forge while the engine runs keeps the started receipt against the owning run.
    item_killed, _ = env.start(
        "killed-review", "fix/killed-review", ".factory/fixes/killed-review.json",
        {"kind": "fix", "worker": "claude", "why": "Kill Forge mid-review",
         "done_when": "The started receipt survives termination"},
        {"notes.txt": "killed\n"})
    hold_started = tmp_path / 'codex-hold-started'
    hold_helper = f'''#!{sys.executable}
import subprocess, sys, tempfile
args = sys.argv[1:]
codex = args[args.index("--codex-bin") + 1]
proc = subprocess.run([codex, "exec", "--json", "-C", tempfile.mkdtemp(), "-"],
                      input="Review.", capture_output=True, text=True)
sys.exit(proc.returncode)
'''
    hold_codex = f'''#!{sys.executable}
import os, pathlib, sys, time
pathlib.Path({str(hold_started)!r}).write_text(str(os.getpid()), "utf-8")
time.sleep(60)
'''
    if os.name == 'nt':
        (repo.bin / 'codex.exe').unlink(missing_ok=True)
    (tmp_path / 'autoreview' / 'scripts' / 'autoreview').write_text(hold_helper, 'utf-8')
    conftest._install(repo.bin, 'codex', hold_codex)
    engine_pid = None
    with subprocess.Popen([sys.executable, str(repo.bin / 'forge'), 'close', item_killed],
                          cwd=repo.path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            deadline = time.monotonic() + 30
            while not hold_started.is_file() and time.monotonic() < deadline:
                assert proc.poll() is None, 'forge close exited before the engine started'
                time.sleep(0.05)
            assert hold_started.is_file(), 'stub codex engine never started'
            engine_pid = int(hold_started.read_text('utf-8'))
            if os.name == 'nt':
                proc.kill()
            else:
                os.kill(proc.pid, signal.SIGKILL)
            proc.wait(timeout=30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            if engine_pid is not None:
                deadline = time.monotonic() + 15
                while alive(engine_pid) and time.monotonic() < deadline:
                    time.sleep(0.05)
                if alive(engine_pid):
                    if os.name == 'nt':
                        subprocess.run(['taskkill', '/F', '/PID', str(engine_pid)],
                                       capture_output=True, check=False)
                    else:
                        os.kill(engine_pid, signal.SIGKILL)
    assert engine_pid is not None and not alive(engine_pid)
    killed_receipts = usage_attempts(repo, item_killed)
    assert len(killed_receipts) == 1
    killed_events = records(repo, 'events.jsonl')
    killed_starts = [
        e for e in killed_events
        if e.get('item') == item_killed and e.get('event') == 'run start' and e.get('kind') == 'review'
    ]
    assert len(killed_starts) == 1
    k = killed_receipts[0]
    assert (k['item'], k['activity'], k['family'], k['role'], k['status'], k['run_id']) == (
        item_killed, 'review', 'codex', 'primary', 'started', killed_starts[0]['id'])
    assert k['starter'] and k['started_at'] and not has_usage(k)
    expected_killed = {
        'attempts': 1,
        'with_usage': 0,
        'unknown': 1,
        'tokens': dict.fromkeys(TOKEN_FIELDS),
    }
    assert _usage_totals(repo, killed_events, item_killed) == expected_killed
    synthetic_end = {
        'event': 'run end', 'id': 'synth-end', 'run_id': killed_starts[0]['id'],
        'item': item_killed, 'kind': 'review', 'outcome': 'interrupted',
        'input_tokens': 999, 'output_tokens': 111,
    }
    assert _usage_totals(repo, killed_events + [synthetic_end], item_killed) == expected_killed

    # 5. Claude review: cache split, provider model, apiKeySource billing (env key alone is not proof),
    # and measured zero tokens preserved.
    item_claude, _ = env.start(
        "claude-review", "fix/claude-review", ".factory/fixes/claude-review.json",
        {"kind": "fix", "worker": "codex", "why": "Review with Claude",
         "done_when": "The Claude review records cache splits"},
        {"notes.txt": "claude\n"})
    claude_helper = f'''#!{sys.executable}
import json, subprocess, sys
args = sys.argv[1:]
print("model: fallback-model", flush=True)
subprocess.run([args[args.index("--claude-bin") + 1], "--print", "--output-format", "stream-json"],
               input="Review.", capture_output=True, text=True, check=True)
with open(args[args.index("--json-output") + 1], "w", encoding="utf-8") as out:
    json.dump({report()!r}, out)
'''
    claude_stream = f'''#!{sys.executable}
import json, os, sys
sys.stdin.read()
print(json.dumps({{"type": "system", "subtype": "init", "session_id": "sess-init",
                  "model": "claude-sonnet-4-5",
                  "apiKeySource": os.environ.get("STUB_CLAUDE_API_KEY_SOURCE", "none")}}), flush=True)
print(json.dumps({{"type": "result", "subtype": "success", "session_id": "sess-init",
                  "uuid": "r1",
                  "usage": json.loads(os.environ["STUB_CLAUDE_REVIEW_USAGE"])}}), flush=True)
'''
    env.commit(repo.path, "forge.toml",
               (repo.path / "forge.toml").read_text("utf-8") + '\ntools = "claude"\nreviews = "claude"\n')
    repo.git("push", "-q", "origin", "main")
    _claude_only(tmp_path, monkeypatch, repo.bin, claude_helper)
    conftest._install(repo.bin, 'claude', claude_stream)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-env-not-proof')
    monkeypatch.setenv('STUB_CLAUDE_API_KEY_SOURCE', 'none')
    monkeypatch.setenv('STUB_CLAUDE_REVIEW_USAGE', json.dumps({
        'input_tokens': 10,
        'cache_read_input_tokens': 800,
        'cache_creation_input_tokens': 110,
        'cache_creation': {'ephemeral_5m_input_tokens': 30, 'ephemeral_1h_input_tokens': 60},
        'output_tokens': 120,
    }))
    done_unknown = repo.forge('close', item_claude)
    assert done_unknown.returncode == 0, done_unknown.stdout + done_unknown.stderr
    c_receipts = usage_attempts(repo, item_claude)
    assert len(c_receipts) == 1
    c_receipt = c_receipts[0]
    assert (c_receipt['family'], c_receipt['model'], c_receipt['billing'], c_receipt['status']) == (
        'claude', 'claude-sonnet-4-5', 'unknown', 'completed')
    c_events = records(repo, 'events.jsonl')
    assert _usage_totals(repo, c_events, item_claude) == {
        'attempts': 1,
        'with_usage': 1,
        'unknown': 0,
        'tokens': {
            'uncached_input_tokens': 10,
            'cache_read_tokens': 800,
            'cache_write_5m_tokens': 30,
            'cache_write_1h_tokens': 60,
            'cache_write_tokens': 20,
            'output_tokens': 120,
            'reasoning_tokens': None,
        },
    }

    item_claude_zero, _ = env.start(
        "claude-zero", "fix/claude-zero", ".factory/fixes/claude-zero.json",
        {"kind": "fix", "worker": "codex", "why": "Review with zero tokens",
         "done_when": "Measured zero tokens are preserved"},
        {"notes.txt": "zero\n"})
    monkeypatch.setenv('STUB_CLAUDE_API_KEY_SOURCE', 'ANTHROPIC_API_KEY')
    monkeypatch.setenv('STUB_CLAUDE_REVIEW_USAGE', json.dumps({'input_tokens': 0, 'output_tokens': 0}))
    done_zero = repo.forge('close', item_claude_zero)
    assert done_zero.returncode == 0, done_zero.stdout + done_zero.stderr
    z_receipts = usage_attempts(repo, item_claude_zero)
    assert len(z_receipts) == 1
    z_receipt = z_receipts[0]
    assert (z_receipt['family'], z_receipt['model'], z_receipt['billing'], z_receipt['status']) == (
        'claude', 'claude-sonnet-4-5', 'api_key', 'completed')
    assert has_usage(z_receipt)
    z_events = records(repo, 'events.jsonl')
    assert _usage_totals(repo, z_events, item_claude_zero) == {
        'attempts': 1,
        'with_usage': 1,
        'unknown': 0,
        'tokens': {
            'uncached_input_tokens': 0,
            'cache_read_tokens': None,
            'cache_write_5m_tokens': None,
            'cache_write_1h_tokens': None,
            'cache_write_tokens': None,
            'output_tokens': 0,
            'reasoning_tokens': None,
        },
    }
