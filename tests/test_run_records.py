"""Command-boundary proof for stage times and actionable run/question occurrences."""
import json
import os
import sys
from datetime import datetime
from uuid import UUID

import pytest

from test_close import env  # noqa: F401
from test_codex_worker import _codex_repo, sdk_data  # noqa: F401
from test_worker import install_claude
from test_upgrade_command import Upgrade, unsynced_up  # noqa: F401
from test_story import DOC, new_story, setup

pytestmark = pytest.mark.platform

STORY = "FORGE-MOD-1-RUNS"


@pytest.fixture(autouse=True)
def coordinating_worker_environment(monkeypatch):
    # Close runs the suite as a worker; repo must clear this before launching Forge.
    monkeypatch.setenv("FORGE_WORKER", "1")


def records(repo, name):
    path = repo.path / '.git' / 'forge' / name
    return [json.loads(line) for line in path.read_text('utf-8').splitlines()]


def require_worker_environment(path):
    inherited = os.environ.get("FORGE_WORKER")
    assert inherited != "1", "repo must isolate the launcher's environment"
    # Assert at the external process edge, before it can supply a result to Forge.
    source = path.read_text('utf-8')
    lines = source.splitlines(keepends=True)
    lines.insert(1, 'import os\nassert os.environ.get("FORGE_WORKER") == "1"\n')
    path.write_text(''.join(lines), 'utf-8')


def configure(env):
    repo = env.repo
    install_claude(repo)
    config = repo.path / 'forge.toml'
    command = f'"{sys.executable}" -c "print(123)"'
    config.write_text(config.read_text('utf-8') +
                      'test_place = "local"\n'
                      'models.lite = { model = "sonnet", effort = "medium" }\n'
                      f'test = {json.dumps(command)}\nfast_test = {json.dumps(command)}\n', 'utf-8')
    repo.git('add', 'forge.toml')
    repo.git('commit', '-q', '-m', 'Configure runs')
    repo.git('push', '-q', 'origin', 'main')
    return repo


