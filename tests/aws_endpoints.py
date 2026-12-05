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
