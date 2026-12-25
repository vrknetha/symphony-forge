// Package managers keep their lifecycle hooks; only the actual runner gets a cap.
// A nested Forge test can inherit a preload from the outer run's temporary folder.
const preloadKey = Symbol.for('forge.node_workers');
if (globalThis[preloadKey]) {
  module.exports = globalThis[preloadKey];
  return;
}

const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs');
const runner = path.basename(process.argv[1] || '');
const runnerPath = (process.argv[1] || '').replace(/\\/g, '/');
const vitest = /^(vitest)(\.(cjs|mjs|js))?$/.test(runner);
const jest = /^(jest)(\.(cjs|mjs|js))?$/.test(runner) ||
  /(?:^|\/)(?:jest|jest-cli)\/bin\/jest\.(?:c?js|mjs)$/i.test(runnerPath);
const playwright = runner === 'playwright' || /(?:^|\/)(?:playwright|@playwright\/test)\/cli\.(?:c?js|mjs)$/i.test(runnerPath);
const budget = Number(process.env.FORGE_TEST_CPUS);
if ((vitest || jest) && budget > 0) {
  const args = process.argv.slice(2);
  if (!args.includes('--runInBand') && !args.includes('-i')) {
    let explicit = false;
    for (let index = 2; index < process.argv.length; index++) {
      const argument = process.argv[index];
      const equals = argument.startsWith('--maxWorkers=');
      if (argument !== '--maxWorkers' && !equals) continue;
      explicit = true;
      const value = equals ? argument.slice('--maxWorkers='.length) : process.argv[index + 1];
      const count = value?.endsWith('%')
        ? Math.ceil(os.cpus().length * Number(value.slice(0, -1)) / 100)
        : Number(value);
      if (count > budget) {
        if (equals) process.argv[index] = `--maxWorkers=${budget}`;
        else process.argv[index + 1] = String(budget);
      }
    }
    if (!explicit) process.argv.push(`--maxWorkers=${budget}`);
  }
}

const noteProof = process.env.FORGE_NOTE_PROOF_RESULTS === '1';
const captureCases = process.env.FORGE_CASE_CAPTURE === '1' || noteProof;
const runnerArgs = process.argv.slice(2);
const vitestInfo = new Set(['--version', '-v', '--help', '-h', 'init', 'bench', 'list']);
const jestInfo = new Set(['--version', '-v', '--help', '-h', '--listTests', '--showConfig', '--clearCache', '--init']);
const runsTests = vitest && (!runnerArgs[0] || runnerArgs[0] === 'run' || runnerArgs.includes('--run') ||
  !vitestInfo.has(runnerArgs[0])) ||
  jest && !runnerArgs.some(arg => jestInfo.has(arg.split('=', 1)[0])) ||
  playwright && runnerArgs[0] === 'test';
let caseFile = '';
const unsharded = false;

function writeCaseReport(report) {
  if (!caseFile) return;
  try {
    const temporary = `${caseFile}.${process.pid}.tmp`;
    fs.writeFileSync(temporary, JSON.stringify(report));
    fs.renameSync(temporary, caseFile);
  } catch { }
}

function legacyProofReporter() {
  if (!noteProof || !caseFile) return;
  const file = path.join(path.dirname(caseFile), `${vitest ? 'vitest' : 'playwright'}-legacy-${process.pid}.xml`);
  const values = name => process.argv.slice(2).flatMap((arg, index, args) => arg === name && args[index + 1]
    ? [args[index + 1]] : arg.startsWith(`${name}=`) ? [arg.slice(name.length + 1)] : []);
  const remove = name => {
    for (let index = 2; index < process.argv.length; index++) {
      if (process.argv[index] === name) process.argv.splice(index, 2), index--;
      else if (process.argv[index].startsWith(`${name}=`)) process.argv.splice(index--, 1);
    }
  };
  if (vitest) {
    const reporters = values('--reporter');
    if (!reporters.length) process.argv.push('--reporter=default');
    if (!reporters.includes('junit')) process.argv.push('--reporter=junit');
    remove('--outputFile');
    process.argv.push(`--outputFile=${file}`);
  } else {
    process.env.PLAYWRIGHT_JUNIT_OUTPUT_FILE = file;
    const reporters = values('--reporter').flatMap(value => value.split(',')).filter(Boolean);
    if (!reporters.length) reporters.push('list');
    if (!reporters.includes('junit')) reporters.push('junit');
    remove('--reporter');
    process.argv.push(`--reporter=${reporters.join(',')}`);
  }
}

