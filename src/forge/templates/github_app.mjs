import { createHash, randomBytes, sign } from 'node:crypto';
import { createServer } from 'node:http';
import { pathToFileURL } from 'node:url';

const api = 'https://api.github.com';
const permissions = { administration: 'write', actions: 'read' };

async function github(path, token, data, method = data === undefined ? 'GET' : 'POST') {
  const url = new URL(path, api);
  if (url.origin !== api) throw Error('GitHub sent an invalid pagination link.');
  const response = await fetch(url, {
    method,
    headers: {
      Accept: 'application/vnd.github+json',
      ...(data === undefined ? {} : { 'Content-Type': 'application/json' }),
      'X-GitHub-Api-Version': '2022-11-28',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: data === undefined ? undefined : JSON.stringify(data),
    redirect: 'error',
    signal: AbortSignal.timeout(15000),
  });
  if (!response.ok) throw Object.assign(Error(`GitHub returned HTTP ${response.status}.`), { status: response.status });
  const body = response.status === 204 ? null : await response.json();
  return [body, response.headers.get('link')];
}

async function pages(path, token, key) {
  const results = [];
  while (path) {
    const [body, link] = await github(path, token);
    results.push(...(key ? body[key] : body));
    path = link?.match(/<([^>]+)>; rel="next"/)?.[1];
  }
  return results;
}

function appToken(app) {
  const now = Math.floor(Date.now() / 1000);
  const encode = (value) => Buffer.from(JSON.stringify(value)).toString('base64url');
  const jwt = `${encode({ alg: 'RS256', typ: 'JWT' })}.${encode({ iss: String(app.id), iat: now - 60, exp: now + 540 })}`;
  return `${jwt}.${sign('RSA-SHA256', Buffer.from(jwt), app.pem).toString('base64url')}`;
}

export async function installationToken(app, installationId, repoId) {
  const [body] = await github(`/app/installations/${installationId}/access_tokens`, appToken(app),
    repoId === undefined ? {} : { repository_ids: [Number(repoId)], permissions });
  return body.token;
}

export async function readRepo(repoId, token) {
  const [repo] = await github(`/repositories/${Number(repoId)}`, token);
  if (repo?.id !== Number(repoId) || typeof repo.full_name !== 'string' ||
      !/^[\w.-]+\/[\w.-]+$/.test(repo.full_name)) {
    throw Error('GitHub returned an unexpected repository.');
  }
  return { id: repo.id, private: repo.private === true, fullName: repo.full_name };
}

export async function readJob(fullName, jobId, token) {
  const [job] = await github(`/repos/${fullName}/actions/jobs/${Number(jobId)}`, token);
  return { id: job?.id, status: job?.status, branch: job?.head_branch };
}

export async function generateJitConfig(fullName, token, { name, label = 'forge-aws', runnerGroupId = 1 }) {
  const [body] = await github(`/repos/${fullName}/actions/runners/generate-jitconfig`, token, {
    name, runner_group_id: runnerGroupId, labels: [label],
  });
  if (!Number.isSafeInteger(body?.runner?.id) || body.runner.id <= 0 ||
      typeof body?.encoded_jit_config !== 'string' || !body.encoded_jit_config) {
    throw Error('GitHub did not return a one-job runner configuration.');
  }
  return { runnerId: body.runner.id, encodedJitConfig: body.encoded_jit_config };
}

export async function deleteRunner(fullName, runnerId, token) {
  try {
    await github(`/repos/${fullName}/actions/runners/${Number(runnerId)}`, token, undefined, 'DELETE');
  } catch (error) {
    if (error.status !== 404) throw error;
  }
}

export async function deleteRunnerByName(fullName, name, token) {
  const runners = await pages(`/repos/${fullName}/actions/runners?per_page=100`, token, 'runners');
  for (const runner of runners) {
    if (runner?.name === name && Number.isSafeInteger(runner.id) && runner.id > 0) {
      await deleteRunner(fullName, runner.id, token);
    }
  }
}

export async function verifyInstallation(app, repoId) {
  const installs = await pages('/app/installations?per_page=100', appToken(app));
  if (!installs.length) return { pending: true };
  if (installs.length !== 1) {
    return { error: 'Remove the other installations and install the App on this repo only.' };
  }
  const [installation] = installs;
  if (installation.repository_selection !== 'selected') {
    return { error: 'Choose Only select repositories in GitHub and select this repo.' };
  }
  const granted = installation.permissions ?? {};
  if (installation.suspended_at || Object.entries(permissions).some(([key, value]) => granted[key] !== value) ||
      Object.entries(granted).some(([key, value]) => key === 'metadata' ? value !== 'read' : permissions[key] !== value)) {
    return { error: 'Give the App Administration write and Actions read in GitHub and approve those permissions.' };
  }
  const token = await installationToken(app, installation.id);
  const repositories = await pages('/installation/repositories?per_page=100', token, 'repositories');
  if (repositories.length !== 1 || repositories[0].id !== repoId ||
      !/^[\w.-]+\/[\w.-]+$/.test(repositories[0].full_name)) {
    return { error: 'Install the App on this repo only and remove its other installations.' };
  }
  const [repository] = await github(`/repos/${repositories[0].full_name}`, token);
  if (repository.id !== repoId || repository.private !== true || typeof repository.full_name !== 'string') {
    return { error: 'The App must have access to this private repo.' };
  }
  return { verified: true, repository: repository.full_name };
}

async function register(slug, ownerType, webhook) {
  if (!/^[\w.-]+\/[\w.-]+$/.test(slug) || !['User', 'Organization'].includes(ownerType)) {
    throw Error('GitHub did not identify the repo owner.');
  }
  const state = randomBytes(32).toString('hex');
  const owner = slug.split('/')[0];
  const settings = ownerType === 'Organization' ? `/organizations/${owner}/settings` : '/settings';
  const repoName = slug.replace('/', '-');
  let name = `Forge runners for ${repoName}`;
  if (name.length > 34) {
    // GitHub requires globally unique App names, including names shortened to fit its limit.
    const suffix = '-' + createHash('sha256').update(slug.toLowerCase()).digest('hex').slice(0, 8);
    name = `Forge ${repoName}`.slice(0, 34 - suffix.length) + suffix;
  }
  const escape = (value) => value.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;');
  let base;
  let server;
  let consumed = false;
  const code = await new Promise((resolve, reject) => {
    const finish = (error, value) => {
      clearTimeout(timeout);
      server.close();
      server.closeAllConnections();
      if (error) reject(error);
      else resolve(value);
    };
    const timeout = setTimeout(() => finish(Error('GitHub App setup timed out.')), 600000);
    server = createServer((req, res) => {
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.setHeader('Cache-Control', 'no-store');
      res.setHeader('Referrer-Policy', 'no-referrer');
      if (!base || req.method !== 'GET' || req.headers.host !== base.host) {
        res.writeHead(400).end('Open the address that Forge printed.');
        return;
      }
      const url = new URL(`http://${base.host}${req.url.startsWith('/') ? req.url : '/invalid'}`);
      if (url.pathname === '/') {
        const manifest = JSON.stringify({
          name,
          url: `https://github.com/${slug}`, hook_attributes: { url: webhook, active: true },
          redirect_url: new URL('/callback', base).href, public: false,
          default_events: ['workflow_job'], default_permissions: permissions,
        });
        res.end(`<!doctype html><html lang="en"><meta charset="utf-8"><title>Set up the GitHub App</title>
<p>Continue on GitHub to approve the App.</p>
<form action="https://github.com${settings}/apps/new?state=${state}" method="post">
<input type="hidden" name="manifest" value="${escape(manifest)}">
<button>Continue to GitHub</button></form><script>document.forms[0].submit()</script></html>`);
        return;
      }
      const value = url.searchParams.get('code');
      if (consumed || url.pathname !== '/callback' || url.searchParams.get('state') !== state || !value) {
        res.writeHead(400).end('This setup link is invalid. Return to the address that Forge printed.');
        return;
      }
      // Stop accepting callbacks as soon as the first valid one arrives.
      consumed = true;
      res.end('Return to Forge to finish installing the App.', () => finish(null, value));
    });
    server.once('error', finish);
    server.listen(0, '127.0.0.1', () => {
      base = new URL(`http://127.0.0.1:${server.address().port}/`);
      console.error(`Open ${base.href} to create the GitHub App for ${slug}.`);
    });
  });
  const [{ id, slug: appSlug, pem, webhook_secret }] =
    await github(`/app-manifests/${encodeURIComponent(code)}/conversions`, undefined, {});
  if (!Number.isSafeInteger(id) || !/^[\w-]+$/.test(appSlug) || !pem || !webhook_secret) {
    throw Error('GitHub did not return the App credentials.');
  }
  process.stdout.write(JSON.stringify({ id, slug: appSlug, pem, webhook_secret }));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    await register(...process.argv.slice(2));
  } catch {
    console.error('Forge could not register the GitHub App. Check the App settings on GitHub and run setup again.');
    process.exitCode = 1;
  }
}
