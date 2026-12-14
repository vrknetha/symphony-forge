import {
  deleteRunner, deleteRunnerByName, generateJitConfig, installationToken, readJob, readRepo,
} from './github_app.mjs';

const RUNNER_VERSION = '2.339.0';
const RUNNER_SHA256 = 'f0838d46be1acab720e7d01fdb60ff7b3b5b6c763c3de9d045aadfcbbb4a1599';
const DEFINITE_EC2_ERRORS = new Set([
  'UnauthorizedOperation', 'AccessDenied', 'AccessDeniedException', 'AuthFailure',
  'InvalidParameterValue', 'InvalidParameterCombination', 'InvalidAMIID.NotFound',
  'InvalidLaunchTemplateId.NotFound', 'InvalidSubnetID.NotFound', 'InvalidGroup.NotFound',
  'VcpuLimitExceeded', 'InstanceLimitExceeded', 'InsufficientInstanceCapacity',
  'Unsupported', 'DryRunOperation', 'OptInRequired', 'Blocked',
]);

const number = (value) => ({ N: String(value) });

function isDefiniteLaunchError(error) {
  const code = error?.Code || error?.name || '';
  if (DEFINITE_EC2_ERRORS.has(code)) return true;
  const status = error?.$metadata?.httpStatusCode;
  return typeof status === 'number' && status >= 400 && status < 500 && status !== 408 && status !== 429;
}

function isAuthLaunchError(error) {
  const code = error?.Code || error?.name || '';
  return code === 'UnauthorizedOperation' || code === 'AccessDenied' || code === 'AccessDeniedException';
}

function buildUserData({ region, secretName, tableName }) {
  return [
    '#!/usr/bin/env bash',
    'set -euo pipefail',
    `export AWS_REGION=${region}`,
    `export FORGE_SECRET_NAME=${secretName}`,
    `export FORGE_TABLE_NAME=${tableName}`,
    `RUNNER_VERSION="${RUNNER_VERSION}"`,
    `RUNNER_SHA256="${RUNNER_SHA256}"`,
    "trap 'shutdown -P now || true' EXIT",
    'shutdown -P +175 || true',
    'apt-get update -qq',
    'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io docker-compose-v2 git curl jq ca-certificates',
    'id -u runner >/dev/null 2>&1 || useradd -m -s /bin/bash runner',
    'usermod -aG docker runner || true',
    'RUNNER_HOME="$(getent passwd runner | cut -d: -f6)"',
    'RUNNER_DIR="${RUNNER_HOME}/actions-runner"',
    'mkdir -p "${RUNNER_DIR}"',
    'TARBALL="${RUNNER_DIR}/actions-runner.tar.gz"',
    'curl -fsSL -o "${TARBALL}" "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-x64-${RUNNER_VERSION}.tar.gz"',
    'echo "${RUNNER_SHA256}  ${TARBALL}" | sha256sum -c -',
    'tar -xzf "${TARBALL}" -C "${RUNNER_DIR}"',
    'rm -f "${TARBALL}"',
    'chown -R runner:runner "${RUNNER_DIR}"',
    'IMDS_TOKEN="$(curl -fsS -X PUT "http://169.254.169.254/latest/api/token" -H "X-aws-ec2-metadata-token-ttl-seconds: 21600")"',
    'ROLE_NAME="$(curl -fsS -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" "http://169.254.169.254/latest/meta-data/iam/security-credentials/")"',
    'CREDS="$(curl -fsS -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" "http://169.254.169.254/latest/meta-data/iam/security-credentials/${ROLE_NAME}")"',
    'AWS_KEY="$(printf \'%s\' "${CREDS}" | jq -r \'.AccessKeyId\')"',
    'AWS_SECRET="$(printf \'%s\' "${CREDS}" | jq -r \'.SecretAccessKey\')"',
    'AWS_TOKEN="$(printf \'%s\' "${CREDS}" | jq -r \'.Token\')"',
    'SECRETS_URL="https://secretsmanager.${AWS_REGION}.amazonaws.com/"',
    'JIT_CONFIG=""',
    'for _ in $(seq 1 24); do',
    '  REPLY="$(printf \'user = "%s:%s"\\n\' "${AWS_KEY}" "${AWS_SECRET}" | curl -fsS --aws-sigv4 "aws:amz:${AWS_REGION}:secretsmanager" -K - \\',
    '    -H "X-Amz-Target: secretsmanager.GetSecretValue" \\',
    '    -H "Content-Type: application/x-amz-json-1.1" \\',
    '    -H "x-amz-security-token: ${AWS_TOKEN}" \\',
    '    -d "$(jq -cn --arg id "${FORGE_SECRET_NAME}" \'{SecretId:$id}\')" \\',
    '    "${SECRETS_URL}" || true)"',
    '  JIT_CONFIG="$(printf \'%s\' "${REPLY}" | jq -r \'.SecretString // empty\' 2>/dev/null || true)"',
    '  if [ -n "${JIT_CONFIG}" ]; then break; fi',
    '  sleep 5',
    'done',
    '[ -n "${JIT_CONFIG}" ] || exit 1',
    'cd "${RUNNER_DIR}"',
    'printf \'%s\' "${JIT_CONFIG}" | su -s /bin/bash runner -c \'exec ./run.sh --jitconfig "$(cat)"\' &',
    'RUNNER_PID=$!',
    'printf \'user = "%s:%s"\\n\' "${AWS_KEY}" "${AWS_SECRET}" | curl -fsS --aws-sigv4 "aws:amz:${AWS_REGION}:secretsmanager" -K - \\',
    '  -H "X-Amz-Target: secretsmanager.DeleteSecret" \\',
    '  -H "Content-Type: application/x-amz-json-1.1" \\',
    '  -H "x-amz-security-token: ${AWS_TOKEN}" \\',
    '  -d "$(jq -cn --arg id "${FORGE_SECRET_NAME}" \'{SecretId:$id,ForceDeleteWithoutRecovery:true}\')" \\',
    '  "${SECRETS_URL}" >/dev/null || true',
    'wait "${RUNNER_PID}"',
  ].join('\n') + '\n';
}

