import { createHmac, timingSafeEqual } from 'node:crypto';
import { verifyInstallation } from './github_app.mjs';

const jobStates = ['queued', 'in_progress', 'completed'];
const positiveId = (value) => Number.isSafeInteger(value) && value > 0;
const number = (value) => ({ N: String(value) });

async function readApp(id) {
  const { SecretsManagerClient, GetSecretValueCommand } = await import('@aws-sdk/client-secrets-manager');
  const found = await new SecretsManagerClient({}).send(new GetSecretValueCommand({
    SecretId: `forge-runners-${id}-app`,
  }));
  return JSON.parse(found.SecretString);
}

async function receiveJob(event, repoId) {
  const headers = Object.fromEntries(Object.entries(event.headers ?? {})
    .map(([key, value]) => [key.toLowerCase(), value]));
  const signature = headers['x-hub-signature-256'];
  if (typeof event.body !== 'string' || typeof signature !== 'string' || signature.length !== 71) {
    return { statusCode: 401 };
  }
  const body = Buffer.from(event.body, event.isBase64Encoded ? 'base64' : 'utf8');
  const secret = (await readApp(repoId)).webhook_secret;
  if (typeof secret !== 'string' || !secret) return { statusCode: 401 };
  const expected = Buffer.from('sha256=' + createHmac('sha256', secret).update(body).digest('hex'));
  const supplied = Buffer.from(signature);
  if (supplied.length !== expected.length || !timingSafeEqual(expected, supplied)) return { statusCode: 401 };

  const accepted = { statusCode: 204 };
  if (headers['x-github-event'] !== 'workflow_job' || process.env.RUNNERS_ENABLED !== 'true') return accepted;
  let payload;
  try {
    payload = JSON.parse(body.toString('utf8'));
  } catch {
    return { statusCode: 400 };
  }
  const { action, repository, installation, workflow_job: job } = payload ?? {};
  const phase = jobStates.indexOf(action);
  if (phase < 0 || repository?.id !== repoId || repository.private !== true ||
      !positiveId(installation?.id) || !positiveId(job?.id) ||
      !Array.isArray(job.labels) || !job.labels.includes('forge-aws')) return accepted;
  if (action === 'in_progress' && !positiveId(job.runner_id)) return accepted;

  // Only queued rows are eligible for admission. Later deliveries can advance a row once.
  const previous = jobStates.slice(0, phase);
  const placeholders = previous.map((_, index) => `:state${index}`);
  const now = Math.floor(Date.now() / 1000);
  const { DynamoDBClient, PutItemCommand } = await import('@aws-sdk/client-dynamodb');
  try {
    await new DynamoDBClient({}).send(new PutItemCommand({
      TableName: process.env.TABLE_NAME,
      Item: {
        pk: { S: `wait#${job.id}` }, jobId: number(job.id), installationId: number(installation.id),
        status: { S: action }, receivedAt: number(now), ttl: number(now + 14 * 86400),
        ...(typeof job.head_branch === 'string' ? { branch: { S: job.head_branch } } : {}),
        ...(positiveId(job.runner_id) ? { runnerId: number(job.runner_id) } : {}),
        ...(typeof job.runner_name === 'string' ? { runnerName: { S: job.runner_name } } : {}),
      },
      ConditionExpression: 'attribute_not_exists(pk)' +
        (phase ? ` OR #status IN (${placeholders.join(', ')})` : ''),
      ...(phase ? {
        ExpressionAttributeNames: { '#status': 'status' },
        ExpressionAttributeValues: Object.fromEntries(previous.map((status, index) =>
          [placeholders[index], { S: status }])),
      } : {}),
    }));
  } catch (error) {
    if (error.name !== 'ConditionalCheckFailedException') throw error;
  }
  return accepted;
}

export async function handler(event) {
  const repoId = Number(process.env.REPO_ID);
  if ('requestContext' in event) return receiveJob(event, repoId);
  if (event.action !== 'verify-installation') return { error: 'Unknown AWS runner command.' };
  return verifyInstallation(await readApp(repoId), repoId);
}
