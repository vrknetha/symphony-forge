import { defineConfig } from 'vitest/config';

export default defineConfig({
  resolve: { conditions: ['@app/source', 'module', 'node', 'development|production'] },
  test: {
    environment: 'node',
    include: ['apps/api/test/**/*.e2e-spec.ts'],
    testTimeout: 30_000,
    reporters: ['default', 'junit'],
    outputFile: { junit: 'test-results/api.xml' },
  },
});