async function scanAll(db, ScanCommand, tableName) {
  const items = [];
  let startKey;
  do {
    const page = await db.send(new ScanCommand({
      TableName: tableName,
      ...(startKey ? { ExclusiveStartKey: startKey } : {}),
    }));
    items.push(...(page.Items ?? []));
    startKey = page.LastEvaluatedKey;
  } while (startKey);
  return items;
}

async function deleteSecretQuietly(secrets, DeleteSecretCommand, secretName) {
  if (!secretName) return;
  try {
    await secrets.send(new DeleteSecretCommand({
      SecretId: secretName,
      ForceDeleteWithoutRecovery: true,
    }));
  } catch (error) {
    if (!['ResourceNotFoundException', 'InvalidRequestException'].includes(error?.name)) throw error;
  }
}

async function readApp(secrets, GetSecretValueCommand, repoId) {
  const found = await secrets.send(new GetSecretValueCommand({
    SecretId: `forge-runners-${repoId}-app`,
  }));
  return JSON.parse(found.SecretString);
}

export async function admit({ repoId, tableName, machineLimit, launchTemplate, machineRoleId, region }) {
  const {
    DynamoDBClient, DeleteItemCommand, PutItemCommand, ScanCommand, TransactWriteItemsCommand, UpdateItemCommand,
  } = await import('@aws-sdk/client-dynamodb');
  const {
    DescribeInstancesCommand, EC2Client, RunInstancesCommand, TerminateInstancesCommand,
  } = await import('@aws-sdk/client-ec2');
  const {
    CreateSecretCommand, DeleteSecretCommand, GetSecretValueCommand, SecretsManagerClient,
  } = await import('@aws-sdk/client-secrets-manager');

  const db = new DynamoDBClient({});
  const ec2 = new EC2Client({});
  const secrets = new SecretsManagerClient({});
  const stackName = `forge-runners-${repoId}`;
  const now = Math.floor(Date.now() / 1000);

  const items = await scanAll(db, ScanCommand, tableName);
  const slots = new Map();
  const works = new Set();
  const waits = new Map();
  for (const item of items) {
    const pk = item.pk?.S ?? '';
    if (pk.startsWith('slot#')) slots.set(pk, item);
    else if (pk.startsWith('work#')) works.add(pk);
    else if (pk.startsWith('wait#')) waits.set(pk, item);
  }

  let appCache;
  const tokens = new Map();
  const repos = new Map();
  async function ghContext(installationId) {
    if (!appCache) appCache = await readApp(secrets, GetSecretValueCommand, repoId);
    if (!tokens.has(installationId)) {
      tokens.set(installationId, await installationToken(appCache, installationId, repoId));
    }
    const token = tokens.get(installationId);
    if (!repos.has(installationId)) {
      repos.set(installationId, await readRepo(repoId, token));
    }
    return { token, repo: repos.get(installationId) };
  }

  async function cleanupRunner(slot) {
    const installationId = Number(slot.installationId?.N || 0);
    if (!installationId) return;
    try {
      const { token, repo } = await ghContext(installationId);
      if (slot.runnerId?.N) {
        await deleteRunner(repo.fullName, Number(slot.runnerId.N), token);
      } else if (slot.runnerName?.S || (slot.jobId?.N && slot.attempt?.N)) {
        const name = slot.runnerName?.S || `forge-${slot.jobId.N}-${slot.attempt.N}`;
        await deleteRunnerByName(repo.fullName, name, token);
      }
    } catch {
      // Best effort during cleanup; confirmed-termination release retries if still present.
    }
  }

  async function cleanupPendingRunners() {
    const failures = [];
    for (const [slotKey, slot] of slots.entries()) {
      if (!slot.assignedJobId?.N) {
        await cleanupRunner(slot);
        try {
          await deleteSecretQuietly(secrets, DeleteSecretCommand, slot.secretName?.S);
        } catch (error) {
          failures.push(`${slotKey} (${error?.name || 'Error'})`);
        }
      }
    }
    if (failures.length) {
      throw Error(`Could not delete pending runner secrets: ${failures.join(', ')}.`);
    }
  }

  async function releaseUnlaunchedSlot(slotKey, slot) {
    const workKeys = (slot.work?.L ?? []).map((entry) => entry.S).filter(Boolean);
    if (!workKeys.length && slot.jobId?.N) workKeys.push(`work#${slot.jobId.N}`);
    await db.send(new TransactWriteItemsCommand({
      TransactItems: [
        { Delete: { TableName: tableName, Key: { pk: { S: slotKey } } } },
        ...workKeys.map((key) => ({ Delete: { TableName: tableName, Key: { pk: { S: key } } } })),
      ],
    }));
    slots.delete(slotKey);
    for (const key of workKeys) works.delete(key);
  }

  async function releaseTerminatedSlot(slotKey, slot) {
    const instanceId = slot.instanceId.S;
    const launchTime = Number(slot.launchTime?.N || slot.claimedAt?.N || now);
    const minutes = Math.max(0, Math.ceil((now - launchTime) / 60));
    await deleteSecretQuietly(secrets, DeleteSecretCommand, slot.secretName?.S);
    await cleanupRunner(slot);
    const sameJob = slot.assignedJobId?.N && slot.assignedJobId.N === slot.jobId?.N;
    const assigned = slot.assignedBranch?.S || (sameJob ? slot.branch?.S : '');
    const doneBranch = slot.state?.S === 'failed' ? '' : (assigned || '');
    try {
      await db.send(new PutItemCommand({
        TableName: tableName,
        ConditionExpression: 'attribute_not_exists(pk)',
        Item: {
          pk: { S: `done#${instanceId}` }, instanceId: { S: instanceId },
          size: { S: 'm7i.xlarge' }, minutes: number(minutes),
          branch: { S: doneBranch }, finishedAt: number(now), ttl: number(now + 14 * 86400),
        },
      }));
    } catch (error) {
      if (error.name !== 'ConditionalCheckFailedException') throw error;
    }
    const workKeys = (slot.work?.L ?? []).map((entry) => entry.S).filter(Boolean);
    const deletes = [
      { Delete: { TableName: tableName, Key: { pk: { S: slotKey } } } },
      ...workKeys.map((key) => ({ Delete: { TableName: tableName, Key: { pk: { S: key } } } })),
    ];
    if (machineRoleId) {
      deletes.push({ Delete: { TableName: tableName, Key: { pk: { S: `${machineRoleId}:${instanceId}` } } } });
    }
    await db.send(new TransactWriteItemsCommand({ TransactItems: deletes }));
    slots.delete(slotKey);
    for (const key of workKeys) works.delete(key);
  }

  async function finishInstanceLaunch(slotKey, slot, instanceId, launchTime, ghToken, repoFullName) {
    const jobId = Number(slot.jobId.N);
    const attempt = Number(slot.attempt.N);
    const runnerName = `forge-${jobId}-${attempt}`;
    const secretName = slot.secretName.S;
    const workKey = `work#${jobId}`;
    const machineKey = `${machineRoleId}:${instanceId}`;
    let runnerId;
    try {
      await db.send(new PutItemCommand({
        TableName: tableName,
        Item: {
          pk: { S: machineKey }, slot: { S: slotKey }, kind: { S: 'runner' },
          instanceId: { S: instanceId }, launchTime: number(launchTime),
          markedAt: number(launchTime), ttl: number(now + 4 * 3600),
        },
      }));
      await db.send(new UpdateItemCommand({
        TableName: tableName,
        Key: { pk: { S: slotKey } },
        UpdateExpression: 'SET instanceId = :instanceId, launchTime = :launchTime, runnerName = :runnerName',
        ExpressionAttributeValues: {
          ':instanceId': { S: instanceId }, ':launchTime': number(launchTime), ':runnerName': { S: runnerName },
        },
      }));
      slot.instanceId = { S: instanceId };
      slot.launchTime = number(launchTime);
      slot.runnerName = { S: runnerName };

      const jit = await generateJitConfig(repoFullName, ghToken, {
        name: runnerName, label: 'forge-aws', runnerGroupId: 1,
      });
      runnerId = jit.runnerId;
      slot.runnerId = number(runnerId);

      try {
        await secrets.send(new CreateSecretCommand({
          Name: secretName,
          SecretString: jit.encodedJitConfig,
          Tags: [
            { Key: 'forge-machine', Value: machineKey },
            { Key: 'forge-stack', Value: stackName },
          ],
        }));
      } catch (error) {
        if (error?.name !== 'ResourceExistsException') throw error;
      }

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
                ':runnerId': number(runnerId), ':runnerName': { S: runnerName }, ':state': { S: 'running' },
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
      slot.state = { S: 'running' };
      return true;
    } catch {
      slot.instanceId = { S: instanceId };
      slot.launchTime = number(launchTime);
      slot.state = { S: 'failed' };
      try {
        await db.send(new UpdateItemCommand({
          TableName: tableName,
          Key: { pk: { S: slotKey } },
          UpdateExpression: 'SET instanceId = :instanceId, launchTime = :launchTime, ' +
            'runnerName = :runnerName, #state = :state',
          ExpressionAttributeNames: { '#state': 'state' },
          ExpressionAttributeValues: {
            ':instanceId': { S: instanceId }, ':launchTime': number(launchTime),
            ':runnerName': { S: runnerName }, ':state': { S: 'failed' },
          },
        }));
      } catch {
        // Proceed directly to termination even if the state write failed.
      }
      if (runnerId) {
        await deleteRunner(repoFullName, runnerId, ghToken).catch(() => {});
      } else {
        await deleteRunnerByName(repoFullName, runnerName, ghToken).catch(() => {});
      }
      await deleteSecretQuietly(secrets, DeleteSecretCommand, secretName).catch(() => {});
      await ec2.send(new TerminateInstancesCommand({ InstanceIds: [instanceId] })).catch(() => {});
      return false;
    }
  }

  // 1. Reconcile actual runner assignments so displaced waiting jobs can relaunch on a fresh attempt.
  for (const [slotKey, slot] of slots.entries()) {
    const slotRunnerId = slot.runnerId?.N;
    const slotRunnerName = slot.runnerName?.S;
    if (!slotRunnerId && !slotRunnerName) continue;
    const matched = [...waits.values()].find((wait) =>
      (slotRunnerId && wait.runnerId?.N === slotRunnerId) ||
      (slotRunnerName && wait.runnerName?.S === slotRunnerName));
    if (!matched) continue;
    const assignedJobId = Number(matched.jobId.N);
    const assignedBranch = matched.branch?.S || '';
    if (Number(slot.assignedJobId?.N || 0) !== assignedJobId) {
      const originalJobId = Number(slot.jobId?.N || 0);
      const originalWorkKey = originalJobId ? `work#${originalJobId}` : '';
      const newWorkList = assignedJobId === originalJobId
        ? (slot.work?.L ?? [{ S: `work#${assignedJobId}` }])
        : [{ S: `work#${assignedJobId}` }];
      await db.send(new UpdateItemCommand({
        TableName: tableName,
        Key: { pk: { S: slotKey } },
        UpdateExpression: 'SET assignedJobId = :jobId, assignedBranch = :branch, #work = :work',
        ExpressionAttributeNames: { '#work': 'work' },
        ExpressionAttributeValues: {
          ':jobId': number(assignedJobId), ':branch': { S: assignedBranch }, ':work': { L: newWorkList },
        },
      }));
      slot.assignedJobId = number(assignedJobId);
      slot.assignedBranch = { S: assignedBranch };
      slot.work = { L: newWorkList };
      if (originalWorkKey && assignedJobId !== originalJobId && works.has(originalWorkKey)) {
        await db.send(new DeleteItemCommand({ TableName: tableName, Key: { pk: { S: originalWorkKey } } }));
        works.delete(originalWorkKey);
      }
    }
  }

  // 2. Reconcile occupied slots against EC2 before admitting new jobs.
  let started = 0;
  const withInstance = [...slots.entries()].filter(([, slot]) => slot.instanceId?.S);
  if (withInstance.length) {
    const instanceStates = new Map();
    const ids = withInstance.map(([, slot]) => slot.instanceId.S);
    const described = await ec2.send(new DescribeInstancesCommand({ InstanceIds: ids }));
    for (const reservation of described.Reservations ?? []) {
      for (const inst of reservation.Instances ?? []) {
        instanceStates.set(inst.InstanceId, inst);
      }
    }
    for (const [slotKey, slot] of withInstance) {
      const instanceId = slot.instanceId.S;
      const inst = instanceStates.get(instanceId);
      if (inst?.State?.Name === 'terminated') {
        await releaseTerminatedSlot(slotKey, slot);
      } else if (inst && (slot.state?.S === 'failed' || slot.state?.S === 'launching')) {
        await cleanupRunner(slot);
        await deleteSecretQuietly(secrets, DeleteSecretCommand, slot.secretName?.S).catch(() => {});
        await ec2.send(new TerminateInstancesCommand({ InstanceIds: [instanceId] })).catch(() => {});
      }
    }
  }

  // 3. Reconcile unresolved launches (claimed without an instance ID) by forge-launch tag.
  const withoutInstance = [...slots.entries()].filter(([, slot]) => !slot.instanceId?.S && slot.token?.S);
  for (const [slotKey, slot] of withoutInstance) {
    const launchToken = slot.token.S;
    const described = await ec2.send(new DescribeInstancesCommand({
      Filters: [
        { Name: 'tag:forge-stack', Values: [stackName] },
        { Name: 'tag:forge-launch', Values: [launchToken] },
      ],
    }));
    const found = (described.Reservations ?? []).flatMap((r) => r.Instances ?? [])[0];
    const jobId = Number(slot.jobId.N);
    const installationId = Number(slot.installationId.N);
    if (found?.InstanceId) {
      const launchTime = found.LaunchTime ? Math.floor(new Date(found.LaunchTime).getTime() / 1000) : now;
      slot.instanceId = { S: found.InstanceId };
      slot.launchTime = number(launchTime);
      if (found.State?.Name === 'terminated') {
        await releaseTerminatedSlot(slotKey, slot);
        continue;
      }
      let eligible = false;
      let ctx;
      try {
        ctx = await ghContext(installationId);
        if (ctx.repo.private) {
          const liveJob = await readJob(ctx.repo.fullName, jobId, ctx.token);
          eligible = liveJob.status === 'queued';
        }
      } catch {
        eligible = false;
      }
      if (eligible && ctx) {
        await deleteRunnerByName(ctx.repo.fullName, `forge-${jobId}-${slot.attempt.N}`, ctx.token).catch(() => {});
        if (await finishInstanceLaunch(slotKey, slot, found.InstanceId, launchTime, ctx.token, ctx.repo.fullName)) {
          started += 1;
        }
      } else {
        await db.send(new UpdateItemCommand({
          TableName: tableName,
          Key: { pk: { S: slotKey } },
          UpdateExpression: 'SET instanceId = :instanceId, launchTime = :launchTime, #state = :state',
          ExpressionAttributeNames: { '#state': 'state' },
          ExpressionAttributeValues: {
            ':instanceId': { S: found.InstanceId }, ':launchTime': number(launchTime), ':state': { S: 'failed' },
          },
        })).catch(() => {});
        await cleanupRunner(slot);
        await deleteSecretQuietly(secrets, DeleteSecretCommand, slot.secretName?.S).catch(() => {});
        await ec2.send(new TerminateInstancesCommand({ InstanceIds: [found.InstanceId] })).catch(() => {});
      }
      continue;
    }
    if (now - Number(slot.claimedAt?.N || now) >= 120) {
      let ctx;
      try {
        ctx = await ghContext(installationId);
      } catch {
        continue;
      }
      if (!ctx.repo.private) {
        await cleanupPendingRunners();
        continue;
      }
      let liveJob;
      try {
        liveJob = await readJob(ctx.repo.fullName, jobId, ctx.token);
      } catch {
        continue;
      }
      if (liveJob.status !== 'queued') continue;
      try {
        const launched = await ec2.send(new RunInstancesCommand({
          ClientToken: launchToken,
          MinCount: 1,
          MaxCount: 1,
          LaunchTemplate: { LaunchTemplateId: launchTemplate, Version: '$Latest' },
          UserData: Buffer.from(buildUserData({ region, secretName: slot.secretName.S, tableName }), 'utf8')
            .toString('base64'),
          TagSpecifications: [{
            ResourceType: 'instance',
            Tags: [
              { Key: 'forge-stack', Value: stackName },
              { Key: 'forge-launch', Value: launchToken },
            ],
          }],
        }));
        const inst = launched.Instances?.[0];
        if (inst?.InstanceId) {
          const launchTime = inst.LaunchTime ? Math.floor(new Date(inst.LaunchTime).getTime() / 1000) : now;
          if (await finishInstanceLaunch(slotKey, slot, inst.InstanceId, launchTime, ctx.token, ctx.repo.fullName)) {
            started += 1;
          }
        }
      } catch (error) {
        if (isDefiniteLaunchError(error)) {
          await cleanupRunner(slot);
          await deleteSecretQuietly(secrets, DeleteSecretCommand, slot.secretName?.S).catch(() => {});
          await releaseUnlaunchedSlot(slotKey, slot);
        }
      }
    }
  }

  // 4. Admit eligible queued jobs oldest first up to the machine limit.
  const eligible = [...waits.values()]
    .filter((item) => item.status?.S === 'queued' && !works.has(`work#${item.jobId?.N}`))
    .sort((a, b) => Number(a.receivedAt?.N || 0) - Number(b.receivedAt?.N || 0) ||
      Number(a.jobId?.N || 0) - Number(b.jobId?.N || 0));

  const available = Math.max(0, machineLimit - slots.size);
  const freeSlots = [];
  for (let i = 1; i <= machineLimit; i += 1) {
    if (!slots.has(`slot#${i}`)) freeSlots.push(`slot#${i}`);
  }
  if (!available || !freeSlots.length || !eligible.length) return started;

  let admitted = 0;
  for (const candidate of eligible) {
    if (admitted >= available || !freeSlots.length) break;
    const jobId = Number(candidate.jobId.N);
    const installationId = Number(candidate.installationId.N);
    let ctx;
    try {
      ctx = await ghContext(installationId);
    } catch {
      continue;
    }
    if (!ctx.repo.private) {
      await cleanupPendingRunners();
      break;
    }
    let job;
    try {
      job = await readJob(ctx.repo.fullName, jobId, ctx.token);
    } catch {
      // Leave unreadable work waiting while allowing later eligible jobs to proceed.
      continue;
    }
    if (job.status !== 'queued') {
      if (job.status === 'completed' || job.status === 'in_progress') {
        await db.send(new UpdateItemCommand({
          TableName: tableName,
          Key: { pk: { S: `wait#${jobId}` } },
          UpdateExpression: 'SET #status = :status',
          ExpressionAttributeNames: { '#status': 'status' },
          ExpressionAttributeValues: { ':status': { S: job.status } },
        })).catch(() => {});
      }
      continue;
    }

    const slotKey = freeSlots[0];
    const workKey = `work#${jobId}`;
    const attempt = Number(candidate.lastAttempt?.N || 0) + 1;
    const launchToken = `${jobId}-${attempt}`;
    const secretName = `forge-jit/${repoId}/${launchToken}`;
    const branch = candidate.branch?.S || (typeof job.branch === 'string' ? job.branch : '');
    const slotItem = {
      pk: { S: slotKey }, kind: { S: 'runner' }, work: { L: [{ S: workKey }] },
      jobId: number(jobId), installationId: number(installationId),
      attempt: number(attempt), token: { S: launchToken }, secretName: { S: secretName },
      state: { S: 'launching' }, claimedAt: number(now),
      ...(branch ? { branch: { S: branch } } : {}),
    };

    try {
      await db.send(new TransactWriteItemsCommand({
        TransactItems: [
          { Put: { TableName: tableName, ConditionExpression: 'attribute_not_exists(pk)', Item: slotItem } },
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
          {
            Update: {
              TableName: tableName,
              Key: { pk: { S: `wait#${jobId}` } },
              UpdateExpression: 'SET lastAttempt = :attempt',
              ExpressionAttributeValues: { ':attempt': number(attempt) },
            },
          },
        ],
      }));
    } catch (error) {
      if (error.name === 'TransactionCanceledException') continue;
      throw error;
    }

    freeSlots.shift();
    slots.set(slotKey, slotItem);
    works.add(workKey);

    let launched;
    try {
      launched = await ec2.send(new RunInstancesCommand({
        ClientToken: launchToken,
        MinCount: 1,
        MaxCount: 1,
        LaunchTemplate: { LaunchTemplateId: launchTemplate, Version: '$Latest' },
        UserData: Buffer.from(buildUserData({ region, secretName, tableName }), 'utf8').toString('base64'),
        TagSpecifications: [{
          ResourceType: 'instance',
          Tags: [
            { Key: 'forge-stack', Value: stackName },
            { Key: 'forge-launch', Value: launchToken },
          ],
        }],
      }));
    } catch (error) {
      if (isDefiniteLaunchError(error)) {
        await releaseUnlaunchedSlot(slotKey, slotItem);
        freeSlots.unshift(slotKey);
        if (isAuthLaunchError(error)) break;
      } else {
        admitted += 1;
      }
      // Ambiguous launch errors hold the slot for tag reconciliation on a later tick.
      continue;
    }

    const instance = launched.Instances?.[0];
    admitted += 1;
    if (!instance?.InstanceId) continue;
    const launchTime = instance.LaunchTime ? Math.floor(new Date(instance.LaunchTime).getTime() / 1000) : now;
    if (await finishInstanceLaunch(slotKey, slotItem, instance.InstanceId, launchTime, ctx.token, ctx.repo.fullName)) {
      started += 1;
    }
  }

  return started;
}