@pytest.mark.parametrize('family', ['claude', 'codex', 'docs', 'cached', 'adopted'])
def test_2_each_round_records_worker_tests_review_and_ci_times(env, monkeypatch, request, family):
    # Older timing tests cover durations, but not the round association or close's test stage.
    env.repo.enable_claude_sdk()
    if family == 'docs':
        _docs_only_close_records_skipped_tests(env)
        return
    if family == 'cached':
        _cached_test_result_is_recorded_as_skipped(env)
        return
    if family == 'adopted':
        request.getfixturevalue("claude_session")  # its Codex worker runs through the kit
        _previously_adopted_client_records_runs_after_upgrade(
            request.getfixturevalue('unsynced_up'), monkeypatch,
            request.getfixturevalue('sdk_data'))
        return
    repo = env.repo
    if family == 'claude':
        configure(env)
        require_worker_environment(repo.bin / 'claude_agent_sdk' / '__init__.py')
        item, where = env.start_fix()
    else:
        request.getfixturevalue("claude_session")
        where, _ = _codex_repo(repo, monkeypatch, request.getfixturevalue('sdk_data'))
        require_worker_environment(repo.bin / 'codex-app-server')
        stub = repo.bin / 'codex-app-server'
        # Real provider turns have distinct ids, including a commit nudge's turn.
        stub.write_text(stub.read_text('utf-8').replace('def main():',
            'def main():\n    global TURN').replace('turns += 1',
            'turns += 1\n            TURN = "turn-stub-" + str(1 + sum('
            '"turn_started" in line for line in LOG.read_text("utf-8").splitlines()))'), 'utf-8')
        item = 'BOARD/PAGE'
        config = where / 'forge.toml'
        command = f'"{sys.executable}" -c "print(123)"'
        settings = "\n".join(line for line in config.read_text('utf-8').splitlines()
                               if line.partition("=")[0].strip() != "test_place")
        env.commit(where, 'forge.toml', 'test_place = "local"\n'
                   'checks = ["tests", "forge-pr-check"]\n'
                   + f'test = {json.dumps(command)}\nfast_test = {json.dumps(command)}\n'
                   + settings + "\n")
        # Coordinator test settings belong on main, not to the timing task's diff.
        Upgrade(env, env.tmp).on_main('forge.toml', config.read_text('utf-8'))
    require_worker_environment(env.queue.parent / 'autoreview' / 'scripts' / 'autoreview')
    for number in (1, 2):
        # A commit nudge finishes this round, even though Codex logs another turn.
        (where / 'app.py').write_text(f'print({number + 100})\n', 'utf-8')
        monkeypatch.setenv('STUB_CLAUDE_COMMIT_FROM' if family == 'claude'
                           else 'STUB_CODEX_COMMIT_FROM', str(number * 2))
        worked = repo.forge('work', item)
        assert worked.returncode == 0, worked.stderr
        assert 'asks it once' in worked.stdout
        proof_key = 'Done when' if family == 'claude' else '1'
        repo.git('commit', '--allow-empty', '-q', '-m', 'Record the worker timing proof', '-m',
                 f'Proof list:\n- {proof_key}: check: synthetic worker timing fixture', cwd=where)
        closed = repo.forge('close', item)
        assert closed.returncode == 0, closed.stderr
    timings = records(repo, 'timings.jsonl')
    # Close runs tests and review side by side, so their rows can end in either order.
    assert sorted((row['round'], row['step'], row['outcome']) for row in timings) == [
        (number, step, outcome) for number in (1, 2) for step, outcome in
        [('review', 'clean'), ('test run', 'passed'), ('worker round', 'completed')]]
    for row in timings:
        assert row['item'] == item
        assert row['seconds'] > 0
        datetime.fromisoformat(row['start'])
    events = records(repo, 'events.jsonl')
    assert len({row['id'] for row in events}) == len(events)
    assert [row['round'] for row in events if row['event'] == 'review result'] == [1, 2]
    for row in events:
        UUID(row['id'])
    starts = [row for row in events if row['event'] == 'run start']
    ends = [row for row in events if row['event'] == 'run end']
    assert starts and {row['id'] for row in starts} == {row['run_id'] for row in ends}


def _docs_only_close_records_skipped_tests(env):
    repo = configure(env)
    item, _ = env.start_fix({'README.md': '# Hello\n'})
    closed = repo.forge('close', item)
    assert closed.returncode == 0, closed.stderr
    tests = [row for row in records(repo, 'timings.jsonl') if row['step'] == 'test run']
    assert len(tests) == 1 and tests[0]['outcome'] == 'skipped'


@pytest.mark.parametrize('case', [
    'questions_claude', 'questions_codex', 'readers_claude', 'readers_codex',
    'reviewers_claude', 'reviewers_codex', 'failed_test', 'failed_review', 'failed_worker',
    'control_codex',
    'signoff_codex',
] + [f'nudge_{turn}_{family}' for turn in ('initial', 'nudge', 'both', 'failed')
     for family in ('claude', 'codex', 'design')])
def test_3_run_and_question_occurrences(env, repo, monkeypatch, request, tmp_path, case):
    action, family = case.split('_', 1)
    if action == 'questions':
        _repeated_worker_questions(env, monkeypatch, request, family)
    elif action == 'readers':
        _readers_inherit_worker_environment(repo, monkeypatch, request, family)
    elif action == 'reviewers':
        _review_processes_inherit_worker_environment(env, tmp_path, monkeypatch, family)
    elif action == 'control':
        _control_requests_do_not_start_agent_runs(env, monkeypatch, request)
    elif action == 'nudge':
        question_turn, family = family.split('_')
        _worker_questions_survive_a_commit_nudge(env, monkeypatch, request, family, question_turn)
    elif action == 'signoff':
        _signoff_review_results_have_fresh_ids(repo, tmp_path, monkeypatch)
    else:
        _failures_keep_run_end_occurrences(env, monkeypatch, family)


