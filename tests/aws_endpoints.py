"""Node fixtures for the GitHub responses at the packaged Lambda boundary."""
import json
import os
import shutil
import subprocess
import zipfile

NODE = shutil.which("node")
APP_REPO = "acme-corp/customer-account-management-backend"

GITHUB = """
import { generateKeyPairSync } from 'node:crypto';
const { privateKey } = generateKeyPairSync('rsa', {
  modulusLength: 2048, privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
  publicKeyEncoding: { type: 'spki', format: 'pem' },
});
process.env.TEST_APP = JSON.stringify({
  id: 1, slug: 'forge-test', pem: privateKey, webhook_secret: 'runner-app-test-secret',
});
const scenario = process.env.GITHUB_CASE;
const repo = { id: scenario === 'wrong-repo' ? 43 : 42, private: scenario !== 'public',
  full_name: '__APP_REPO__', extra: true };
const permissions = { administration: 'write', actions: scenario === 'wrong-permissions' ? 'write' : 'read',
  metadata: 'read' };
const install = { id: 70, repository_selection: scenario === 'all' ? 'all' : 'selected', permissions };
let listed = false;
globalThis.fetch = async (url, options) => {
  const { pathname, searchParams, origin } = new URL(url);
  if (origin !== 'https://api.github.com') throw Error('Unexpected GitHub origin');
  const auth = options.headers.Authorization;
  if (pathname === '/app-manifests/owner-approved/conversions' && options.method === 'POST' && !auth) {
    return Response.json({ ...JSON.parse(process.env.TEST_APP), ignored: 'ignored' });
  }
  if (pathname === '/app/installations' && auth?.startsWith('Bearer ey')) {
    const more = scenario === 'extra-install' && !searchParams.has('page');
    return Response.json(searchParams.has('page') ? [{ ...install, id: 71 }] : [install],
      { headers: more ? { Link: '<https://api.github.com/app/installations?page=2>; rel="next"' } : {} });
  }
  if (pathname === '/app/installations/70/access_tokens' && auth?.startsWith('Bearer ey') &&
      options.method === 'POST' && !JSON.parse(options.body).repository_ids) {
    return Response.json({ token: 'full-scope', permissions });
  }
  if (auth === 'Bearer full-scope' && pathname === '/installation/repositories') {
    const more = scenario === 'too broad' && !searchParams.has('page');
    listed = !more;
    return Response.json({ repositories: searchParams.has('page') ? [{ id: 43 }] : [repo] },
      { headers: more ? { Link: '<https://api.github.com/installation/repositories?page=2>; rel="next"' } : {} });
  }
  if (auth === 'Bearer full-scope' && pathname === '/repos/' + repo.full_name && listed) {
    return Response.json(repo);
  }
  throw Error('Unexpected GitHub call');
};
"""


def github_fixture(tmp_path):
    path = tmp_path / "github.mjs"
    path.write_text(GITHUB.replace("__APP_REPO__", APP_REPO), encoding="utf-8")
    return {"github_fixture": str(path), "real_node": NODE}


