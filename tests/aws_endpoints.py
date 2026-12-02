"""Node fixtures for the GitHub responses at the packaged Lambda boundary."""
import shutil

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
