import { randomUUID } from 'node:crypto';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { execFileSync, spawnSync } from 'node:child_process';
import type request from 'supertest';

export const apiBaseUrl = process.env.API_TEST_URL ?? 'http://127.0.0.1:3000';
export const productionApiBaseUrl = process.env.PRODUCTION_API_TEST_URL ?? 'http://127.0.0.1:3001';

/** Connects an MCP client as the agent account that owns this key. */
export async function agentClient(key: string) {
  const client = new Client({ name: 'starter-e2e', version: '1.0.0' });
  await client.connect(new StreamableHTTPClientTransport(new URL('/mcp', apiBaseUrl), {
    requestInit: { headers: { Authorization: `Bearer ${key}` } },
  }));
  return client;
}

export type LogEvent = { message: string; context?: Record<string, unknown>; [field: string]: unknown };
type ApiClient = ReturnType<typeof request.agent>;
type LogService = 'api' | 'production-api' | 'one-company-api';

export function credentials() {
  return { email: `starter-${randomUUID()}@example.test`, password: 'correct-horse-battery-staple' };
}

export function csrfToken(response: request.Response): string {
  const cookies = response.get('Set-Cookie') ?? [];
  const cookie = cookies.find((value) => value.startsWith('starter_csrf='));
  if (!cookie) throw new Error('The API did not set its CSRF cookie.');
  return cookie.slice('starter_csrf='.length).split(';', 1)[0];
}

export async function invite(client: ApiClient, csrf: string, email: string): Promise<string> {
  const response = await client
    .post('/api/v1/invites')
    .set('x-csrf-token', csrf)
    .send({ email })
    .expect(201);

  const inviteUrl = response.body.data?.inviteUrl;
  if (typeof inviteUrl !== 'string') throw new Error('The API did not return a test invite link.');
  const token = new URL(inviteUrl).searchParams.get('token');
  if (!token) throw new Error('The invite link has no token.');
  return token;
}

export function resetTokenFromLog(correlationId: string): string {
  const event = logEvents('api').reverse().find(({ context, correlationId: eventCorrelationId }) =>
    eventCorrelationId === correlationId && typeof context?.resetUrl === 'string');
  if (!event) throw new Error('The API did not log a reset link for this request.');
  const token = new URL(String(event.context?.resetUrl)).searchParams.get('token');
  if (!token) throw new Error('The reset mail log has no reset token.');
  return token;
}

/** The JSON log lines of one compose service, oldest first. */
export function logEvents(service: LogService): LogEvent[] {
  const logs = execFileSync('docker', ['compose', '-f', 'compose.test.yml', 'logs', '--no-color', service], { encoding: 'utf8' });
  return logs.split(/\r?\n/).flatMap((line) => {
    const jsonStart = line.indexOf('{');
    if (jsonStart < 0) return [];
    try {
      const event: unknown = JSON.parse(line.slice(jsonStart));
      return typeof event === 'object' && event !== null && 'message' in event ? [event as LogEvent] : [];
    } catch {
      return [];
    }
  });
}

/** Runs one SQL statement in the test database and returns its exit status and output. */
export function psql(sql: string): { status: number; output: string } {
  // A blocked Docker/SQL call must return even while Vitest's event loop is blocked.
  const sqlTimeoutMilliseconds = 10_000;
  const result = spawnSync('docker', [
    'compose', '-f', 'compose.test.yml', 'exec', '-T', 'database',
    'psql', '-U', 'postgres', '-d', 'starter_test', '-v', 'ON_ERROR_STOP=1', '-c', sql,
  ], { encoding: 'utf8', timeout: sqlTimeoutMilliseconds, killSignal: 'SIGKILL' });
  return { status: result.status ?? 1, output: `${result.error?.message ?? ''}${result.stdout}${result.stderr}` };
}

/** Calls the real notifications service from a one-off app context in the API container. */
export function callNotifications(scriptBody: string): unknown {
  const source = `
import 'reflect-metadata';
import { NestFactory } from '@nestjs/core';
import { AppModule } from './apps/api/dist/app.module.js';
import { PrismaService } from './libs/core/server/dist/index.js';
import { NOTIFICATIONS_API } from './libs/notifications/contracts/dist/index.js';
import { ORGANISATIONS_API } from './libs/organisations/contracts/dist/index.js';

const app = await NestFactory.createApplicationContext(AppModule, { logger: false, abortOnError: false });
try {
  const notifications = app.get(NOTIFICATIONS_API);
  const organisations = app.get(ORGANISATIONS_API);
  const prisma = app.get(PrismaService);
  const result = await (async () => { ${scriptBody} })();
  process.stdout.write(JSON.stringify(result));
} finally {
  await app.close();
}
`;
  const result = spawnSync('docker', [
    'compose', '-f', 'compose.test.yml', 'exec', '-T', 'api', 'node', '--input-type=module', '-',
  ], { input: source, encoding: 'utf8', timeout: 30_000, killSignal: 'SIGKILL' });
  const output = `${result.error?.message ?? ''}${result.stdout}${result.stderr}`;
  if (result.status !== 0) throw new Error(`The notifications service call failed: ${output}`);
  return JSON.parse(result.stdout) as unknown;
}