def _repeated_worker_questions(env, monkeypatch, request, family):
    # The external agent supplies text only; Forge must detect, persist and pause on it itself.
    env.repo.enable_claude_sdk()
    repo = env.repo
    question = 'Question: May I use the existing parser?'
    if family == 'codex':
        request.getfixturevalue("claude_session")
        _codex_repo(repo, monkeypatch, request.getfixturevalue('sdk_data'))
        require_worker_environment(repo.bin / 'codex-app-server')
        item = 'BOARD/PAGE'
        monkeypatch.setenv('STUB_SAY', '\n\n' + question)
    else:
        configure(env)
        stub = repo.bin / 'claude_agent_sdk' / '__init__.py'
        require_worker_environment(stub)
        monkeypatch.setenv('STUB_CLAUDE_RESULT', '\n\n' + question)
        item, _ = env.start_fix()
    for args in [(), ('--note', 'Yes, use it.')]:
        worked = repo.forge('work', item, *args)
        assert worked.returncode == 0, worked.stderr
        assert question in worked.stdout
        blocked = repo.forge('work', item)
        assert blocked.returncode != 0 and 'waiting for an answer' in blocked.stderr
    events = records(repo, 'events.jsonl')
    questions = [row for row in events if row['event'] == 'worker question']
    assert [row['question'] for row in questions] == [question, question]
    assert [row['round'] for row in questions] == [1, 2]
    assert questions[0]['id'] != questions[1]['id']
    ends = [row for row in events if row['event'] == 'run end' and row['item'] == item]
    assert len(ends) >= 2 and len({row['id'] for row in ends}) == len(ends)


