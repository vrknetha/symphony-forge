import { admit } from './admit.mjs';

export async function handler() {
  if (process.env.RUNNERS_ENABLED !== 'true') return { started: 0 };
  const started = await admit({
    repoId: Number(process.env.REPO_ID),
    tableName: process.env.TABLE_NAME,
    machineLimit: Number(process.env.MACHINE_LIMIT || 2),
    launchTemplate: process.env.LAUNCH_TEMPLATE,
    machineRoleId: process.env.MACHINE_ROLE_ID,
    region: process.env.AWS_REGION || process.env.AWS_DEFAULT_REGION || '',
  });
  return { started };
}
