import { verifyInstallation } from './github_app.mjs';

export async function handler(event) {
  if ('requestContext' in event) {
    return { statusCode: 503, body: 'AWS runners are not ready yet.' };
  }
  if (event.action !== 'verify-installation') return { error: 'Unknown AWS runner command.' };
  const { SecretsManagerClient, GetSecretValueCommand } = await import('@aws-sdk/client-secrets-manager');
  const id = Number(process.env.REPO_ID);
  const found = await new SecretsManagerClient({}).send(new GetSecretValueCommand({
    SecretId: `forge-runners-${id}-app`,
  }));
  const app = JSON.parse(found.SecretString);
  return verifyInstallation(app, id);
}