def _readers_inherit_worker_environment(repo, monkeypatch, request, family):
    repo.enable_claude_sdk()
    setup(repo)
    where = new_story(repo, 'SHOP')
    (where / 'plans' / 'SHOP.md').write_text(DOC, 'utf-8')
    if family == 'claude':
        require_worker_environment(repo.bin / 'claude_agent_sdk/__init__.py')
    else:
        import os
        from conftest import ROOT, _install
        sdk = request.getfixturevalue('sdk_data')
        monkeypatch.setenv('XDG_DATA_HOME', str(sdk))
        # Every Codex turn now requires project trust so Forge's hooks run, including cold reads.
        home = repo.path.parent / 'reader-codex-home'
        home.mkdir()
        (home / 'config.toml').write_text(
            f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', 'utf-8')
        monkeypatch.setenv('CODEX_HOME', str(home))
        _install(repo.bin, 'codex-app-server',
                 (ROOT / 'tests' / 'stubs' / 'codex-app-server').read_text('utf-8'))
        require_worker_environment(repo.bin / 'codex-app-server')
        program = repo.bin / ('codex-app-server.cmd' if os.name == 'nt' else 'codex-app-server')
        monkeypatch.setenv('CODEX_BIN', str(program))
        monkeypatch.delenv('CODEX_THREAD_ID')
        monkeypatch.setenv('CLAUDECODE', '1')
        config = where / 'forge.toml'
        config.write_text(config.read_text('utf-8') +
                          'models.grill.codex = { model = "gpt-6-sol", effort = "high" }\n',
                          'utf-8')
    read = repo.forge('read', 'SHOP')
    assert read.returncode == 0, read.stderr
    events = [row for row in records(repo, 'events.jsonl') if row.get('kind') == 'read']
    # Agent admission is now recorded alongside the original reader run.
    assert [row['event'] for row in events] == [
        'lane joined', 'lane admitted', 'run start', 'run end', 'lane left']
    assert events[3]['run_id'] == events[2]['id']
    assert events[0]['lane_id'] == events[1]['lane_id'] == events[4]['lane_id']
    assert events[4]['end_known'] is True


def _failures_keep_run_end_occurrences(env, monkeypatch, failure):
    repo = configure(env)
    item, where = env.start_fix()
    if failure == 'worker':
        monkeypatch.setenv('STUB_CLAUDE_EXIT', '3')
        failed = repo.forge('work', item)
        step = 'worker round'
    else:
        if failure == 'test':
            config = where / 'forge.toml'
            env.commit(where, 'forge.toml', config.read_text('utf-8').replace(
                'print(123)', 'raise SystemExit(1)'))
            Upgrade(env, env.tmp).on_main('forge.toml', config.read_text('utf-8'))
            step = 'test run'
        else:
            from test_close import FAILED
            env.reviews(FAILED)
            step = 'review'
        failed = repo.forge('close', item)
    assert failed.returncode != 0
    assert any(row['step'] == step and row['outcome'] == 'failed'
               for row in records(repo, 'timings.jsonl'))
    events = records(repo, 'events.jsonl')
    assert any(row['event'] == 'run end' and row['outcome'] == 'failed' for row in events)
    if failure == 'review':
        assert any(row['event'] == 'review result' and row['outcome'] == 'failed'
                   for row in events)


def _review_processes_inherit_worker_environment(env, tmp_path, monkeypatch, family):
    from conftest import _install
    from test_claude_review_reads_the_checkout import HELPER
    from test_close import report
    repo = env.repo
    helper = HELPER.format(python=sys.executable, report=report())
    if family == 'claude':
        from test_fix_reviews_always_run_on_codex_so_a_team_wi import _claude_only
        _claude_only(tmp_path, monkeypatch, repo.bin, helper)
        _install(repo.bin, 'claude', f'#!{sys.executable}\nimport sys\nsys.stdin.read()\n')
        require_worker_environment(repo.bin / 'claude')
    else:
        require_worker_environment(repo.bin / 'codex')
    item, _ = env.start_fix()
    closed = repo.forge('close', item)
    assert closed.returncode == 0, closed.stderr


def _control_requests_do_not_start_agent_runs(env, monkeypatch, request):
    from test_chatview_start import _ready
    from test_codex_worker import _sent
    repo = env.repo
    request.getfixturevalue("claude_session")  # its Codex worker runs through the kit
    where, calls = _ready(repo, monkeypatch, request.getfixturevalue('sdk_data'))
    config = where / 'forge.toml'
    # Preserve Windows line endings so main adds checks without rewriting task settings.
    Upgrade(env, env.tmp).on_main('forge.toml', 'checks = ["tests", "forge-pr-check"]\n'
                                + config.read_bytes().decode('utf-8'))
    worked = repo.forge('work', 'BOARD/PAGE')
    assert worked.returncode == 0, worked.stderr
    env.gh.respond('pr', 'view', stdout=json.dumps({
        'number': 7, 'url': 'https://github.com/acme/board/pull/7',
        'headRefName': 'task/BOARD-PAGE'}))
    closed = repo.forge('close', 'BOARD/PAGE')
    assert closed.returncode == 0, closed.stderr
    assert _sent(calls, 'thread/attachment/add')
    # Attaching the PR uses the SDK but starts no turn; it must not wake the session as a run end.
    runs = [row for row in records(repo, 'events.jsonl')
            if row.get('kind') == 'work']
    # Joining and leaving the worker lane are lifecycle evidence, not extra SDK turns.
    assert [row['event'] for row in runs] == [
        'lane joined', 'lane admitted', 'run start', 'run end', 'lane left']
    assert runs[3]['outcome'] == 'completed'
    assert runs[3]['run_id'] == runs[2]['id']
    assert runs[0]['lane_id'] == runs[1]['lane_id'] == runs[4]['lane_id']
    assert runs[4]['end_known'] is True


def _worker_questions_survive_a_commit_nudge(env, monkeypatch, request, family, question_turn):
    # Agents supply text; Forge must retain the question and refuse another unanswered round.
    env.repo.enable_claude_sdk()
    repo = env.repo
    question = 'Question: May I use the existing parser?'
    second = 'Question: Should I also update the caller?'
    initial = question if question_turn != 'nudge' else ''
    nudged = second if question_turn == 'both' else question if question_turn == 'nudge' else ''
    if family == 'codex':
        request.getfixturevalue("claude_session")
        where, _ = _codex_repo(repo, monkeypatch, request.getfixturevalue('sdk_data'))
        item = 'BOARD/PAGE'
        stub = repo.bin / 'codex-app-server'
        source = stub.read_text('utf-8').replace(
            'turns += 1',
            f'turns += 1\n            os.environ["STUB_SAY"] = "\\n\\n" + '
            f'({nudged!r} if "Your turn ended" in params["input"][0]["text"] else {initial!r})')
        monkeypatch.setenv('STUB_CODEX_COMMIT_FROM', '2')
        if question_turn == 'failed':
            source = source.replace('turns += 1',
                'turns += 1\n            status = "failed" if "Your turn ended" in '
                'params["input"][0]["text"] else "completed"')
    else:
        configure(env)
        if family == 'design':
            from test_task import story
            story(repo)
            started = repo.forge('task', 'start', 'BOARD/PAGE')
            assert started.returncode == 0, started.stderr
            where = repo.path.parent / 'repo-BOARD-PAGE'
            item = 'BOARD/PAGE'
            config = where / 'forge.toml'
            env.commit(where, 'forge.toml', config.read_text('utf-8').replace(
                'repo = "forge-source"', 'repo = "client"') +
                'models.design.claude = { model = "sonnet", effort = "medium" }\n')
        else:
            item, where = env.start_fix()
        stub = repo.bin / 'claude_agent_sdk' / '__init__.py'
        source = stub.read_text('utf-8').replace('    yield ResultMessage(session_id=session',
            f'    os.environ["STUB_CLAUDE_RESULT"] = "\\n\\n" + '
            f'({nudged!r} if "Your turn ended" in prompt else {initial!r})\n'
            '    yield ResultMessage(session_id=session')
        monkeypatch.setenv('STUB_CLAUDE_COMMIT_FROM', '2')
        if question_turn == 'failed':
            source = source.replace('status = int(os.environ.get("STUB_CLAUDE_EXIT", "0"))',
                                    'status = 3 if "Your turn ended" in prompt else 0')
    stub.write_text(source, 'utf-8')
    (where / 'pending.py').write_text('print(1)\n', 'utf-8')
    worked = repo.forge('work', item)
    assert (worked.returncode == 0) == (question_turn != 'failed'), worked.stdout + worked.stderr
    assert 'asks it once' in worked.stdout
    assert repo.git('status', '--porcelain', cwd=where) == ''
    blocked = repo.forge('work', item)
    assert blocked.returncode != 0 and 'waiting for an answer' in blocked.stderr
    expected = [text for text in (initial, nudged) if text]
    assert all(text in blocked.stderr for text in expected)
    questions = [row for row in records(repo, 'events.jsonl')
                 if row['event'] == 'worker question']
    assert len(questions) == 1
    assert questions[0]['question'] == '\n\n'.join(expected)
    UUID(questions[0]['id'])
    pending = repo.path / '.git/forge/threads' / (
        'task' if '/' in item else 'fix') / f'{item}.json'
    saved = json.loads(pending.read_text('utf-8'))
    assert saved['question_id'] == questions[0]['id']
    closed = repo.forge('close', item)
    assert closed.returncode != 0 and 'waiting for an answer' in closed.stderr
    assert json.loads(pending.read_text('utf-8'))['question_id'] == saved['question_id']


def _signoff_review_results_have_fresh_ids(repo, tmp_path, monkeypatch):
    from test_proto_signoff import _client, _decision, SOL_HIGH
    from test_close import finding, report, FAILED
    fix, answers, queue = _client(repo, tmp_path / 'signoff', monkeypatch)
    _decision(fix, answers)
    # Test audit: keep the blocked/failed/clean occurrence contract. A normal
    # P1 no longer holds prototype sign-off; use the existing P0 fixture instead.
    # All event, outcome and fresh-ID assertions remain at the real CLI boundary.
    for index, (outcome, reply) in enumerate([('blocked', {'say': SOL_HIGH, 'report': report(
            finding('P0', 'Prototype fails'))}), ('failed', FAILED),
            ('clean', {'say': SOL_HIGH, 'report': report()})]):
        answers_for_run = [reply]
        queue.write_text(json.dumps(answers_for_run), 'utf-8')
        done = repo.forge('decision', 'accept', 'client-signoff', '--by', 'Ravi', cwd=fix)
        assert (done.returncode == 0) == (outcome == 'clean'), done.stdout + done.stderr
        results = [row for row in records(repo, 'events.jsonl')
                   if row['event'] == 'review result' and row['item'] == 'client-signoff']
        assert results[-1]['outcome'] == outcome
        assert results[-1]['item'] == 'client-signoff'
    assert len(results) == 3 and len({row['id'] for row in results}) == 3
    for row in results:
        UUID(row['id'])


def _cached_test_result_is_recorded_as_skipped(env):
    from test_close import FAILED, CLEAN
    repo = configure(env)
    item, _ = env.start_fix()
    env.reviews(FAILED, FAILED, CLEAN)
    assert repo.forge('close', item).returncode != 0
    closed = repo.forge('close', item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert 'already passed on this machine' in closed.stdout
    tests = [row for row in records(repo, 'timings.jsonl') if row['step'] == 'test run']
    assert [row['outcome'] for row in tests] == ['passed', 'skipped']
    runs = [row for row in records(repo, 'events.jsonl')
            if row['event'] == 'run start' and row['kind'] == 'test']
    assert len(runs) == 1


def _previously_adopted_client_records_runs_after_upgrade(unsynced_up, monkeypatch, sdk_data):
    import os
    import subprocess
    from conftest import ROOT, _install
    from test_upgrade_command import _repo_adopted_on_the_previous_release, NAME, RELEASE
    up = unsynced_up
    _repo_adopted_on_the_previous_release(up)
    repo = up.repo
    _install(repo.bin, 'codex-app-server', (ROOT / 'tests/stubs/codex-app-server').read_text('utf-8'))
    monkeypatch.setenv('CODEX_BIN', str(repo.bin / (
        'codex-app-server.cmd' if os.name == 'nt' else 'codex-app-server')))
    monkeypatch.setenv('XDG_DATA_HOME', str(sdk_data))
    home = up.tmp / 'codex-home'
    home.mkdir()
    (home / 'config.toml').write_text(
        f'[projects.{json.dumps(str(repo.path))}]\ntrust_level = "trusted"\n', 'utf-8')
    monkeypatch.setenv('CODEX_HOME', str(home))
    question = 'Question: May I reuse the existing client parser?'
    monkeypatch.setenv('STUB_SAY', '\n\n' + question)
    command = [sys.executable, str(up.tmp / 'releases' / RELEASE / 'forge'), 'work', NAME]
    worked = subprocess.run(command, cwd=up.folder, capture_output=True, text=True, timeout=60)
    assert worked.returncode == 0, worked.stdout + worked.stderr
    blocked = subprocess.run(command, cwd=up.folder, capture_output=True, text=True, timeout=60)
    assert blocked.returncode != 0 and question in blocked.stderr
    events = records(repo, 'events.jsonl')
    assert {'run start', 'run end', 'review result', 'worker question'} <= {
        row['event'] for row in events}
    assert len({row['id'] for row in events}) == len(events)
    timings = records(repo, 'timings.jsonl')
    assert any(row['step'] == 'worker round' and row['round'] == 1 for row in timings)
    assert any(row['step'] == 'CI wait' and row['outcome'] == 'passed' for row in timings)
    assert not any(row['step'] == 'test run' for row in timings)
    assert {'review', 'CI wait', 'worker round'} <= {row['step'] for row in timings}
    assert all(row['seconds'] > 0 for row in timings)
