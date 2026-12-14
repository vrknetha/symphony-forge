#!/usr/bin/env bash
set -euo pipefail

RUNNER_VERSION="${RUNNER_VERSION:-2.339.0}"
RUNNER_SHA256="${RUNNER_SHA256:-f0838d46be1acab720e7d01fdb60ff7b3b5b6c763c3de9d045aadfcbbb4a1599}"

BOOT_START="$(date +%s)"
HEARTBEAT_PID=""
cleanup() {
  if [ -n "${HEARTBEAT_PID}" ]; then
    kill "${HEARTBEAT_PID}" 2>/dev/null || true
    wait "${HEARTBEAT_PID}" 2>/dev/null || true
  fi
  shutdown -P now || true
}
trap cleanup EXIT

# Arm the 175-minute lifetime cap before package install, and cap boot to 15 minutes.
shutdown -P +175 || true
shutdown -P +15 || true

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq docker.io docker-compose-v2 git curl jq ca-certificates
id -u runner >/dev/null 2>&1 || useradd -m -s /bin/bash runner
usermod -aG docker runner || true

RUNNER_HOME="$(getent passwd runner | cut -d: -f6)"
RUNNER_DIR="${RUNNER_HOME}/actions-runner"
mkdir -p "${RUNNER_DIR}"
TARBALL="${RUNNER_DIR}/actions-runner.tar.gz"
curl -fsSL --connect-timeout 15 --max-time 120 -o "${TARBALL}" \
  "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-x64-${RUNNER_VERSION}.tar.gz"
echo "${RUNNER_SHA256}  ${TARBALL}" | sha256sum -c -
tar -xzf "${TARBALL}" -C "${RUNNER_DIR}"
rm -f "${TARBALL}"
chown -R runner:runner "${RUNNER_DIR}"

load_imds() {
  IMDS_TOKEN="$(curl -fsS --connect-timeout 5 --max-time 15 -X PUT "http://169.254.169.254/latest/api/token" \
    -H "X-aws-ec2-metadata-token-ttl-seconds: 21600")" || return 1
  INSTANCE_ID="$(curl -fsS --connect-timeout 5 --max-time 15 -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" \
    "http://169.254.169.254/latest/meta-data/instance-id")" || return 1
  ROLE_NAME="$(curl -fsS --connect-timeout 5 --max-time 15 -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" \
    "http://169.254.169.254/latest/meta-data/iam/security-credentials/")" || return 1
  CREDS="$(curl -fsS --connect-timeout 5 --max-time 15 -H "X-aws-ec2-metadata-token: ${IMDS_TOKEN}" \
    "http://169.254.169.254/latest/meta-data/iam/security-credentials/${ROLE_NAME}")" || return 1
  AWS_KEY="$(printf '%s' "${CREDS}" | jq -r '.AccessKeyId // empty')" || return 1
  AWS_SECRET="$(printf '%s' "${CREDS}" | jq -r '.SecretAccessKey // empty')" || return 1
  AWS_TOKEN="$(printf '%s' "${CREDS}" | jq -r '.Token // empty')" || return 1
  [ -n "${INSTANCE_ID}" ] && [ -n "${AWS_KEY}" ] && [ -n "${AWS_SECRET}" ] && [ -n "${AWS_TOKEN}" ]
}

SECRETS_URL="https://secretsmanager.${AWS_REGION}.amazonaws.com/"
DYNAMO_URL="https://dynamodb.${AWS_REGION}.amazonaws.com/"

AWS_KEY=""
AWS_SECRET=""
AWS_TOKEN=""
INSTANCE_ID=""
JIT_CONFIG=""
for _ in $(seq 1 24); do
  if [ -n "${AWS_KEY}" ] || load_imds 2>/dev/null; then
    REPLY="$(printf 'user = "%s:%s"\n' "${AWS_KEY}" "${AWS_SECRET}" | \
      curl -fsS --connect-timeout 10 --max-time 30 --aws-sigv4 "aws:amz:${AWS_REGION}:secretsmanager" -K - \
        -H "X-Amz-Target: secretsmanager.GetSecretValue" \
        -H "Content-Type: application/x-amz-json-1.1" \
        -H "x-amz-security-token: ${AWS_TOKEN}" \
        -d "$(jq -cn --arg id "${FORGE_SECRET_NAME}" '{SecretId:$id}')" \
        "${SECRETS_URL}" || true)"
    JIT_CONFIG="$(printf '%s' "${REPLY}" | jq -r '.SecretString // empty' 2>/dev/null || true)"
    if [ -n "${JIT_CONFIG}" ]; then break; fi
  fi
  sleep 5
done
[ -n "${JIT_CONFIG}" ] || exit 1

MACHINE_KEY="${FORGE_MACHINE_ROLE_ID}:${INSTANCE_ID}"
mark_alive() {
  NOW="$(date +%s)"
  PAYLOAD="$(jq -cn --arg table "${FORGE_TABLE_NAME}" --arg pk "${MACHINE_KEY}" --arg now "${NOW}" \
    '{TableName:$table,Key:{pk:{S:$pk}},ConditionExpression:"attribute_exists(pk)",UpdateExpression:"SET markedAt = :now",ExpressionAttributeValues:{":now":{N:$now}}}')"
  printf 'user = "%s:%s"\n' "${AWS_KEY}" "${AWS_SECRET}" | \
    curl -fsS --connect-timeout 10 --max-time 30 --aws-sigv4 "aws:amz:${AWS_REGION}:dynamodb" -K - \
      -H "X-Amz-Target: DynamoDB_20120810.UpdateItem" \
      -H "Content-Type: application/x-amz-json-1.0" \
      -H "x-amz-security-token: ${AWS_TOKEN}" \
      -d "${PAYLOAD}" \
      "${DYNAMO_URL}" >/dev/null
}

cd "${RUNNER_DIR}"
printf '%s' "${JIT_CONFIG}" | su -s /bin/bash runner -c 'exec ./run.sh --jitconfig "$(cat)"' &
RUNNER_PID=$!

# Replace the 15-minute boot-abort timer with the remaining lifetime cap up to 175 minutes.
ELAPSED_MIN=$(( ($(date +%s) - BOOT_START) / 60 ))
REMAINING_MIN=$(( 175 - ELAPSED_MIN ))
if [ "${REMAINING_MIN}" -lt 1 ]; then REMAINING_MIN=1; fi
shutdown -P "+${REMAINING_MIN}" || true

printf 'user = "%s:%s"\n' "${AWS_KEY}" "${AWS_SECRET}" | \
  curl -fsS --connect-timeout 10 --max-time 30 --aws-sigv4 "aws:amz:${AWS_REGION}:secretsmanager" -K - \
    -H "X-Amz-Target: secretsmanager.DeleteSecret" \
    -H "Content-Type: application/x-amz-json-1.1" \
    -H "x-amz-security-token: ${AWS_TOKEN}" \
    -d "$(jq -cn --arg id "${FORGE_SECRET_NAME}" '{SecretId:$id,ForceDeleteWithoutRecovery:true}')" \
    "${SECRETS_URL}" >/dev/null || true

mark_alive || true
(
  while kill -0 "${RUNNER_PID}" 2>/dev/null; do
    sleep 300
    kill -0 "${RUNNER_PID}" 2>/dev/null || break
    load_imds || true
    mark_alive || true
  done
) &
HEARTBEAT_PID=$!

wait "${RUNNER_PID}"