def deliver_jobs(folder, package, app, events):
    with zipfile.ZipFile(package) as packed:
        packed.extractall(folder)
    for service, source in {
        "secrets-manager": """
exports.GetSecretValueCommand = class { constructor(input) { this.input = input; } };
exports.SecretsManagerClient = class {
  async send({input}) {
    if (input.SecretId !== 'forge-runners-42-app') throw Error('Wrong App secret');
    return { SecretString: process.env.STORED_APP };
  }
};
""",
        "dynamodb": r"""
exports.PutItemCommand = class { constructor(input) { this.input = input; } };
exports.rows = {};
exports.DynamoDBClient = class {
  async send({input}) {
    if (input.TableName !== 'forge-runners-42') throw Error('Wrong table');
    if (process.env.FAIL_WRITE) throw Error('Table unavailable');
    const {Item, ConditionExpression, ExpressionAttributeValues, ExpressionAttributeNames} = input;
    const key = Item.pk.S;
    const row = exports.rows[key];
    const allowed = !ConditionExpression || ConditionExpression.split(' OR ').some(part => {
      if (part === 'attribute_not_exists(pk)') return !row;
      const match = /^(#\w+) IN \((.*)\)$/.exec(part);
      if (!match) throw Error('Unexpected condition: ' + part);
      return match[2].split(', ').some(value =>
        row?.[ExpressionAttributeNames[match[1]]]?.S === ExpressionAttributeValues[value].S);
    });
    if (!allowed) throw Object.assign(Error(), {name: 'ConditionalCheckFailedException'});
    exports.rows[key] = Item;
  }
};
""",
    }.items():
        sdk = folder / "node_modules" / f"@aws-sdk/client-{service}"
        sdk.mkdir(parents=True)
        (sdk / "index.js").write_text(source, encoding="utf-8")

    driver = """
const {readFileSync} = require('node:fs');
const {handler} = require('./index.js');
const {rows} = require('@aws-sdk/client-dynamodb');
(async () => {
  const {app, events} = JSON.parse(readFileSync(0, 'utf8'));
  const results = [];
  for (const {event, emptySecret, failWrite} of events) {
    process.env.STORED_APP = JSON.stringify(emptySecret ? {...app, webhook_secret: ''} : app);
    if (failWrite) process.env.FAIL_WRITE = '1';
    try {
      results.push({reply: await handler(event), rows: structuredClone(rows)});
    } catch (error) {
      if (!failWrite || error.message !== 'Table unavailable') throw error;
      results.push({writeFailed: true, rows: structuredClone(rows)});
    } finally {
      delete process.env.FAIL_WRITE;
    }
  }
  console.log(JSON.stringify(results));
})();
"""
    run = subprocess.run([NODE, "-e", driver], cwd=folder, text=True, capture_output=True, timeout=40,
                         input=json.dumps({"app": app, "events": events}),
                         env={**os.environ, "REPO_ID": "42", "TABLE_NAME": "forge-runners-42",
                              "RUNNERS_ENABLED": "true"})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def run_scenario(folder, webhook_package, timer_package, steps, *, app=None, extra=None, machine_limit=2):
    """Run packaged webhook and timer zips across a multi-step timeline of events, ticks, and faults."""
    for name, package in (("webhook", webhook_package), ("timer", timer_package)):
        target = folder / name
        target.mkdir(parents=True)
        with zipfile.ZipFile(package) as packed:
            packed.extractall(target)

    for service, source in {
        "secrets-manager": """
exports.GetSecretValueCommand = class { constructor(input) { this.input = input; } };
exports.CreateSecretCommand = class { constructor(input) { this.input = input; } };
exports.DeleteSecretCommand = class { constructor(input) { this.input = input; } };
exports.secrets = {};
exports.createdSecrets = {};
exports.deletedSecrets = [];
exports.deleteErrors = {};
exports.SecretsManagerClient = class {
  async send(cmd) {
    const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
    if (cmd instanceof exports.GetSecretValueCommand) {
      if (cmd.input.SecretId !== 'forge-runners-42-app') throw Error('Wrong App secret: ' + cmd.input.SecretId);
      return { SecretString: process.env.STORED_APP, ...extra };
    }
    if (cmd instanceof exports.CreateSecretCommand) {
      if (exports.secrets[cmd.input.Name]) throw Object.assign(Error(), { name: 'ResourceExistsException' });
      const entry = { SecretString: cmd.input.SecretString, Tags: cmd.input.Tags ?? [] };
      exports.secrets[cmd.input.Name] = entry;
      exports.createdSecrets[cmd.input.Name] = structuredClone(entry);
      return { ARN: 'arn:aws:secretsmanager:ap-south-1:123456789012:secret:' + cmd.input.Name,
               Name: cmd.input.Name, ...extra };
    }
    if (cmd instanceof exports.DeleteSecretCommand) {
      const fail = exports.deleteErrors[cmd.input.SecretId];
      if (fail) {
        if (fail.once) delete exports.deleteErrors[cmd.input.SecretId];
        throw Object.assign(Error(fail.name), { name: fail.name });
      }
      exports.deletedSecrets.push(cmd.input.SecretId);
      if (!exports.secrets[cmd.input.SecretId]) throw Object.assign(Error(), { name: 'ResourceNotFoundException' });
      delete exports.secrets[cmd.input.SecretId];
      return { Name: cmd.input.SecretId, ...extra };
    }
    throw Error('Unexpected SecretsManager command');
  }
};
""",
        "dynamodb": r"""
exports.PutItemCommand = class { constructor(input) { this.input = input; } };
exports.UpdateItemCommand = class { constructor(input) { this.input = input; } };
exports.DeleteItemCommand = class { constructor(input) { this.input = input; } };
exports.ScanCommand = class { constructor(input) { this.input = input; } };
exports.TransactWriteItemsCommand = class { constructor(input) { this.input = input; } };
exports.rows = {};
exports.scanError = null;
exports.updateError = null;
function checkCondition(row, cond, names, values) {
  if (!cond) return true;
  return cond.split(' OR ').some(part => {
    if (part === 'attribute_not_exists(pk)') return !row;
    if (part === 'attribute_exists(pk)') return Boolean(row);
    const match = /^(#\w+) IN \((.*)\)$/.exec(part);
    if (!match) throw Error('Unexpected condition: ' + part);
    return match[2].split(', ').some(value => row?.[names[match[1]]]?.S === values[value].S);
  });
}
function applyUpdate(row, expr, names = {}, values = {}) {
  if (!expr.startsWith('SET ')) throw Error('Unexpected update: ' + expr);
  for (const part of expr.slice(4).split(',')) {
    const [lhs, rhs] = part.trim().split('=').map(s => s.trim());
    if (values[rhs] === undefined) throw Error('Missing update value: ' + rhs);
    row[names[lhs] ?? lhs] = structuredClone(values[rhs]);
  }
}
exports.DynamoDBClient = class {
  async send(cmd) {
    const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
    if (cmd instanceof exports.ScanCommand) {
      if (cmd.input.TableName !== 'forge-runners-42') throw Error('Wrong table');
      if (exports.scanError) {
        const spec = exports.scanError;
        if (spec.once) exports.scanError = null;
        throw Object.assign(Error(spec.message || spec.name), { name: spec.name, Code: spec.name });
      }
      return { Items: Object.values(exports.rows).map(r => structuredClone(r)), ...extra };
    }
    if (cmd instanceof exports.PutItemCommand) {
      if (cmd.input.TableName !== 'forge-runners-42') throw Error('Wrong table');
      const { Item, ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues } = cmd.input;
      const key = Item.pk.S;
      if (!checkCondition(exports.rows[key], ConditionExpression, ExpressionAttributeNames, ExpressionAttributeValues)) {
        throw Object.assign(Error(), { name: 'ConditionalCheckFailedException' });
      }
      exports.rows[key] = structuredClone(Item);
      return { ...extra };
    }
    if (cmd instanceof exports.UpdateItemCommand) {
      if (cmd.input.TableName !== 'forge-runners-42') throw Error('Wrong table');
      const key = cmd.input.Key.pk.S;
      if (exports.updateError && (!exports.updateError.pk || exports.updateError.pk === key)) {
        const spec = exports.updateError;
        if (spec.once) exports.updateError = null;
        throw Object.assign(Error(spec.message || spec.name), { name: spec.name, Code: spec.name });
      }
      if (!checkCondition(exports.rows[key], cmd.input.ConditionExpression,
                          cmd.input.ExpressionAttributeNames, cmd.input.ExpressionAttributeValues)) {
        throw Object.assign(Error(), { name: 'ConditionalCheckFailedException' });
      }
      const row = exports.rows[key] ?? (exports.rows[key] = { pk: { S: key } });
      applyUpdate(row, cmd.input.UpdateExpression, cmd.input.ExpressionAttributeNames, cmd.input.ExpressionAttributeValues);
      return { ...extra };
    }
    if (cmd instanceof exports.DeleteItemCommand) {
      if (cmd.input.TableName !== 'forge-runners-42') throw Error('Wrong table');
      delete exports.rows[cmd.input.Key.pk.S];
      return { ...extra };
    }
    if (cmd instanceof exports.TransactWriteItemsCommand) {
      for (const entry of cmd.input.TransactItems) {
        if (entry.Put) {
          if (entry.Put.TableName !== 'forge-runners-42') throw Error('Wrong table');
          const key = entry.Put.Item.pk.S;
          if (!checkCondition(exports.rows[key], entry.Put.ConditionExpression,
                              entry.Put.ExpressionAttributeNames, entry.Put.ExpressionAttributeValues)) {
            throw Object.assign(Error(), { name: 'TransactionCanceledException' });
          }
        }
      }
      for (const entry of cmd.input.TransactItems) {
        if (entry.Put) exports.rows[entry.Put.Item.pk.S] = structuredClone(entry.Put.Item);
        if (entry.Update) {
          if (entry.Update.TableName !== 'forge-runners-42') throw Error('Wrong table');
          const key = entry.Update.Key.pk.S;
          const row = exports.rows[key];
          if (!row) throw Error('Missing row for update: ' + key);
          applyUpdate(row, entry.Update.UpdateExpression,
                      entry.Update.ExpressionAttributeNames, entry.Update.ExpressionAttributeValues);
        }
        if (entry.Delete) {
          if (entry.Delete.TableName !== 'forge-runners-42') throw Error('Wrong table');
          delete exports.rows[entry.Delete.Key.pk.S];
        }
      }
      return { ...extra };
    }
    throw Error('Unexpected DynamoDB command');
  }
};
""",
        "ec2": """
exports.RunInstancesCommand = class { constructor(input) { this.input = input; } };
exports.DescribeInstancesCommand = class { constructor(input) { this.input = input; } };
exports.TerminateInstancesCommand = class { constructor(input) { this.input = input; } };
exports.launches = [];
exports.terminatedRequests = [];
exports.instances = {};
exports.byToken = {};
exports.nextError = null;
exports.terminateError = null;
exports.EC2Client = class {
  async send(cmd) {
    const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
    if (cmd instanceof exports.RunInstancesCommand) {
      exports.launches.push(structuredClone(cmd.input));
      if (exports.nextError) {
        const spec = exports.nextError;
        if (spec.once) exports.nextError = null;
        if (spec.createHidden && !exports.byToken[cmd.input.ClientToken]) {
          const id = 'i-' + String(Object.keys(exports.instances).length + 1).padStart(4, '0');
          const tags = (cmd.input.TagSpecifications ?? []).flatMap(s => s.Tags ?? []);
          exports.instances[id] = { InstanceId: id, State: { Name: 'running' },
                                    LaunchTime: new Date(Date.now()), Tags: tags, ...extra };
          exports.byToken[cmd.input.ClientToken] = id;
        }
        throw Object.assign(Error(spec.message || spec.name), { name: spec.name, Code: spec.name });
      }
      if (!exports.byToken[cmd.input.ClientToken]) {
        const id = 'i-' + String(Object.keys(exports.instances).length + 1).padStart(4, '0');
        const tags = (cmd.input.TagSpecifications ?? []).flatMap(s => s.Tags ?? []);
        exports.instances[id] = { InstanceId: id, State: { Name: 'running' },
                                  LaunchTime: new Date(Date.now()), Tags: tags, ...extra };
        exports.byToken[cmd.input.ClientToken] = id;
      }
      const inst = exports.instances[exports.byToken[cmd.input.ClientToken]];
      return { Instances: [structuredClone(inst)], ...extra };
    }
    if (cmd instanceof exports.DescribeInstancesCommand) {
      let list = Object.values(exports.instances);
      if (cmd.input.InstanceIds) {
        const wanted = new Set(cmd.input.InstanceIds);
        list = list.filter(i => wanted.has(i.InstanceId));
      }
      for (const f of cmd.input.Filters ?? []) {
        if (f.Name.startsWith('tag:')) {
          const key = f.Name.slice(4);
          const vals = new Set(f.Values ?? []);
          list = list.filter(i => (i.Tags ?? []).some(t => t.Key === key && vals.has(t.Value)));
        }
      }
      return { Reservations: list.length ? [{ Instances: list.map(i => structuredClone(i)) }] : [], ...extra };
    }
    if (cmd instanceof exports.TerminateInstancesCommand) {
      if (exports.terminateError) {
        const spec = exports.terminateError;
        if (spec.once) exports.terminateError = null;
        throw Object.assign(Error(spec.message || spec.name), { name: spec.name, Code: spec.name });
      }
      for (const id of cmd.input.InstanceIds ?? []) {
        exports.terminatedRequests.push(id);
        if (exports.instances[id] && exports.instances[id].State.Name !== 'terminated') {
          exports.instances[id].State = { Name: 'shutting-down' };
        }
      }
      return { TerminatingInstances: (cmd.input.InstanceIds ?? []).map(id => ({ InstanceId: id })), ...extra };
    }
    throw Error('Unexpected EC2 command');
  }
};
""",
    }.items():
        sdk = folder / "node_modules" / f"@aws-sdk/client-{service}"
        sdk.mkdir(parents=True)
        (sdk / "index.js").write_text(source, encoding="utf-8")

    driver = """
const { createHmac, generateKeyPairSync } = require('node:crypto');
const { readFileSync } = require('node:fs');
const webhook = require('./webhook/index.js');
const timer = require('./timer/index.js');
const ddb = require('@aws-sdk/client-dynamodb');
const { rows } = ddb;
const { secrets, createdSecrets, deletedSecrets, deleteErrors } = require('@aws-sdk/client-secrets-manager');
const ec2 = require('@aws-sdk/client-ec2');

let nowMs = Date.parse('2026-12-01T10:00:00Z');
Date.now = () => nowMs;

const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
const githubCalls = [];
const deletedRunners = [];
const ghState = { repoPrivate: true, jobs: {}, runners: {}, nextRunnerId: 501, jitError: null };

globalThis.fetch = async (url, options = {}) => {
  const { pathname, origin } = new URL(url);
  if (origin !== 'https://api.github.com') throw Error('Unexpected GitHub origin: ' + origin);
  const method = options.method || 'GET';
  const auth = options.headers?.Authorization;
  const body = options.body ? JSON.parse(options.body) : undefined;
  githubCalls.push({ method, pathname, auth, body });
  if (pathname === '/app/installations/70/access_tokens' && method === 'POST' && auth?.startsWith('Bearer ey')) {
    return Response.json({ token: 'repo-42-token', ...extra }, { status: 201 });
  }
  if (pathname === '/repositories/42' && auth === 'Bearer repo-42-token') {
    return Response.json({ id: 42, private: ghState.repoPrivate, full_name: process.env.APP_REPO, ...extra });
  }
  const jobMatch = /^\\/repos\\/([^/]+\\/[^/]+)\\/actions\\/jobs\\/(\\d+)$/.exec(pathname);
  if (jobMatch && jobMatch[1] === process.env.APP_REPO && auth === 'Bearer repo-42-token') {
    const id = Number(jobMatch[2]);
    const spec = ghState.jobs[id] ?? 'queued';
    if (typeof spec === 'number') return Response.json({ message: 'Not Found' }, { status: spec });
    return Response.json({ id, status: spec, head_branch: 'main', ...extra });
  }
  if (pathname === '/repos/' + process.env.APP_REPO + '/actions/runners/generate-jitconfig' &&
      method === 'POST' && auth === 'Bearer repo-42-token') {
    if (ghState.jitError) {
      const { status: code, createRunner, once } = ghState.jitError;
      if (once) ghState.jitError = null;
      if (createRunner) {
        const id = ghState.nextRunnerId++;
        ghState.runners[id] = { id, name: body.name, ...extra };
      }
      return Response.json({ message: 'Runner registration failed' }, { status: code });
    }
    const id = ghState.nextRunnerId++;
    ghState.runners[id] = { id, name: body.name, ...extra };
    return Response.json({
      runner: ghState.runners[id],
      encoded_jit_config: 'jit-secret-' + body.name,
      ...extra,
    }, { status: 201 });
  }
  if (pathname === '/repos/' + process.env.APP_REPO + '/actions/runners' &&
      method === 'GET' && auth === 'Bearer repo-42-token') {
    return Response.json({ runners: Object.values(ghState.runners), ...extra });
  }
  const delMatch = /^\\/repos\\/([^/]+\\/[^/]+)\\/actions\\/runners\\/(\\d+)$/.exec(pathname);
  if (delMatch && delMatch[1] === process.env.APP_REPO && method === 'DELETE' && auth === 'Bearer repo-42-token') {
    const id = Number(delMatch[2]);
    deletedRunners.push(id);
    if (!ghState.runners[id]) return new Response(null, { status: 404 });
    delete ghState.runners[id];
    return new Response(null, { status: 204 });
  }
  throw Error('Unexpected GitHub call: ' + method + ' ' + pathname);
};

(async () => {
  const input = JSON.parse(readFileSync(0, 'utf8'));
  let app = input.app;
  if (!app) {
    const { privateKey } = generateKeyPairSync('rsa', {
      modulusLength: 2048, privateKeyEncoding: { type: 'pkcs8', format: 'pem' },
      publicKeyEncoding: { type: 'spki', format: 'pem' },
    });
    app = { id: 1, slug: 'forge-test', pem: privateKey, webhook_secret: 'runner-app-test-secret' };
  }
  process.env.STORED_APP = JSON.stringify(app);
  const webhookReplies = [];
  const tickReplies = [];
  for (const step of input.steps) {
    if (step.op === 'webhook') {
      const raw = JSON.stringify(step.payload);
      const encoded = Boolean(step.encoded);
      const body = encoded ? Buffer.from(raw, 'utf8').toString('base64') : raw;
      const digest = createHmac('sha256', app.webhook_secret).update(Buffer.from(raw, 'utf8')).digest('hex');
      const sig = step.signature === false ? 'sha256=' + '0'.repeat(64) : 'sha256=' + digest;
      webhookReplies.push(await webhook.handler({
        requestContext: {}, isBase64Encoded: encoded, body,
        headers: { 'X-GitHub-Event': step.event_type || 'workflow_job', 'X-Hub-Signature-256': sig },
      }));
      nowMs += 1000;
    } else if (step.op === 'tick') {
      try {
        tickReplies.push(await timer.handler({}));
      } catch (error) {
        if (!step.expect_error) throw error;
        tickReplies.push({ error: error.message });
      }
      nowMs += 1000;
    } else if (step.op === 'ec2_state') {
      ec2.instances[step.instance_id].State = { Name: step.state };
    } else if (step.op === 'ec2_launch_time') {
      ec2.instances[step.instance_id].LaunchTime = new Date(nowMs + (step.offset_seconds || 0) * 1000);
    } else if (step.op === 'ec2_error') {
      ec2.nextError = step.error || null;
    } else if (step.op === 'ec2_terminate_error') {
      ec2.terminateError = step.error || null;
    } else if (step.op === 'dynamodb_scan_error') {
      ddb.scanError = step.error || null;
    } else if (step.op === 'dynamodb_update_error') {
      ddb.updateError = step.error || null;
    } else if (step.op === 'guest_mark') {
      const payload = structuredClone(step.payload);
      if (step.recorded_now !== undefined && payload.ExpressionAttributeValues) {
        const current = String(Math.floor(nowMs / 1000));
        for (const val of Object.values(payload.ExpressionAttributeValues)) {
          if (val && typeof val === 'object' && val.N === String(step.recorded_now)) {
            val.N = current;
          }
        }
      }
      if (step.instance_id && step.recorded_instance_id && payload.Key?.pk?.S) {
        payload.Key.pk.S = payload.Key.pk.S.replace(step.recorded_instance_id, step.instance_id);
      }
      await new ddb.DynamoDBClient({}).send(new ddb.UpdateItemCommand(payload));
    } else if (step.op === 'mark_machine') {
      const key = `${process.env.MACHINE_ROLE_ID}:${step.instance_id}`;
      const row = rows[key] ?? (rows[key] = { pk: { S: key }, instanceId: { S: step.instance_id } });
      row.markedAt = { N: String(Math.floor(nowMs / 1000)) };
    } else if (step.op === 'delete_row') {
      delete rows[step.pk];
    } else if (step.op === 'secrets_delete_error') {
      if (step.name) deleteErrors[step.secret_id] = { name: step.name, once: Boolean(step.once) };
      else delete deleteErrors[step.secret_id];
    } else if (step.op === 'github_job') {
      ghState.jobs[step.job_id] = step.status;
    } else if (step.op === 'github_repo') {
      ghState.repoPrivate = Boolean(step.private);
    } else if (step.op === 'github_jit_error') {
      ghState.jitError = step.status
        ? { status: step.status, once: Boolean(step.once), createRunner: Boolean(step.createRunner) }
        : null;
    } else if (step.op === 'set_limit') {
      process.env.MACHINE_LIMIT = String(step.limit);
    } else if (step.op === 'advance_time') {
      nowMs += step.seconds * 1000;
    } else {
      throw Error('Unknown step: ' + step.op);
    }
  }
  console.log(JSON.stringify({
    webhookReplies, tickReplies, rows, secrets, createdSecrets, deletedSecrets,
    launches: ec2.launches, instances: ec2.instances, terminatedRequests: ec2.terminatedRequests,
    githubCalls, runners: ghState.runners, deletedRunners,
  }));
})();
"""
    run = subprocess.run([NODE, "-e", driver], cwd=folder, text=True, capture_output=True, timeout=40,
                         input=json.dumps({"app": app, "steps": steps}),
                         env={**os.environ, "REPO_ID": "42", "TABLE_NAME": "forge-runners-42",
                              "MACHINE_LIMIT": str(machine_limit), "LAUNCH_TEMPLATE": "lt-42",
                              "MACHINE_ROLE_ID": "AROAEXAMPLE", "AWS_REGION": "ap-south-1",
                              "RUNNERS_ENABLED": "true", "APP_REPO": APP_REPO,
                              "EXTRA_FIELDS": json.dumps(extra or {})})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def run_launch(folder, webhook_package, timer_package, events, *, app=None, extra=None, ticks=1, machine_limit=2):
    """Run webhook events followed by timer ticks through the packaged handlers."""
    steps = [{"op": "webhook", "payload": event} for event in events] + [{"op": "tick"} for _ in range(ticks)]
    return run_scenario(folder, webhook_package, timer_package, steps,
                        app=app, extra=extra, machine_limit=machine_limit)


