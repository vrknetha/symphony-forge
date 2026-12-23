"""Claude Code's plugin CLI stand-in shared by command tests.

It keeps marketplace rows and installed plugins with their scopes in a state file, so a
second sync sees the first one's results. Like Claude Code, adding a source that is already
registered succeeds and keeps the old name, installing needs the marketplace, and removing
a marketplace also removes the plugins installed from it. A row's 'scopes' (user when absent)
are the settings that declare it: removing with --scope drops only that declaration, and the
row stays listed while another scope declares it. The listed rows do not show 'scopes'.
Each install or update writes the plugin's .claude-plugin/plugin.json under the installPath
that the list shows; the symphonyforge files carry the name in the state's 'manifest'.
"""

import json
import sys

from conftest import _install


NEW = {'name': 'symphonyforge', 'source': 'github', 'repo': 'knacklabs/symphonyforge'}

CLAUDE = """#!{python}
import json, os, pathlib, sys
here = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(here / 'claude-calls.jsonl', 'a', encoding='utf-8') as log:
    log.write(json.dumps(args) + '\\n')
path = here / 'claude-state.json'
state = json.loads(path.read_text('utf-8'))
markets, plugins = state['markets'], state['plugins']
settings_path = (pathlib.Path(os.environ['CLAUDE_CONFIG_DIR']) / 'settings.json'
                 if os.environ.get('CLAUDE_CONFIG_DIR') else None)

def fail(message):
    sys.stderr.write(message + '\\n')
    sys.exit(1)

if args == ['--version']:
    print(state['version'] + ' (Claude Code)')
    sys.exit(0)
if args[:1] != ['plugin']:  # such as the claude update that forge upgrade runs
    sys.exit(0)
if args == ['plugin', 'marketplace', 'list', '--json']:
    print(json.dumps([{{k: v for k, v in row.items() if k != 'scopes'}} for row in markets]))
    sys.exit(0)
if args == ['plugin', 'list', '--json']:
    print(json.dumps([{{**row, 'installPath': str(here / 'claude-plugins' / row['id'].replace('@', '-'))}}
                      for row in plugins]))
    sys.exit(0)
if state['offline'] is True or state['offline'] in (args[1], ' '.join(args[1:3])):
    fail('Network unavailable\\nretry later')
if state['offline'] == 'second marketplace add' and args[1:3] == ['marketplace', 'add']:
    seen = state.get('add_calls', 0) + 1
    state['add_calls'] = seen
    path.write_text(json.dumps(state), encoding='utf-8')
    if seen >= 2:
        cfg_dir = os.environ.get('CLAUDE_CONFIG_DIR')
        if cfg_dir:
            sp = pathlib.Path(cfg_dir) / 'settings.json'
            if sp.is_file():
                cur = json.loads(sp.read_text('utf-8'))
                cur['concurrent'] = True
                sp.write_text(json.dumps(cur), encoding='utf-8')
        fail('Network unavailable on retry\\nretry later')
names = [row['name'] for row in markets]
if args[1:3] == ['marketplace', 'add']:
    source = args[3]
    if any(source in (row.get('repo'), row.get('url')) for row in markets):
        print('Marketplace already added')
    else:
        entry = ({{'source': 'git', 'url': source}} if '://' in source
                 else {{'source': 'github', 'repo': source}})
        name = source.rstrip('/').removesuffix('.git').rsplit('/', 1)[-1]
        existing = next((row for row in markets if row['name'] == name), None)
        if existing:
            scopes = existing.get('scopes', ['user'])
            settings = (json.loads(settings_path.read_text('utf-8'))
                        if settings_path and settings_path.is_file() else None)
            declared = (settings.get('extraKnownMarketplaces') or {{}}).get(name) if isinstance(settings, dict) else None
            if 'user' in scopes and (settings_path is None or (declared and declared.get('source') != entry)):
                fail('Cannot add marketplace "' + name + '": its source doesn\\'t match its '
                     'extraKnownMarketplaces entry in user or managed settings; '
                     'add it from the source that entry lists, or change the entry.')
            existing.pop('repo', None)
            existing.pop('url', None)
            existing.update(entry)
            if 'user' not in scopes:
                existing['scopes'] = [*scopes, 'user']
            if isinstance(settings, dict):
                settings.setdefault('extraKnownMarketplaces', {{}})[name] = {{'source': entry}}
                settings_path.write_text(json.dumps(settings), encoding='utf-8')
        else:
            markets.append({{'name': name, **entry}})
elif args[1:3] == ['marketplace', 'update']:
    if args[3] not in names:
        fail('Marketplace not found: ' + args[3])
elif args[1:3] == ['marketplace', 'remove']:
    if args[3] not in names or args[4:] not in ([], ['--scope', 'user'], ['--scope', 'project']):
        fail('Cannot remove marketplace: ' + ' '.join(args[3:]))
    row = markets[names.index(args[3])]
    scopes = row.get('scopes', ['user'])
    if args[4:] and args[5] not in scopes:
        fail('Marketplace ' + args[3] + ' is not declared in ' + args[5] + ' settings')
    row['scopes'] = [scope for scope in scopes if args[4:] and scope != args[5]]
    if not row['scopes']:
        markets.remove(row)
        plugins[:] = [row for row in plugins if not row['id'].endswith('@' + args[3])]
    if settings_path and settings_path.is_file() and args[4:] in ([], ['--scope', 'user']):
        settings = json.loads(settings_path.read_text('utf-8'))
        if isinstance(settings.get('extraKnownMarketplaces'), dict):
            settings['extraKnownMarketplaces'].pop(args[3], None)
            settings_path.write_text(json.dumps(settings), encoding='utf-8')
elif args[1] in ('install', 'update', 'uninstall'):
    plugin, scope = args[2], args[args.index('--scope') + 1]
    mine = [row for row in plugins if row['id'] == plugin and row['scope'] == scope]
    if args[1] == 'install':
        if plugin.split('@')[1] not in names:
            fail('Plugin not found: ' + plugin)
        plugins[:] = [row for row in plugins if row not in mine] + [
            {{'id': plugin, 'version': state['release'], 'scope': scope, 'enabled': True}}]
    elif not mine:
        fail('Plugin not installed: ' + plugin)
    elif args[1] == 'update':
        mine[0]['version'] = state['release']
    else:
        plugins.remove(mine[0])
    if args[1] != 'uninstall':
        folder = here / 'claude-plugins' / plugin.replace('@', '-') / '.claude-plugin'
        folder.mkdir(parents=True, exist_ok=True)
        name = state['manifest'] if plugin == 'symphonyforge@symphonyforge' else plugin.split('@')[0]
        (folder / 'plugin.json').write_text(json.dumps({{'name': name}}), encoding='utf-8')
path.write_text(json.dumps(state), encoding='utf-8')
"""


def _claude(repo, *, marketplace=False, installed='', offline=False, version='2.1.291',
            markets=(), plugins=(), manifest='symphonyforge'):
    """marketplace and installed describe the current symphonyforge install; markets and
    plugins add other rows, such as Forge's old symphony-forge or forge marketplace. offline
    fails every write, or only the plugin subcommand it names. manifest is the name in the
    plugin files that the catalog delivers for symphonyforge."""
    (repo.bin / 'claude-state.json').write_text(json.dumps({
        'markets': ([NEW] if marketplace else []) + list(markets),
        'plugins': ([{'id': 'symphonyforge@symphonyforge', 'version': installed, 'scope': 'user',
                      'enabled': True}] if installed else []) + list(plugins),
        'offline': offline, 'version': version, 'release': '9.9.9', 'manifest': manifest}),
        encoding='utf-8')
    _install(repo.bin, 'claude', CLAUDE.format(python=sys.executable))


def _state(repo):
    return json.loads((repo.bin / 'claude-state.json').read_text('utf-8'))


def _calls(repo):
    log = repo.bin / 'claude-calls.jsonl'
    return [json.loads(line) for line in log.read_text('utf-8').splitlines()] if log.exists() else []
