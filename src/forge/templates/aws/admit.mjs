import { generateJitConfig, installationToken, readJob, readRepo } from './github_app.mjs';

const number = (value) => ({ N: String(value) });

async function scanAll(db, tableName) {
  const items = [];
  let startKey;
  do {
    const { ScanCommand } = await import('@aws-sdk/client-dynamodb');
    const page = await db.send(new ScanCommand({
      TableName: tableName,
      ...(startKey ? { ExclusiveStartKey: startKey } : {}),
    }));
    items.push(...(page.Items ?? []));
    startKey = page.LastEvaluatedKey;
  } while (startKey);
  return items;
}

async function readApp(secrets, repoId) {
  const { GetSecretValueCommand } = await import('@aws-sdk/client-secrets-manager');
  const found = await secrets.send(new GetSecretValueCommand({
    SecretId: `forge-runners-${repoId}-app`,
  }));
  return JSON.parse(found.SecretString);
}

export async function admit({ repoId, tableName, machineLimit, launchTemplate, machineRoleId, region }) {
  const { DynamoDBClient, PutItemCommand, TransactWriteItemsCommand } = await import('@aws-sdk/client-dynamodb');
  const { EC2Client, RunInstancesCommand } = await import('@aws-sdk/client-ec2');
  const { SecretsManagerClient, CreateSecretCommand } = await import('@aws-sdk/client-secrets-manager');

  const db = new DynamoDBClient({});
  const items = await scanAll(db, tableName);
  const slots = new Map();
  const works = new Set();
  const waiting = [];
  for (const item of items) {
    const pk = item.pk?.S ?? '';
    if (pk.startsWith('slot#')) slots.set(pk, item);
    else if (pk.startsWith('work#')) works.add(pk);
    else if (pk.startsWith('wait#') && item.status?.S === 'queued') waiting.push(item);
  }

  const eligible = waiting
    .filter((item) => !works.has(`work#${item.jobId?.N}`))
    .sort((a, b) => Number(a.receivedAt?.N || 0) - Number(b.receivedAt?.N || 0) ||
      Number(a.jobId?.N || 0) - Number(b.jobId?.N || 0));

  const available = Math.max(0, machineLimit - slots.size);
  const freeSlots = [];
  for (let i = 1; i <= machineLimit; i += 1) {
    if (!slots.has(`slot#${i}`)) freeSlots.push(`slot#${i}`);
  }
  if (!available || !freeSlots.length || !eligible.length) return 0;

  const secrets = new SecretsManagerClient({});
  const ec2 = new EC2Client({});
  const app = await readApp(secrets, repoId);
  const tokens = new Map();
  const stackName = `forge-runners-${repoId}`;
  let started = 0;

  for (const candidate of eligible) {
    if (started >= available || !freeSlots.length) break;
    const jobId = Number(candidate.jobId.N);
    const installationId = Number(candidate.installationId.N);
    if (!tokens.has(installationId)) {
      tokens.set(installationId, await installationToken(app, installationId, repoId));
    }
    const ghToken = tokens.get(installationId);
    const repo = await readRepo(repoId, ghToken);
    if (!repo.private) break;
    const job = await readJob(repo.fullName, jobId, ghToken);
    if (job.status !== 'queued') continue;

    const slotKey = freeSlots[0];
    const workKey = `work#${jobId}`;
    const attempt = 1;
    const launchToken = `${jobId}-${attempt}`;
    const runnerName = `forge-${jobId}-${attempt}`;
    const secretName = `forge-jit/${repoId}/${launchToken}`;
    const branch = candidate.branch?.S || (typeof job.branch === 'string' ? job.branch : '');
    const now = Math.floor(Date.now() / 1000);

    try {
      await db.send(new TransactWriteItemsCommand({
        TransactItems: [
          {
            Put: {
              TableName: tableName,
              ConditionExpression: 'attribute_not_exists(pk)',
              Item: {
                pk: { S: slotKey }, kind: { S: 'runner' }, work: { L: [{ S: workKey }] },
                jobId: number(jobId), installationId: number(installationId),
                attempt: number(attempt), token: { S: launchToken }, secretName: { S: secretName },
                state: { S: 'launching' }, claimedAt: number(now),
                ...(branch ? { branch: { S: branch } } : {}),
              },
            },
          },
          {
            Put: {
              TableName: tableName,
              ConditionExpression: 'attribute_not_exists(pk)',
              Item: {
                pk: { S: workKey }, jobId: number(jobId), slot: { S: slotKey },
                attempt: number(attempt), token: { S: launchToken },
                state: { S: 'launching' }, claimedAt: number(now), ttl: number(now + 14 * 86400),
              },
            },
          },
        ],
      }));
    } catch (error) {
      if (error.name === 'TransactionCanceledException') continue;
      throw error;
    }

    freeSlots.shift();
    const userData = [
      '#!/bin/sh',
      `export AWS_REGION=${region}`,
      `export FORGE_SECRET_NAME=${secretName}`,
      `export FORGE_TABLE_NAME=${tableName}`,
    ].join('\n') + '\n';

    const launched = await ec2.send(new RunInstancesCommand({
      ClientToken: launchToken,
      MinCount: 1,
      MaxCount: 1,
      LaunchTemplate: { LaunchTemplateId: launchTemplate, Version: '$Latest' },
      UserData: Buffer.from(userData, 'utf8').toString('base64'),
      TagSpecifications: [{
        ResourceType: 'instance',
        Tags: [
          { Key: 'forge-stack', Value: stackName },
          { Key: 'forge-launch', Value: launchToken },
        ],
      }],
    }));
    const instance = launched.Instances?.[0];
    if (!instance?.InstanceId) throw Error('EC2 did not return an instance ID.');
    const instanceId = instance.InstanceId;
    const launchTime = instance.LaunchTime
      ? Math.floor(new Date(instance.LaunchTime).getTime() / 1000)
      : now;
    const machineKey = `${machineRoleId}:${instanceId}`;

    await db.send(new PutItemCommand({
      TableName: tableName,
      Item: {
        pk: { S: machineKey }, slot: { S: slotKey }, kind: { S: 'runner' },
        instanceId: { S: instanceId }, launchTime: number(launchTime),
        markedAt: number(launchTime), ttl: number(now + 4 * 3600),
      },
    }));

    const { runnerId, encodedJitConfig } = await generateJitConfig(repo.fullName, ghToken, {
      name: runnerName, label: 'forge-aws', runnerGroupId: 1,
    });

    await secrets.send(new CreateSecretCommand({
      Name: secretName,
      SecretString: encodedJitConfig,
      Tags: [
        { Key: 'forge-machine', Value: machineKey },
        { Key: 'forge-stack', Value: stackName },
      ],
    }));

    await db.send(new TransactWriteItemsCommand({
      TransactItems: [
        {
          Update: {
            TableName: tableName,
            Key: { pk: { S: slotKey } },
            UpdateExpression: 'SET instanceId = :instanceId, launchTime = :launchTime, ' +
              'runnerId = :runnerId, runnerName = :runnerName, #state = :state',
            ExpressionAttributeNames: { '#state': 'state' },
            ExpressionAttributeValues: {
              ':instanceId': { S: instanceId }, ':launchTime': number(launchTime),
              ':runnerId': number(runnerId), ':runnerName': { S: runnerName },
              ':state': { S: 'running' },
            },
          },
        },
        {
          Update: {
            TableName: tableName,
            Key: { pk: { S: workKey } },
            UpdateExpression: 'SET instanceId = :instanceId, runnerId = :runnerId, ' +
              'runnerName = :runnerName, #state = :state',
            ExpressionAttributeNames: { '#state': 'state' },
            ExpressionAttributeValues: {
              ':instanceId': { S: instanceId }, ':runnerId': number(runnerId),
              ':runnerName': { S: runnerName }, ':state': { S: 'running' },
            },
          },
        },
      ],
    }));
    started += 1;
  }

  return started;
}
