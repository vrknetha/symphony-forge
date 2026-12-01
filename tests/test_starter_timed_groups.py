"""A new TypeScript app splits Vitest runs by recorded file time."""
import json
import math
import os
import shutil
import subprocess
import sys

import pytest

from conftest import _install
from test_setup import _fresh_client

STORY = "FORGE-CITIME-1-TIMEGROUPS"


@pytest.mark.platform
def test_1_vitest_files_split_by_recorded_time(repo, gh, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to run the generated starter")
    client, result = _fresh_client(repo, gh, tmp_path, "--starter")
    assert result.returncode == 0, result.stdout + result.stderr
    for host in (".claude", ".codex"):
        guide = (client / host / "skills/forge/slow-ci-reference.md").read_text(encoding="utf-8")
        assert "`node scripts/test.mjs --timings`" in guide, host
    timings_file = client / "test-timings.json"
    seeded = json.loads(timings_file.read_text(encoding="utf-8"))
    for app in ("api", "web"):
        assert any(key.startswith(f"apps/{app}/") for key in seeded), seeded
    assert all((client / key).is_file() and key == (client / key).relative_to(client).as_posix()
               and type(seconds) in (int, float) and math.isfinite(seconds) and seconds > 0
               for key, seconds in seeded.items()), seeded

    placement = subprocess.run(
        [node, "--input-type=module", "-"], cwd=client, text=True, capture_output=True, timeout=30,
        input="""
import assert from 'node:assert/strict';
import { writeFileSync } from 'node:fs';
import { place, readTimings } from './scripts/test-groups.mjs';

const files = ['a', 'b', 'c', 'd', 'e', 'f'];
const times = Object.fromEntries(files.map((file, i) => [file, [10, 9, 8, 3, 2, 1][i]]));
const groups = (paths, timings, count) =>
  Array.from({length: count}, (_, i) => place(paths, timings, i + 1, count));
function partition(paths, timings, count) {
  const result = groups(paths, timings, count);
  assert.deepEqual(result.flat().sort(), [...paths].sort());
  assert(result.every(group => group.length));
  return result;
}
const [first, second] = partition(files, times, 2).map(group =>
  group.reduce((total, file) => total + times[file], 0));
assert(Math.abs(first - second) <= 1);
const extra = [...files, 'new'];
assert.deepEqual(partition(extra, times, 2), groups([...extra].reverse(), times, 2));
const timingFile = 'fixture-timings.json';
partition(extra, readTimings(timingFile), 2);
writeFileSync(timingFile, '{');
partition(extra, readTimings(timingFile), 2);

const crowded = Array.from({length: 16}, (_, i) => 'file-' + i);
partition(crowded, Object.fromEntries(crowded.slice(0, 15).map(file => [file, 1])), 16);
""",
    )
    assert placement.returncode == 0, placement.stdout + placement.stderr

    # The copied script owns the cap, skip, error and command routing decisions.
    tools = tmp_path / "timed-tools"
    tools.mkdir()
    _install(tools, "corepack", f'''#!{sys.executable}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args[:5] == ["pnpm", "exec", "nx", "show", "projects"]:
    print('["api", "web"]')
elif args[:4] == ["pnpm", "exec", "vitest", "list"] and "--filesOnly" in args:
    count = 4 if "apps/api/vitest.config.ts" in args else int(os.environ["WEB_FILES"])
    print(json.dumps([{{"file": f"file-{{i}}.test.ts"}} for i in range(count)]))
elif args[:4] == ["pnpm", "exec", "vitest", "run"] and "--reporter=json" in args:
    report, = (arg.split("=", 1)[1].strip('"') for arg in args if arg.startswith("--outputFile.json="))
    project = Path(args[args.index("--config") + 1]).parent
    results = [
        {{"name": (project / name).resolve().as_posix(), "startTime": 1000, "endTime": end}}
        for name, end in [("z.test.ts", 11000), ("a.test.ts", 2000)]
    ]
    Path(report).write_text(json.dumps({{"testResults": results}}), encoding="utf-8")
elif args in [["pnpm", "install", "--frozen-lockfile"], ["pnpm", "run", "lint"],
              ["pnpm", "run", "typecheck"], ["pnpm", "run", "test:browser"],
              ["pnpm", "exec", "playwright", "install", "--with-deps", "chromium"]]:
    pass
else:
    sys.exit("unexpected Corepack command: " + " ".join(args))
''')
    base = repo.git("rev-parse", "HEAD", cwd=client)
    env = os.environ | {"PATH": str(tools) + os.pathsep + os.environ["PATH"]}

    def listed(group, web_files):
        return subprocess.run(
            [node, "scripts/test.mjs", "--list", base, "--group", f"{group}/3"],
            cwd=client, text=True, capture_output=True, timeout=30,
            env=env | {"WEB_FILES": str(web_files)},
        )

    for group in (1, 2, 3):
        result = listed(group, 4)
        assert result.returncode == 0, result.stdout + result.stderr
        runs = [line for line in result.stdout.splitlines() if "vitest run" in line]
        assert len(runs) == 2 and all(f"--shard={group}/3" in line for line in runs), runs
        assert ("run api:lint" in result.stdout) == (group == 1)
        assert ("run web:typecheck" in result.stdout) == (group == 1)
        assert result.stdout.count("docker compose -f compose.test.yml up") == 1
        assert f"Test group {group} of 3 time:" in result.stdout
    capped = listed(2, 2)
    assert capped.returncode == 0, capped.stderr
    assert any("apps/web/vitest.config.ts" in line and "--shard=2/2" in line
               for line in capped.stdout.splitlines()), capped.stdout
    skipped = listed(3, 2)
    assert skipped.returncode == 0, skipped.stderr
    assert "apps/web/vitest.config.ts" not in skipped.stdout, skipped.stdout
    empty = listed(3, 0)
    assert empty.returncode != 0
    assert "No test files found for apps/web/vitest.config.ts; check its include pattern." in empty.stderr
    assert "Test group 3 of 3 time:" in empty.stdout

    config = client / "forge.toml"
    config.write_text(config.read_text(encoding="utf-8").replace("groups = 1", "groups = 3"),
                      encoding="utf-8")
    doctor = repo.forge("doctor", cwd=client)
    assert "uses one group" not in (doctor.stdout + doctor.stderr), doctor.stdout + doctor.stderr

    # Exercise the real refresh command with Vitest reports supplied at the runner boundary.
    (client / "scripts/test-build.mjs").write_text("// Build is exercised by the starter smoke test.\n",
                                                  encoding="utf-8")
    _install(tools, "docker", f'#!{sys.executable}\nimport sys\nsys.exit(sys.argv[1:4] != '
             '["compose", "-f", "compose.test.yml"])\n')
    health = tmp_path / "health.mjs"
    health.write_text("globalThis.fetch = async () => new Response();\n", encoding="utf-8")
    temp = str(tmp_path)
    refresh = subprocess.run(
        [node, "--import", health.as_uri(), "scripts/test.mjs", "--timings"], cwd=client,
        env=env | {"TMPDIR": temp, "TEMP": temp, "TMP": temp},
        text=True, capture_output=True, timeout=30,
    )
    assert refresh.returncode == 0, refresh.stdout + refresh.stderr
    recorded = json.loads(timings_file.read_text(encoding="utf-8"))
    expected = {f"apps/{app}/{file}.test.ts": seconds for app in ("api", "web")
                for file, seconds in (("a", 1), ("z", 10))}
    assert recorded == expected
    assert list(recorded) == sorted(expected)

    # Load both real configs and the configured sequencer. The package shims keep
    # this generated-app check install-free and supply no sharding behavior.
    sharded = subprocess.run(
        [node, "--input-type=module", "-"], cwd=client, text=True, capture_output=True, timeout=30,
        input="""
import assert from 'node:assert/strict';
import { register } from 'node:module';
import { resolve } from 'node:path';

register('data:text/javascript,' + encodeURIComponent(`
  const modules = {
    'vitest/config': 'export const defineConfig = config => config;',
    'vitest/node': 'export class BaseSequencer { constructor(ctx) { this.ctx = ctx; } }',
    '@vitejs/plugin-react': 'export default () => ({});',
  };
  export function resolve(name, context, next) {
    if (Object.hasOwn(modules, name)) {
      return { url: 'data:text/javascript,' + encodeURIComponent(modules[name]), shortCircuit: true };
    }
    return next(name, context);
  }
  export function load(url, context, next) {
    return next(url, url.endsWith('/vitest.config.ts') ? { ...context, format: 'module' } : context);
  }
`));
for (const app of ['api', 'web']) {
  const { default: config } = await import(`./apps/${app}/vitest.config.ts`);
  const Sequencer = config.test.sequence?.sequencer;
  assert.equal(typeof Sequencer, 'function', `${app} config must use timed groups`);
  const [a, z, untimed] = ['a', 'z', 'untimed'].map(name => ({
    moduleId: resolve('apps', app, name + '.test.ts'),
  }));
  const shard = index => new Sequencer({ config: { shard: { index, count: 2 } } }).shard([a, z, untimed]);
  const first = await shard(1);
  const second = await shard(2);
  assert.deepEqual([...first, ...second].map(file => file.moduleId).sort(),
    [a, z, untimed].map(file => file.moduleId).sort());
  // The untimed fallback puts a and z together for these paths.
  assert.notEqual(first.includes(a), first.includes(z), `${app} config must use the refreshed times`);
}
""",
    )
    assert sharded.returncode == 0, sharded.stdout + sharded.stderr