if (captureCases && runsTests && process.env.FORGE_CASE_REPORT_DIR) {
  const dir = process.env.FORGE_CASE_REPORT_DIR;
  fs.mkdirSync(dir, { recursive: true });
  const runnerName = vitest ? 'vitest' : playwright ? 'playwright' : 'jest';
  caseFile = path.join(dir, `${runnerName}-${process.pid}.json`);
  writeCaseReport({ runner: runnerName, attached: false,
    complete: false, unsharded, cases: [] });
  if (playwright) {
    if (!process.env.PW_TEST_REPORTER) process.env.PW_TEST_REPORTER = __filename;
    else legacyProofReporter();
  }
  if (vitest) {
    if (process.env.NODE_OPTIONS?.includes('node_vitest_reporter.mjs')) {
      process.env.FORGE_VITEST_CASE_REPORT = '1';
    } else legacyProofReporter();
  }
  if (jest) {
    let hooked = false;
    try {
      const { createRequire } = require('node:module');
      const jestRequire = createRequire(fs.realpathSync(process.argv[1]));
      const dispatcherModule = jestRequire('@jest/core/build/ReporterDispatcher');
      const Dispatcher = dispatcherModule?.default || dispatcherModule;
      if (typeof Dispatcher?.prototype?.onRunStart === 'function' &&
          typeof Dispatcher?.prototype?.onRunComplete === 'function') {
        if (!Dispatcher.prototype.onRunStart.__forgeCaseCapture) {
          const origStart = Dispatcher.prototype.onRunStart;
          const origComplete = Dispatcher.prototype.onRunComplete;
          const wrappedStart = function (...args) {
            markAttached();
            return origStart.apply(this, args);
          };
          const wrappedComplete = function (testContexts, results, ...rest) {
            recordJestRunComplete(results);
            return origComplete.call(this, testContexts, results, ...rest);
          };
          wrappedStart.__forgeCaseCapture = true;
          wrappedComplete.__forgeCaseCapture = true;
          Dispatcher.prototype.onRunStart = wrappedStart;
          Dispatcher.prototype.onRunComplete = wrappedComplete;
        }
        hooked = true;
      }
    } catch { }
    if (!hooked) {
      const args = process.argv.slice(2);
      const hasReporters = args.some(arg => arg === '--reporters' || arg.startsWith('--reporters='));
      const extra = hasReporters ? [`--reporters=${__filename}`] : ['--reporters=default', `--reporters=${__filename}`];
      const separator = process.argv.indexOf('--', 2);
      if (separator === -1) process.argv.push(...extra);
      else process.argv.splice(separator, 0, ...extra);
    }
  }
}

function relativePath(value) {
  if (!value) return '';
  const root = path.resolve(process.env.FORGE_TEST_REPO || process.cwd());
  const relative = path.relative(root, path.resolve(value));
  if (!relative || relative === '..' || relative.startsWith(`..${path.sep}`) || path.isAbsolute(relative)) return '';
  return relative.split(path.sep).join('/');
}

function projectIdentity(name, config) {
  const project = name || '';
  const configPath = config ? relativePath(config) : '';
  return [project, configPath].filter(Boolean).join(' @ ');
}

function markAttached() {
  if (!caseFile) return;
  try {
    const current = JSON.parse(fs.readFileSync(caseFile, 'utf8'));
    writeCaseReport({ ...current, attached: true });
  } catch { }
}

function writeFinalReport(runnerName, cases, complete) {
  if (!caseFile) return;
  writeCaseReport({ runner: runnerName, attached: true, complete: Boolean(complete),
    unsharded, cases });
}

function recordJestRunComplete(results) {
  try {
    const cases = [];
    // Jest's TestScheduler calls onRunComplete before finalizing results.success, so derive
    // completeness from interruption, runtime-error suites, suite errors, and failure counts.
    let complete = Boolean(results) && !results.wasInterrupted &&
      !results.numRuntimeErrorTestSuites && Array.isArray(results.testResults);
    for (const suite of results?.testResults || []) {
      if (suite.testExecError) complete = false;
      const file = relativePath(suite.testFilePath);
      const project = typeof suite.displayName === 'string' ? suite.displayName : suite.displayName?.name || '';
      for (const assertion of suite.testResults || []) {
        const title = [...(assertion.ancestorTitles || []), assertion.title].filter(Boolean).join(' > ');
        const status = assertion.status;
        const mapped = status === 'passed' ? 'passed' : status === 'failed' ? 'failed' :
          ['pending', 'skipped', 'todo', 'disabled'].includes(status) ? 'skipped' : '';
        if (!file || !title || !mapped) complete = false;
        if (mapped) cases.push({ project, path: file, title, outcome: mapped });
      }
    }
    const failedCount = (results?.numFailedTests || 0) + (results?.numFailedTestSuites || 0);
    if (failedCount > 0 && !cases.some(test => test.outcome === 'failed')) {
      complete = false;
    }
    writeFinalReport('jest', cases, complete);
  } catch { }
}

class ForgePlaywrightReporter {
  version() { return 'v2'; }

  onConfigure(config) {
    this.config = config;
  }

  onBegin(suite) {
    this.suite = suite;
    markAttached();
  }

  onError() {
    this.runnerError = true;
  }

  onEnd(result) {
    try {
      const configFile = this.config.configFile || '';
      const cases = [];
      for (const test of this.suite.allTests()) {
        const project = typeof test.parent.project === 'function' ? test.parent.project() : null;
        const projectName = project?.name || '';
        const titles = [];
        for (let suite = test.parent; suite; suite = suite.parent) {
          if (suite.type === 'describe' && suite.title) titles.unshift(suite.title);
        }
        const title = [...titles, test.title].filter(Boolean).join(' > ');
        const outcome = test.outcome();
        const mapped = outcome === 'unexpected' ? 'failed' : outcome === 'skipped' ? 'skipped' : 'passed';
        cases.push({ project: projectIdentity(projectName, configFile),
          path: relativePath(test.location?.file), title, outcome: mapped });
      }
      const failed = cases.some(test => test.outcome === 'failed');
      const runComplete = !this.runnerError && ['passed', 'failed'].includes(result.status) &&
        (result.status !== 'failed' || failed);
      writeFinalReport('playwright', cases, runComplete);
    } catch { }
  }

  onRunStart() {
    markAttached();
  }

  onRunComplete(_testContexts, results) {
    recordJestRunComplete(results);
  }
}

ForgePlaywrightReporter.markAttached = markAttached;
ForgePlaywrightReporter.writeFinalReport = writeFinalReport;
ForgePlaywrightReporter.relativePath = relativePath;
ForgePlaywrightReporter.projectIdentity = projectIdentity;
ForgePlaywrightReporter.installLegacyProofReporter = legacyProofReporter;
module.exports = ForgePlaywrightReporter;
globalThis[preloadKey] = module.exports;
