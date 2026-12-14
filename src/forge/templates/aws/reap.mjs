const MARK_TIMEOUT_SECONDS = 900;
const MAX_LIFETIME_SECONDS = 10800;

const number = (value) => ({ N: String(value) });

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

async function listStackInstances(ec2, DescribeInstancesCommand, stackName) {
  const instances = [];
  let nextToken;
  do {
    const page = await ec2.send(new DescribeInstancesCommand({
      Filters: [{ Name: 'tag:forge-stack', Values: [stackName] }],
      ...(nextToken ? { NextToken: nextToken } : {}),
    }));
    for (const reservation of page.Reservations ?? []) {
      for (const inst of reservation.Instances ?? []) {
        if (inst?.InstanceId) instances.push(inst);
      }
    }
    nextToken = page.NextToken;
  } while (nextToken);
  return instances;
}

export async function reap({ repoId, tableName, machineRoleId }) {
  const { DynamoDBClient, ScanCommand, UpdateItemCommand } = await import('@aws-sdk/client-dynamodb');
  const { DescribeInstancesCommand, EC2Client, TerminateInstancesCommand } = await import('@aws-sdk/client-ec2');

  const db = new DynamoDBClient({});
  const ec2 = new EC2Client({});
  const stackName = `forge-runners-${repoId}`;
  const now = Math.floor(Date.now() / 1000);

  const active = (await listStackInstances(ec2, DescribeInstancesCommand, stackName))
    .filter((inst) => inst.State?.Name !== 'terminated');
  if (!active.length) return 0;

  const items = await scanAll(db, ScanCommand, tableName);
  const rowsByPk = new Map();
  const slotByInstance = new Map();
  const machineByInstance = new Map();
  for (const item of items) {
    const pk = item.pk?.S ?? '';
    rowsByPk.set(pk, item);
    const instId = item.instanceId?.S;
    if (!instId) continue;
    if (pk.startsWith('slot#')) slotByInstance.set(instId, item);
    else if (!pk.startsWith('work#') && !pk.startsWith('wait#') && !pk.startsWith('done#')) {
      machineByInstance.set(instId, item);
    }
  }

  let terminated = 0;
  const failures = [];
  for (const inst of active) {
    const instanceId = inst.InstanceId;
    const slot = slotByInstance.get(instanceId);
    const machineKey = machineRoleId ? `${machineRoleId}:${instanceId}` : '';
    const machineRow = (machineKey && rowsByPk.get(machineKey)) || machineByInstance.get(instanceId);

    const launchTime = inst.LaunchTime
      ? Math.floor(new Date(inst.LaunchTime).getTime() / 1000)
      : Number(machineRow?.launchTime?.N || slot?.launchTime?.N || now);
    const rawMark = Number(machineRow?.markedAt?.N || 0);
    const lastMark = rawMark > launchTime ? rawMark : launchTime;

    const tooOld = (now - launchTime) >= MAX_LIFETIME_SECONDS;
    const staleMark = (now - lastMark) >= MARK_TIMEOUT_SECONDS;
    if (!tooOld && !staleMark) continue;

    const reason = tooOld ? 'max-age' : 'no-mark';
    const overdueAt = Number(slot?.overdueAt?.N || machineRow?.overdueAt?.N || now);
    const targetKeys = [slot?.pk?.S, machineRow?.pk?.S].filter(Boolean);
    for (const pk of targetKeys) {
      await db.send(new UpdateItemCommand({
        TableName: tableName,
        Key: { pk: { S: pk } },
        UpdateExpression: 'SET overdueAt = :overdueAt, overdueReason = :reason, terminateRequestedAt = :now',
        ExpressionAttributeValues: {
          ':overdueAt': number(overdueAt),
          ':reason': { S: reason },
          ':now': number(now),
        },
      }));
    }

    try {
      await ec2.send(new TerminateInstancesCommand({ InstanceIds: [instanceId] }));
      terminated += 1;
    } catch (error) {
      failures.push(`${instanceId} (${error?.Code || error?.name || 'Error'})`);
    }
  }

  if (failures.length) {
    throw Error(`Could not terminate overdue instances: ${failures.join(', ')}.`);
  }
  return terminated;
}
