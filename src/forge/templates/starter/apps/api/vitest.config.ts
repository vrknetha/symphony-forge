import { defineConfig } from 'vitest/config';
// eslint-disable-next-line @nx/enforce-module-boundaries -- Shared workspace test tooling.
import TimedSequencer from '../../scripts/timed-sequencer.mjs';

export default defineConfig({
  resolve: { conditions: ['@app/source', 'module', 'node', 'development|production'] },
  test: {
    sequence: { sequencer: TimedSequencer },
    environment: 'node',
    include: ['apps/api/test/**/*.e2e-spec.ts'],
    testTimeout: 30_000,
    reporters: ['default', 'junit'],
    outputFile: { junit: 'test-results/api.xml' },
  },
});
