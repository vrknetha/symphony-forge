// Package managers keep their lifecycle hooks; only the actual runner gets a cap.
const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs');
const runner = path.basename(process.argv[1] || '');
const runnerPath = (process.argv[1] || '').replace(/\\/g, '/');
const vitest = /^(vitest)(\.(cjs|mjs|js))?$/.test(runner);
const playwright = runner === 'playwright' || /(?:^|\/)(?:playwright|@playwright\/test)\/cli\.(?:c?js|mjs)$/i.test(runnerPath);
const budget = Number(process.env.FORGE_TEST_CPUS);
if (/^(vitest|jest)(\.(cjs|mjs|js))?$/.test(runner) && budget > 0) {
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

if (process.env.FORGE_NOTE_PROOF_RESULTS === '1') {
  const dir = process.env.FORGE_NOTE_JUNIT_DIR;
  const args = process.argv.slice(2);
  const runsTests = vitest && (!args[0] || args[0] === 'run' || args.includes('--run') ||
    (process.env.CI && args[0].startsWith('-'))) ||
    playwright && args[0] === 'test';
  if (dir && runsTests) {
    fs.mkdirSync(dir, { recursive: true });
    const file = path.join(dir, `${vitest ? 'vitest' : 'playwright'}-${process.pid}.xml`);
    const optionValues = (name) => {
      const values = [];
      for (let index = 2; index < process.argv.length; index++) {
        if (process.argv[index] === name && process.argv[index + 1]) values.push(process.argv[++index]);
        else if (process.argv[index].startsWith(`${name}=`)) values.push(process.argv[index].slice(name.length + 1));
      }
      return values;
    };
    const remove = (name) => {
      for (let index = 2; index < process.argv.length; index++) {
        if (process.argv[index] === name) process.argv.splice(index, 2), index--;
        else if (process.argv[index].startsWith(`${name}=`)) process.argv.splice(index--, 1);
      }
    };
    const reporters = optionValues('--reporter');
    if (Number(process.env.FORGE_GROUPS) > 1 && process.env.FORGE_GROUP === '1') {
      for (let index = 2; index < process.argv.length; index++) {
        if (process.argv[index] === '--shard') process.argv.splice(index, 2), index--;
        else if (process.argv[index].startsWith('--shard=')) process.argv.splice(index--, 1);
      }
    }
    if (vitest) {
      if (!reporters.length) process.argv.push('--reporter=default');
      if (!reporters.includes('junit')) process.argv.push('--reporter=junit');
      remove('--outputFile');
      process.argv.push(`--outputFile=${file}`);
    } else {
      process.env.PLAYWRIGHT_JUNIT_OUTPUT_FILE = file;
      const names = reporters.flatMap(reporter => reporter.split(',')).filter(Boolean);
      if (!names.length) names.push('list');
      if (!names.includes('junit')) names.push('junit');
      remove('--reporter');
      process.argv.push(`--reporter=${names.join(',')}`);
    }
  }
}