def run_guest_userdata(
    folder, user_data, *, secret_name, secret_value, runner_url, runner_sha256,
    retry_once=True, instance_id="i-0001", table_name="forge-runners-42",
    machine_role_id="AROAEXAMPLE", heartbeats=0, fail_secret=False,
    fail_marks_after=None, runner_stays_alive=False, start_time=1796119200,
    expect_returncode=0,
):
    """Execute the emitted UserData shell script with stubbed host commands, virtual clock, and real jq."""
    import sys
    import tarfile

    folder.mkdir(parents=True, exist_ok=True)
    fake_bin = folder / "bin"
    fake_bin.mkdir()
    runner_home = folder / "runner"
    runner_home.mkdir()
    log_path = folder / "commands.jsonl"
    curl_log = folder / "curl.jsonl"
    runner_log = folder / "runner.jsonl"
    state_path = folder / "curl-state.json"
    state_path.write_text(json.dumps({"reads": 0, "sleeps300": 0, "marks": 0}), encoding="utf-8")
    clock_path = folder / "clock.txt"
    clock_path.write_text(str(int(start_time)), encoding="utf-8")
    started_marker = folder / "runner-started"
    done_marker = folder / "runner-done"
    shutdown_marker = folder / "shutdown-now"

    # Build a real runner tarball whose ./run.sh logs its arguments and waits when requested.
    tarball = folder / "fake-runner.tar.gz"
    run_sh = folder / "run.sh"
    run_sh.write_text(
        f'#!{sys.executable}\n'
        f'import json, pathlib, signal, sys, time\n'
        f'def _on_term(_signum, _frame):\n'
        f'    with open({json.dumps(str(runner_log))}, "a", encoding="utf-8") as out:\n'
        f'        out.write(json.dumps(["SIGTERM"]) + "\\n")\n'
        f'    sys.exit(143)\n'
        f'signal.signal(signal.SIGTERM, _on_term)\n'
        f'with open({json.dumps(str(runner_log))}, "a", encoding="utf-8") as out:\n'
        f'    out.write(json.dumps(sys.argv[1:]) + "\\n")\n'
        f'pathlib.Path({json.dumps(str(started_marker))}).write_text("ok", encoding="utf-8")\n'
        f'if {repr(bool(runner_stays_alive))}:\n'
        f'    deadline = time.monotonic() + 35\n'
        f'    while time.monotonic() < deadline:\n'
        f'        time.sleep(0.02)\n'
        f'elif {int(heartbeats)} > 0:\n'
        f'    marker = pathlib.Path({json.dumps(str(done_marker))})\n'
        f'    deadline = time.monotonic() + 35\n'
        f'    while not marker.exists() and time.monotonic() < deadline:\n'
        f'        time.sleep(0.02)\n',
        encoding="utf-8",
    )
    run_sh.chmod(0o755)
    with tarfile.open(tarball, "w:gz") as archive:
        archive.add(run_sh, arcname="run.sh")

    def install(name, script):
        path = fake_bin / name
        path.write_text(script, encoding="utf-8")
        path.chmod(0o755)

    for cmd in ("apt-get", "useradd", "usermod", "chown"):
        install(cmd, f'#!{sys.executable}\nimport json, sys\n'
                     f'with open({json.dumps(str(log_path))}, "a", encoding="utf-8") as out:\n'
                     f'    out.write(json.dumps([{json.dumps(cmd)}, *sys.argv[1:]]) + "\\n")\n')

    install("shutdown", f'''#!{sys.executable}
import fcntl, json, pathlib, sys
with open({json.dumps(str(log_path))}, "a", encoding="utf-8") as out:
    fcntl.flock(out.fileno(), fcntl.LOCK_EX)
    out.write(json.dumps(["shutdown", *sys.argv[1:]]) + "\\n")
    out.flush()
    if "now" in sys.argv[1:]:
        pathlib.Path({json.dumps(str(shutdown_marker))}).write_text("ok", encoding="utf-8")
''')

    install("date", f'''#!/bin/sh
if [ "$#" -eq 1 ] && [ "$1" = "+%s" ]; then
  cat {json.dumps(str(clock_path))}
  printf '\\n'
else
  exec /bin/date "$@"
fi
''')

    install("sleep", f'''#!{sys.executable}
import fcntl, json, pathlib, sys, time
shutdown_now = pathlib.Path({json.dumps(str(shutdown_marker))})
if sys.argv[1:] == ["300"] and ({repr(bool(runner_stays_alive))} or {int(heartbeats)} > 0):
    started = pathlib.Path({json.dumps(str(started_marker))})
    deadline = time.monotonic() + 5
    while not started.exists() and not shutdown_now.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
with open({json.dumps(str(log_path))}, "a", encoding="utf-8") as out:
    fcntl.flock(out.fileno(), fcntl.LOCK_EX)
    if shutdown_now.exists():
        sys.exit(0)
    out.write(json.dumps(["sleep", *sys.argv[1:]]) + "\\n")
    out.flush()
clock_file = pathlib.Path({json.dumps(str(clock_path))})
now = int(clock_file.read_text(encoding="utf-8").strip())
if sys.argv[1:]:
    clock_file.write_text(str(now + int(float(sys.argv[1]))), encoding="utf-8")
if sys.argv[1:] == ["300"] and {int(heartbeats)} > 0 and not {repr(bool(runner_stays_alive))}:
    state_file = pathlib.Path({json.dumps(str(state_path))})
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["sleeps300"] += 1
    state_file.write_text(json.dumps(state), encoding="utf-8")
    if state["sleeps300"] >= {int(heartbeats)}:
        pathlib.Path({json.dumps(str(done_marker))}).write_text("ok", encoding="utf-8")
''')

    install("id", f'#!{sys.executable}\nimport sys\nsys.exit(1)\n')
    install("getent", f'#!/bin/sh\necho "runner:x:1000:1000::{runner_home}:/bin/bash"\n')
    install("sha256sum", f'''#!{sys.executable}
import json, pathlib, sys
line = sys.stdin.read().strip()
with open({json.dumps(str(log_path))}, "a", encoding="utf-8") as out:
    out.write(json.dumps(["sha256sum", line]) + "\\n")
digest, path = line.split(None, 1)
if digest != {json.dumps(runner_sha256)} or not pathlib.Path(path).is_file():
    sys.stderr.write(f"checksum mismatch: {{digest}}\\n")
    sys.exit(1)
''')
    real_jq = shutil.which("jq")
    if real_jq:
        install("jq", f'#!/bin/sh\nexec {json.dumps(real_jq)} "$@"\n')
    else:
        install("jq", f'''#!{sys.executable}
import json, re, sys
args = sys.argv[1:]
if "-cn" in args:
    kv = {{}}
    i = 0
    while i < len(args):
        if args[i] == "--arg":
            kv[args[i + 1]] = args[i + 2]
            i += 3
        else:
            i += 1
    expr = args[-1]
    expr = re.sub(r'(?<=[{{,])\\s*([A-Za-z_][A-Za-z0-9_]*)\\s*:', lambda m: f'"{{m.group(1)}}":', expr)
    expr = re.sub(r'\\$([A-Za-z_][A-Za-z0-9_]*)', lambda m: json.dumps(kv[m.group(1)]), expr)
    print(json.dumps(json.loads(expr), separators=(",", ":")))
else:
    data = json.loads(sys.stdin.read() or "{{}}")
    field = args[-1].lstrip(".").split()[0]
    val = data.get(field, "")
    print("" if val is None else val)
''')
    install("su", f'''#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open({json.dumps(str(log_path))}, "a", encoding="utf-8") as out:
    out.write(json.dumps(["su", *args]) + "\\n")
cmd = args[args.index("-c") + 1]
os.execvp("bash", ["bash", "-c", cmd])
''')
    expected_pk = f"{machine_role_id}:{instance_id}"
    install("curl", f'''#!{sys.executable}
import json, pathlib, shutil, sys
args = sys.argv[1:]
stdin_text = sys.stdin.read() if "-K" in args else ""
headers = {{}}
i = 0
output = None
data = None
sigv4 = None
url = None
while i < len(args):
    a = args[i]
    if a == "-H":
        k, v = args[i + 1].split(":", 1)
        headers[k.strip().lower()] = v.strip()
        i += 2
    elif a == "-o":
        output = args[i + 1]
        i += 2
    elif a == "-d":
        data = args[i + 1]
        i += 2
    elif a == "--aws-sigv4":
        sigv4 = args[i + 1]
        i += 2
    elif a in ("-X", "-K", "--connect-timeout", "--max-time"):
        i += 2
    elif a.startswith("-"):
        i += 1
    else:
        url = a
        i += 1
with open({json.dumps(str(curl_log))}, "a", encoding="utf-8") as out:
    out.write(json.dumps({{"url": url, "headers": headers, "sigv4": sigv4, "data": data, "stdin": stdin_text}}) + "\\n")
if url == "http://169.254.169.254/latest/api/token":
    print("imds-token-1")
elif url == "http://169.254.169.254/latest/meta-data/instance-id":
    assert headers.get("x-aws-ec2-metadata-token") == "imds-token-1"
    print({json.dumps(instance_id)})
elif url == "http://169.254.169.254/latest/meta-data/iam/security-credentials/":
    assert headers.get("x-aws-ec2-metadata-token") == "imds-token-1"
    print("forge-runners-42-machine")
elif url == "http://169.254.169.254/latest/meta-data/iam/security-credentials/forge-runners-42-machine":
    assert headers.get("x-aws-ec2-metadata-token") == "imds-token-1"
    print(json.dumps({{"AccessKeyId": "ASIAFAKE", "SecretAccessKey": "secretkey", "Token": "sess-tok"}}))
elif url == {json.dumps(runner_url)}:
    shutil.copyfile({json.dumps(str(tarball))}, output)
elif url == "https://secretsmanager.ap-south-1.amazonaws.com/":
    assert sigv4 == "aws:amz:ap-south-1:secretsmanager", sigv4
    assert headers.get("x-amz-security-token") == "sess-tok"
    assert 'user = "ASIAFAKE:secretkey"' in stdin_text
    payload = json.loads(data)
    target = headers.get("x-amz-target")
    if target == "secretsmanager.GetSecretValue":
        state_file = pathlib.Path({json.dumps(str(state_path))})
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["reads"] += 1
        state_file.write_text(json.dumps(state), encoding="utf-8")
        if {repr(bool(fail_secret))}:
            sys.exit(22)
        if {repr(bool(retry_once))} and state["reads"] == 1:
            sys.exit(22)
        if payload.get("SecretId") != {json.dumps(secret_name)}:
            sys.exit(22)
        print(json.dumps({{"SecretString": {json.dumps(secret_value)}}}))
    elif target == "secretsmanager.DeleteSecret":
        assert payload == {{"SecretId": {json.dumps(secret_name)}, "ForceDeleteWithoutRecovery": True}}, payload
        print("{{}}")
    else:
        sys.exit(1)
elif url == "https://dynamodb.ap-south-1.amazonaws.com/":
    assert sigv4 == "aws:amz:ap-south-1:dynamodb", sigv4
    assert headers.get("x-amz-security-token") == "sess-tok"
    assert 'user = "ASIAFAKE:secretkey"' in stdin_text
    assert headers.get("x-amz-target") == "DynamoDB_20120810.UpdateItem"
    payload = json.loads(data)
    assert payload["TableName"] == {json.dumps(table_name)}, payload
    assert payload["Key"] == {{"pk": {{"S": {json.dumps(expected_pk)}}}}}, payload
    state_file = pathlib.Path({json.dumps(str(state_path))})
    state = json.loads(state_file.read_text(encoding="utf-8"))
    state["marks"] += 1
    state_file.write_text(json.dumps(state), encoding="utf-8")
    limit = {repr(fail_marks_after)}
    if limit is not None and state["marks"] > limit:
        sys.exit(22)
    print("{{}}")
else:
    sys.exit(1)
''')

    script_path = folder / "userdata.sh"
    script_path.write_text(user_data, encoding="utf-8")
    run = subprocess.run(["bash", str(script_path)], cwd=folder, text=True, capture_output=True, timeout=60,
                         env={"PATH": f"{fake_bin}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(folder)})
    if expect_returncode == "nonzero":
        assert run.returncode != 0, run.stdout + run.stderr
    else:
        assert run.returncode == expect_returncode, run.stdout + run.stderr
    read_lines = lambda p: [json.loads(line) for line in p.read_text("utf-8").splitlines() if line.strip()] if p.exists() else []
    return {
        "returncode": run.returncode,
        "commands": read_lines(log_path),
        "curl": read_lines(curl_log),
        "runner": read_lines(runner_log),
        "clock": int(clock_path.read_text(encoding="utf-8").strip()),
    }
