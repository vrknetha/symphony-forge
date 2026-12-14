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


def run_launch(folder, webhook_package, timer_package, events, *, app=None, extra=None, ticks=1, machine_limit=2):
    """Run packaged webhook and timer zips against shared fake AWS SDKs and GitHub endpoints."""
    for name, package in (("webhook", webhook_package), ("timer", timer_package)):
        target = folder / name
        target.mkdir(parents=True)
        with zipfile.ZipFile(package) as packed:
            packed.extractall(target)

    for service, source in {
        "secrets-manager": """
exports.GetSecretValueCommand = class { constructor(input) { this.input = input; } };
exports.CreateSecretCommand = class { constructor(input) { this.input = input; } };
exports.secrets = {};
exports.SecretsManagerClient = class {
  async send(cmd) {
    const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
    if (cmd instanceof exports.GetSecretValueCommand) {
      if (cmd.input.SecretId !== 'forge-runners-42-app') throw Error('Wrong App secret: ' + cmd.input.SecretId);
      return { SecretString: process.env.STORED_APP, ...extra };
    }
    if (cmd instanceof exports.CreateSecretCommand) {
      if (exports.secrets[cmd.input.Name]) throw Object.assign(Error(), { name: 'ResourceExistsException' });
      exports.secrets[cmd.input.Name] = { SecretString: cmd.input.SecretString, Tags: cmd.input.Tags ?? [] };
      return { ARN: 'arn:aws:secretsmanager:ap-south-1:123456789012:secret:' + cmd.input.Name,
               Name: cmd.input.Name, ...extra };
    }
    throw Error('Unexpected SecretsManager command');
  }
};
""",
        "dynamodb": r"""
exports.PutItemCommand = class { constructor(input) { this.input = input; } };
exports.ScanCommand = class { constructor(input) { this.input = input; } };
exports.TransactWriteItemsCommand = class { constructor(input) { this.input = input; } };
exports.rows = {};
function checkCondition(row, cond, names, values) {
  if (!cond) return true;
  return cond.split(' OR ').some(part => {
    if (part === 'attribute_not_exists(pk)') return !row;
    const match = /^(#\w+) IN \((.*)\)$/.exec(part);
    if (!match) throw Error('Unexpected condition: ' + part);
    return match[2].split(', ').some(value => row?.[names[match[1]]]?.S === values[value].S);
  });
}
function applyUpdate(row, expr, names = {}, values = {}) {
  if (!expr.startsWith('SET ')) throw Error('Unexpected update: ' + expr);
  for (const part of expr.slice(4).split(',')) {
    const [lhs, rhs] = part.trim().split('=').map(s => s.trim());
    row[names[lhs] ?? lhs] = values[rhs];
  }
}
exports.DynamoDBClient = class {
  async send(cmd) {
    const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
    if (cmd instanceof exports.ScanCommand) {
      if (cmd.input.TableName !== 'forge-runners-42') throw Error('Wrong table');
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
          const row = exports.rows[entry.Update.Key.pk.S];
          if (!row) throw Error('Missing row for update: ' + entry.Update.Key.pk.S);
          applyUpdate(row, entry.Update.UpdateExpression,
                      entry.Update.ExpressionAttributeNames, entry.Update.ExpressionAttributeValues);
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
exports.launches = [];
exports.byToken = {};
exports.EC2Client = class {
  async send(cmd) {
    const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
    if (cmd instanceof exports.RunInstancesCommand) {
      exports.launches.push(structuredClone(cmd.input));
      if (!exports.byToken[cmd.input.ClientToken]) {
        const id = 'i-' + String(Object.keys(exports.byToken).length + 1).padStart(4, '0');
        exports.byToken[cmd.input.ClientToken] = {
          InstanceId: id, LaunchTime: new Date('2026-12-01T10:00:00Z'), ...extra,
        };
      }
      return { Instances: [exports.byToken[cmd.input.ClientToken]], ...extra };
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
const { rows } = require('@aws-sdk/client-dynamodb');
const { secrets } = require('@aws-sdk/client-secrets-manager');
const { launches } = require('@aws-sdk/client-ec2');

const extra = JSON.parse(process.env.EXTRA_FIELDS || '{}');
const githubCalls = [];
globalThis.fetch = async (url, options = {}) => {
  const { pathname, origin } = new URL(url);
  if (origin !== 'https://api.github.com') throw Error('Unexpected GitHub origin: ' + origin);
  const auth = options.headers?.Authorization;
  const body = options.body ? JSON.parse(options.body) : undefined;
  githubCalls.push({ method: options.method || 'GET', pathname, auth, body });
  if (pathname === '/app/installations/70/access_tokens' && options.method === 'POST' && auth?.startsWith('Bearer ey')) {
    return Response.json({ token: 'repo-42-token', ...extra }, { status: 201 });
  }
  if (pathname === '/repositories/42' && auth === 'Bearer repo-42-token') {
    return Response.json({ id: 42, private: true, full_name: process.env.APP_REPO, ...extra });
  }
  const jobMatch = /^\\/repos\\/([^/]+\\/[^/]+)\\/actions\\/jobs\\/(\\d+)$/.exec(pathname);
  if (jobMatch && jobMatch[1] === process.env.APP_REPO && auth === 'Bearer repo-42-token') {
    return Response.json({ id: Number(jobMatch[2]), status: 'queued', head_branch: 'main', ...extra });
  }
  if (pathname === '/repos/' + process.env.APP_REPO + '/actions/runners/generate-jitconfig' &&
      options.method === 'POST' && auth === 'Bearer repo-42-token') {
    return Response.json({
      runner: { id: 501, name: body.name, ...extra },
      encoded_jit_config: 'jit-config-secret-payload',
      ...extra,
    }, { status: 201 });
  }
  throw Error('Unexpected GitHub call: ' + options.method + ' ' + pathname);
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
  for (const raw of input.events) {
    const body = JSON.stringify(raw);
    const sig = 'sha256=' + createHmac('sha256', app.webhook_secret).update(body).digest('hex');
    webhookReplies.push(await webhook.handler({
      requestContext: {}, isBase64Encoded: false, body,
      headers: { 'X-GitHub-Event': 'workflow_job', 'X-Hub-Signature-256': sig },
    }));
  }
  const tickReplies = [];
  for (let i = 0; i < input.ticks; i += 1) {
    tickReplies.push(await timer.handler({}));
  }
  console.log(JSON.stringify({ webhookReplies, tickReplies, rows, secrets, launches, githubCalls }));
})();
"""
    run = subprocess.run([NODE, "-e", driver], cwd=folder, text=True, capture_output=True, timeout=40,
                         input=json.dumps({"app": app, "events": events, "ticks": ticks}),
                         env={**os.environ, "REPO_ID": "42", "TABLE_NAME": "forge-runners-42",
                              "MACHINE_LIMIT": str(machine_limit), "LAUNCH_TEMPLATE": "lt-42",
                              "MACHINE_ROLE_ID": "AROAEXAMPLE", "AWS_REGION": "ap-south-1",
                              "RUNNERS_ENABLED": "true", "APP_REPO": APP_REPO,
                              "EXTRA_FIELDS": json.dumps(extra or {})})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)
