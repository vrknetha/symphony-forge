import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync, globSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { parseArgs } from 'node:util';
import { fileURLToPath } from 'node:url';
import { affected } from './affected.mjs';
import { timingKey, timingsFile } from './test-groups.mjs';

process.chdir(fileURLToPath(new URL('..', import.meta.url)));
const environment = { ...process.env, COMPOSE_PROJECT_NAME: process.env.COMPOSE_PROJECT_NAME || `starter-test-${randomUUID().slice(0, 8)}`,
  COREPACK_ENABLE_DOWNLOAD_PROMPT: '0', NX_DAEMON: 'false', NX_NO_CLOUD: 'true' };
const corepack = process.platform === 'win32' ? 'corepack.cmd' : 'corepack';
const { values: { list, group, timings: refresh }, positionals: [base] } = parseArgs({
  options: { list: { type: 'boolean' }, group: { type: 'string' }, timings: { type: 'boolean' } },
  allowPositionals: true,
});
const [index, count] = (group ?? '1/1').split('/').map(Number);
if ((group !== undefined && !/^[1-9]\d*\/[1-9]\d*$/.test(group)) ||
    !Number.isSafeInteger(index) || !Number.isSafeInteger(count) || index > count) {
  throw new Error('Use --group <index>/<count>, with an index between 1 and count.');
}
if (refresh && (base || count !== 1 || list)) throw new Error('Use --timings for an ungrouped full run.');
const first = index === 1;
const started = performance.now();
const reportDir = refresh ? mkdtempSync(join(tmpdir(), 'starter-timings-')) : undefined;
const report = reportDir && join(reportDir, 'results.json');
const measured = {};

