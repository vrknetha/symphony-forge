import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

if (process.env.FORGE_VITEST_CASE_REPORT === '1') {
  delete process.env.FORGE_VITEST_CASE_REPORT;
  const helper = createRequire(import.meta.url)('./node_workers.cjs');
  let hookInstalled = false;
  try {
    const require = createRequire(fs.realpathSync(process.argv[1]));
    const entry = require.resolve('vitest/node');
    const source = fs.readFileSync(entry, 'utf8');
    for (const match of source.matchAll(/import\s*\{([^}]+)\}\s*from\s*['"]([^'"]+)['"]/gs)) {
      const binding = match[1].split(',').map(value => value.trim().split(/\s+as\s+/))
        .find(([imported, local]) => (local || imported) === 'Vitest');
      if (!binding) continue;
      const chunkPath = path.resolve(path.dirname(entry), match[2]);
      const chunkSource = fs.readFileSync(chunkPath, 'utf8');
      if (!chunkSource.includes('onTestRunEnd')) continue;
      const chunk = await import(pathToFileURL(chunkPath).href);
      const Vitest = chunk[binding[0]];
      if (typeof Vitest?.prototype?._setServer !== 'function') continue;
      const original = Vitest.prototype._setServer;
      if (original.__forgeCaseCapture) {
        hookInstalled = true;
        break;
      }
      const wrapped = async function (...args) {
        await original.apply(this, args);
        if (!this.reporters?.some(reporter => reporter.__forgeCaseCapture)) {
          const reporter = {
            __forgeCaseCapture: true,
            onTestRunEnd(testModules, unhandledErrors, reason) {
              try {
                const cases = [];
                let complete = ['passed', 'failed'].includes(reason) &&
                  Array.isArray(unhandledErrors) && !unhandledErrors.length && Array.isArray(testModules);
                for (const module of testModules || []) {
                  if (module.errors().length) complete = false;
                  for (const test of module.children.allTests()) {
                    const outcome = test.result().state;
                    if (!['passed', 'failed', 'skipped'].includes(outcome)) complete = false;
                    const file = helper.relativePath(module.moduleId);
                    const title = test.fullName;
                    if (!file || !title) complete = false;
                    cases.push({ project: helper.projectIdentity(module.project?.name,
                      module.project?.vite?.config?.configFile), path: file, title, outcome });
                  }
                }
                if (reason === 'failed' && !cases.some(test => test.outcome === 'failed')) complete = false;
                helper.writeFinalReport('vitest', cases, complete);
              } catch { }
            },
          };
          this.reporters.push(reporter);
          helper.markAttached();
        }
      };
      wrapped.__forgeCaseCapture = true;
      Vitest.prototype._setServer = wrapped;
      hookInstalled = true;
      break;
    }
  } catch { }
  if (!hookInstalled && process.env.FORGE_NOTE_PROOF_RESULTS === '1') {
    helper.installLegacyProofReporter();
  }
}
