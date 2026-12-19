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
    """Done-when 1: headless Claude builds, commit nudges and plan reads emit per-attempt receipts."""
    from test_round_usage_totals import TOKEN_FIELDS, usage_attempts

    repo = env.repo
    setup(repo)
    where = new_story(repo, 'SHOP')
    (where / 'plans' / 'SHOP.md').write_text(DOC, 'utf-8')
    repo.enable_claude_sdk()
    edge = repo.bin / 'claude_agent_sdk/__init__.py'
    edge.write_text(edge.read_text('utf-8').replace(
        'yield ResultMessage(session_id=session, result=os.environ.get(\n'
        '        "STUB_CLAUDE_RESULT", "stub claude: built it\\n"))',
        'usage_seq = json.loads(os.environ.get("STUB_CLAUDE_USAGES", "[]"))\n'
        '    n = len(log.read_text("utf-8").splitlines())\n'
        '    picked = usage_seq[min(n - 1, len(usage_seq) - 1)] if usage_seq else '
        '{"input_tokens": 10, "output_tokens": 5}\n'
        '    yield ResultMessage(session_id=session, result=os.environ.get(\n'
        '        "STUB_CLAUDE_RESULT", "stub claude: built it\\n"), usage=picked)'),
        encoding='utf-8')

    # Plan read with explicit 5m and 1h cache-write split plus unsplit remainder.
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
    assert (r['activity'], r['family'], r['model'], r['role'], r['billing'], r['status']) == (
        'read', 'claude', 'opus', 'primary', 'unknown', 'completed')
    assert r['starter'] and r['duration_seconds'] is not None and r['thread_id']
    assert {k: r[k] for k in TOKEN_FIELDS} == {
        'uncached_input_tokens': 10,
        'cache_read_tokens': 800,
        'cache_write_5m_tokens': 30,
        'cache_write_1h_tokens': 60,
        'cache_write_tokens': 20,
        'output_tokens': 120,
        'reasoning_tokens': None,
    }

    # Build with unspecified cache write, ANTHROPIC_API_KEY in env (must stay unknown billing),
    # then a commit nudge reporting measured zero usage.
    item, folder = env.start_fix()
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-test-not-proof')
    monkeypatch.setenv('STUB_CLAUDE_LEAVE', str(folder / 'dirty.txt'))
    monkeypatch.setenv('STUB_CLAUDE_COMMIT_FROM', '2')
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
    assert [b['role'] for b in build_receipts] == ['primary', 'nudge']
    assert all(b['activity'] == 'build' and b['family'] == 'claude' and b['billing'] == 'unknown'
               for b in build_receipts)
    assert build_receipts[0]['cache_write_tokens'] == 50
    assert build_receipts[0]['cache_write_5m_tokens'] is None
    assert build_receipts[0]['cache_write_1h_tokens'] is None
    assert build_receipts[1]['uncached_input_tokens'] == 0
    assert build_receipts[1]['output_tokens'] == 0
    assert sum(b['uncached_input_tokens'] or 0 for b in build_receipts) == 100
    assert sum(b['output_tokens'] or 0 for b in build_receipts) == 20