function run(command, args, { capture = false, shell = process.platform === 'win32' } = {}) {
  if (list && !capture) {
    process.stdout.write(`${[command, ...args].join(' ')}\n`);
    return;
  }
  const result = spawnSync(command, args, {
    env: environment, encoding: 'utf8', stdio: capture ? ['ignore', 'pipe', 'inherit'] : 'inherit', shell,
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`${command} failed with status ${result.status}`);
  return result.stdout;
}

function vitest(config, args = [], target = '') {
  const invoke = (action, flags, capture = false) => target
    ? run(`${corepack} pnpm exec ${target.replace(/^vitest run\b/, `vitest ${action}`)}`, flags,
        { capture, shell: true })
    : run(corepack, ['pnpm', 'exec', 'vitest', action, '--config', config, ...args, ...flags], { capture });
  const flags = [];
  if (count > 1) {
    const files = JSON.parse(invoke('list', ['--filesOnly', '--json'], true));
    if (!files.length) throw new Error(`No test files found for ${config}; check its include pattern.`);
    const shards = Math.min(count, files.length);
    if (index > shards) return;
    flags.push(`--shard=${index}/${shards}`);
  }
  if (report) {
    const output = process.platform === 'win32' ? `"${report}"` : report;
    flags.push('--reporter=default', '--reporter=junit', '--reporter=json', `--outputFile.json=${output}`);
  }
  invoke('run', flags);
  if (report) {
    for (const file of JSON.parse(readFileSync(report, 'utf8')).testResults) {
      const seconds = (file.endTime - file.startTime) / 1000;
      if (Number.isFinite(seconds) && seconds > 0) measured[timingKey(file.name)] = seconds;
    }
  }
}
async function freePort() {
  if (list) return 0;
  const server = createServer();
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  const port = server.address().port;
  await new Promise((resolve, reject) => {
    server.close(error => error ? reject(error) : resolve());
  });
  return port;
}
environment.APP_TEST_PORT = String(await freePort());
environment.PRODUCTION_TEST_PORT = String(await freePort());
environment.ONE_COMPANY_TEST_PORT = String(await freePort());
environment.API_TEST_URL = `http://127.0.0.1:${environment.APP_TEST_PORT}`;
environment.BASE_URL = environment.API_TEST_URL;
environment.PRODUCTION_API_TEST_URL = `http://127.0.0.1:${environment.PRODUCTION_TEST_PORT}`;
environment.ONE_COMPANY_API_TEST_URL = `http://127.0.0.1:${environment.ONE_COMPANY_TEST_PORT}`;
environment.ONE_COMPANY_BASE_URL = environment.ONE_COMPANY_API_TEST_URL;
environment.ONE_COMPANY_ADMIN_EMAIL = `admin-${randomUUID()}@example.test`;
environment.ONE_COMPANY_ADMIN_PASSWORD = 'correct-horse-battery-staple';
// Prisma generation/type checks need a URL, but only the containers access the database.
environment.DATABASE_URL = 'postgresql://postgres:test-password@127.0.0.1:5432/starter_test';
const compose = ['compose', '-f', 'compose.test.yml'];
let stack = false;
try {
  run(corepack, ['pnpm', 'install', '--frozen-lockfile']);
  const projects = affected(base, corepack, environment);
  const api = projects === null || projects.some(project => project.name === 'api');
  const web = projects === null || projects.some(project => project.name === 'web');
  stack = api || web;
  process.stdout.write(`Affected parts: ${projects === null ? 'all' : projects.map(project => project.name).join(', ') || 'none'}\n`);
  if (projects === null && first) run(process.execPath, ['scripts/test-build.mjs']);
  else if (api) run(corepack, ['pnpm', 'exec', 'prisma', 'generate']);
  if (!base && first) {
    if (process.platform === 'linux' && existsSync('/etc/os-release') &&
        /^ID="?ubuntu"?$/m.test(readFileSync('/etc/os-release', 'utf8'))) {
      run('sudo', ['apt-get', 'update']);
    }
    run(corepack, ['pnpm', 'exec', 'playwright', 'install', '--with-deps', 'chromium']);
  }
  if (stack) {
    run('docker', [...compose, 'up', '-d', '--build', '--wait', '--wait-timeout', '180']);
    run('docker', [...compose, 'exec', '-T',
      '-e', `ADMIN_EMAIL=${environment.ONE_COMPANY_ADMIN_EMAIL}`,
      '-e', `ADMIN_PASSWORD=${environment.ONE_COMPANY_ADMIN_PASSWORD}`,
      'one-company-api', 'corepack', 'pnpm', 'run', 'setup:company']);
  }
  if (projects === null) {
    if (first) for (const suite of ['lint', 'typecheck']) run(corepack, ['pnpm', 'run', suite]);
    if (count > 1 || refresh) {
      vitest('apps/api/vitest.config.ts');
      vitest('apps/web/vitest.config.ts');
    } else {
      for (const suite of ['test:api', 'test:hooks']) run(corepack, ['pnpm', 'run', suite]);
    }
  } else {
    for (const target of first ? ['lint', 'typecheck', 'test'] : ['test']) {
      for (const project of projects) {
        if (project.targets?.[target]) {
          const command = project.targets[target].options?.command;
          const config = command && /^vitest run --config (\S+)/.exec(command)?.[1];
          if (target === 'test' && count > 1 && config) vitest(config, [], command);
          else if (first) {
            run(corepack, ['pnpm', 'exec', 'nx', 'run', `${project.name}:${target}`]);
            if (list && command) process.stdout.write(`  ${command}\n`);
          }
        } else if (project.root.startsWith('libs/')) {
          if (target === 'lint') run(corepack, ['pnpm', 'exec', 'oxlint', project.root]);
          if (target === 'test') {
            const files = globSync(`${project.root}/src/**/*.test.{ts,tsx}`).map(file => file.replaceAll('\\', '/'));
            if (files.length) vitest('apps/web/vitest.config.ts', files);
          }
        }
      }
    }
  }
  if (!base && first) {
    // API fixtures must not consume the browser suite's real sign-up rate limit.
    run('docker', [...compose, 'up', '-d', '--no-deps', '--force-recreate', '--wait', '--wait-timeout', '180', 'api']);
    run(corepack, ['pnpm', 'run', 'test:browser']);
  }
  if (stack && !list && first) {
    const response = await fetch(`${environment.API_TEST_URL}/health`);
    if (response.status !== 200) throw new Error('The built image did not answer GET /health with 200');
    process.stdout.write('GET /health returned 200\n');
  }
} catch (error) {
  if (stack && !list) spawnSync('docker', [...compose, 'logs', '--no-color'], { env: environment, stdio: 'inherit' });
  process.stderr.write(`${error.message}\n`);
  process.exitCode = 1;
} finally {
  if (stack) {
    try {
      run('docker', [...compose, 'down', '--volumes', '--remove-orphans', '--rmi', 'local']);
    } catch (error) {
      process.stderr.write(`${error.message}\n`);
      process.exitCode = 1;
    }
  }
  if (reportDir) {
    rmSync(reportDir, { recursive: true, force: true });
    if (!process.exitCode) {
      const sorted = Object.fromEntries(Object.entries(measured).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
      writeFileSync(timingsFile, JSON.stringify(sorted, null, 2) + '\n');
    }
  }
  if (group) process.stdout.write(`Test group ${index} of ${count} time: ${((performance.now() - started) / 1000).toFixed(1)} s\n`);
}
