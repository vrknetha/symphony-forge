"""A new TypeScript app splits Vitest runs by recorded file time."""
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
args = sys.argv[1:]
if args[:5] == ["pnpm", "exec", "nx", "show", "projects"]:
    print('["api", "web"]')
elif args[:4] == ["pnpm", "exec", "vitest", "list"] and "--filesOnly" in args:
    count = 4 if "apps/api/vitest.config.ts" in args else int(os.environ["WEB_FILES"])
    print(json.dumps([{{"file": f"file-{{i}}.test.ts"}} for i in range(count)]))
else:
    sys.exit("unexpected Corepack command: " + " ".join(args))
''')
    base = repo.git("rev-parse", "HEAD", cwd=client)

    def listed(group, web_files):
        return subprocess.run(
            [node, "scripts/test.mjs", "--list", base, "--group", f"{group}/3"],
            cwd=client, text=True, capture_output=True, timeout=30,
            env=os.environ | {"PATH": str(tools) + os.pathsep + os.environ["PATH"],
                              "WEB_FILES": str(web_files)},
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
