STORY = "FORGE-PROTO-1"

import http.client
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import pytest

pytestmark = pytest.mark.platform


def _client(repo, gh, tmp_path):
    client = tmp_path / "client"
    remote = tmp_path / "client.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    result = repo.forge("init", "--actions", "yes", cwd=client)
    assert result.returncode == 0, result.stderr
    return client


def _docker(*args, check=True):
    result = subprocess.run(["docker", *args], text=True, capture_output=True, timeout=180)
    if check and result.returncode:
        pytest.fail(f"docker {' '.join(args[:2])} failed:\n{result.stdout}\n{result.stderr}")
    return result


# Every container and network this test makes carries LABEL=<run start time>, so a run killed
# before its finally block can be swept by a later run.
LABEL = "forge-proto-test"


def _remove_stale_leftovers(max_age=3600):
    cutoff = time.time() - max_age
    fmt = "{{.ID}} {{.Label \"" + LABEL + "\"}}"
    for listing, remove in ((["container", "ls", "-a"], ["rm", "-f"]), (["network", "ls"], ["network", "rm"])):
        for line in _docker(*listing, "--filter", "label=" + LABEL, "--format", fmt).stdout.splitlines():
            ident, started = line.split()
            if float(started) < cutoff:
                _docker(*remove, ident, check=False)


# Windows runners' Docker runs Windows containers; the image, script and networks here are Linux.
LINUX_CONTAINERS = pytest.mark.skipif(
    os.environ.get("FORGE_CONTAINERS") != "1" or sys.platform == "win32",
    reason="Needs FORGE_CONTAINERS=1 and Docker's Linux containers")


@LINUX_CONTAINERS
@pytest.mark.skipif(os.environ.get("GITHUB_ACTIONS") == "true",
                    reason="Runs on the laptop and in local full runs")
# ponytail: builds and starts containers; under a full parallel run it needs more than the 150 s default.
@pytest.mark.timeout(600)
def test_10_new_client_deploys_only_after_migration(repo, gh, tmp_path, monkeypatch):
    if not shutil.which("docker"):
        pytest.skip("Docker daemon is required for the deployment lifecycle test")
    host = subprocess.run(["docker", "context", "inspect", "--format",
                           "{{.Endpoints.docker.Host}}"], text=True, capture_output=True, check=True).stdout.strip()
    docker_config = tmp_path / "docker-config"
    docker_config.mkdir()
    (docker_config / "config.json").write_text("{}")
    monkeypatch.setenv("DOCKER_CONFIG", str(docker_config))
    monkeypatch.setenv("DOCKER_HOST", host)
    if _docker("info", check=False).returncode:
        pytest.skip("Docker daemon is required for the deployment lifecycle test")
    _remove_stale_leftovers()
    label = f"{LABEL}={time.time():.0f}"
    client = _client(repo, gh, tmp_path)
    assert (client / "Dockerfile").is_file()
    assert (client / ".dockerignore").is_file()
    assert len(list(client.rglob("Dockerfile"))) == 1
    assert {"Dockerfile", ".dockerignore"} <= set(repo.git("ls-files", cwd=client).splitlines())
    (client / ".env").write_text("DATABASE_URL=private-local-secret\n")
    (client / ".npmrc").write_text("# private-token-marker\n")
    (client / "apps" / "api").mkdir(parents=True)
    (client / "apps" / "api" / "private.pem").write_text("private-key-marker\n")
    (client / "secrets").mkdir()
    (client / "secrets" / "token.txt").write_text("local-token-marker\n")
    (client / ".nx").mkdir()
    (client / ".nx" / "local-cache.txt").write_text("host-build-cache-marker\n")
    (client / "apps" / "web").mkdir()
    (client / "prisma" / "migrations" / "20260928000000_init").mkdir(parents=True)
    # This fake app proves the root-script, migration, and image-exclusion contract.
    # test_starter_tree owns the real Nx, API, and browser proof.
    (client / "package.json").write_text(json.dumps({
        "private": True,
        "scripts": {"build": "node build.js", "start:prod": "node apps/api/server.js"},
        "devDependencies": {"prisma": "7.10.1"}}))
    (client / "build.js").write_text(
        "const fs=require('fs');"
        "fs.mkdirSync('apps/web/dist',{recursive:true});"
        "fs.mkdirSync('apps/api/dist',{recursive:true});"
        "fs.writeFileSync('apps/web/dist/index.html','<h1>Prototype ready</h1>');\n")
    (client / "prisma.config.ts").write_text(
        "import { defineConfig, env } from 'prisma/config';\n"
        "export default defineConfig({schema:'prisma/schema.prisma',"
        "migrations:{path:'prisma/migrations'},datasource:{url:env('DATABASE_URL')}});\n")
    (client / "apps" / "api" / "server.js").write_text(
        "const http=require('http'),fs=require('fs');"
        "http.createServer((req,res)=>{if(req.url==='/health'){res.end('ok');return;}"
        "res.setHeader('content-type','text/html');"
        "res.end(fs.readFileSync(require('path').join(__dirname,'../web/dist/index.html')));})"
        ".listen(process.env.PORT||3000,'0.0.0.0');\n")
    (client / "prisma" / "schema.prisma").write_text(
        'datasource db {\n  provider = "postgresql"\n}\n'
        'generator client {\n  provider = "prisma-client-js"\n}\n'
        'model Ready {\n  id Int @id\n}\n')
    (client / "prisma" / "migrations" / "migration_lock.toml").write_text(
        'provider = "postgresql"\n')
    (client / "prisma" / "migrations" / "20260928000000_init" / "migration.sql").write_text(
        'SELECT pg_advisory_lock(445566);\n'
        'CREATE TABLE "Ready" ("id" INTEGER NOT NULL PRIMARY KEY);\n')
    subprocess.run(["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit"],
                   cwd=client, capture_output=True, text=True, check=True, timeout=180)
    tag = "forge-proto-test-" + uuid.uuid4().hex[:12]
    network = tag + "-net"
    database = tag + "-db"
    success = tag + "-ok"
    failure = tag + "-fail"
    holder = None
    try:
        _docker("network", "create", "--label", label, network)
        _docker("run", "-d", "--label", label, "--name", database, "--network", network,
                "-e", "POSTGRES_PASSWORD=test", "-e", "POSTGRES_DB=prototype", "postgres:16-alpine")
        for _ in range(120):
            if _docker("exec", database, "pg_isready", "-U", "postgres", check=False).returncode == 0:
                break
        else:
            pytest.fail("Postgres did not become ready")
        _docker("build", "-t", tag, str(client))
        _docker("run", "--rm", "--label", label, "--entrypoint", "sh", tag, "-c",
                "test ! -e /app/.env && test ! -e /app/.npmrc && "
                "test ! -e /app/apps/api/private.pem && "
                "test ! -e /app/.nx && "
                "test ! -e /app/secrets/token.txt && test ! -e /app/.git")
        holder = subprocess.Popen(
            ["docker", "exec", "-i", database, "psql", "-X", "-Atq", "-U", "postgres", "-d", "prototype"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        holder.stdin.write("SELECT 'held' FROM pg_advisory_lock(445566);\n")
        holder.stdin.flush()
        assert holder.stdout.readline().strip() == "held"
        url = "postgresql://postgres:test@" + database + ":5432/prototype"
        _docker("run", "-d", "--label", label, "--name", success, "--network", network,
                "-p", "127.0.0.1::3000", "-e", "DATABASE_URL=" + url, tag)
        for _ in range(120):
            published = _docker("port", success, "3000/tcp", check=False)
            if published.returncode == 0 and published.stdout.strip():
                break
            if _docker("inspect", "-f", "{{.State.Running}}", success).stdout.strip() == "false":
                logs = _docker("logs", success)
                pytest.fail(published.stderr + logs.stdout + logs.stderr)
        else:
            pytest.fail("Container port 3000 was not published")
        port = published.stdout.strip().rsplit(":", 1)[1]
        for _ in range(120):
            waiting = _docker("exec", database, "psql", "-U", "postgres", "-d", "prototype",
                              "-Atc", "SELECT count(*) FROM pg_stat_activity WHERE "
                              "wait_event_type = 'Lock' AND query LIKE '%pg_advisory_lock(445566)%'")
            if waiting.stdout.strip() == "1":
                break
        else:
            pytest.fail(_docker("logs", success).stdout + _docker("logs", success).stderr)
        assert _docker("inspect", "-f", "{{.State.Running}}", success).stdout.strip() == "true"
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                pytest.fail(f"health answered {response.status} while migration was blocked")
        except (OSError, http.client.HTTPException):
            pass
        holder.stdin.close()
        holder.wait(timeout=10)
        # Poll the observable HTTP state, without a fixed sleep.
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as response:
                    assert response.status == 200
                break
            except (OSError, http.client.HTTPException):
                if _docker("inspect", "-f", "{{.State.Running}}", success).stdout.strip() == "false":
                    logs = _docker("logs", success)
                    pytest.fail(logs.stdout + logs.stderr)
        else:
            pytest.fail(_docker("logs", success).stdout)
        browser = subprocess.run(
            ["uv", "run", "--no-project", "--python", "3.11", "--with", "playwright==1.55.0",
             "python", "-c",
             "import sys\nfrom playwright.sync_api import sync_playwright\n"
             "with sync_playwright() as p:\n"
             "    browser = p.chromium.launch(channel='chrome', headless=True, args=['--no-sandbox'])\n"
             "    page = browser.new_page()\n"
             "    page.goto(sys.argv[1])\n"
             "    assert page.get_by_role('heading', name='Prototype ready').is_visible()\n"
             "    browser.close()\n", f"http://127.0.0.1:{port}/"],
            capture_output=True, text=True, timeout=60)
        assert browser.returncode == 0, browser.stdout + browser.stderr
        assert "Ready" in _docker("exec", database, "psql", "-U", "postgres", "-d", "prototype",
                                  "-Atc", "SELECT to_regclass('public.\"Ready\"')").stdout
        _docker("run", "-d", "--label", label, "--name", failure, "--network", network,
                "-e", "DATABASE_URL=postgresql://postgres:wrong@" + database + ":5432/prototype", tag)
        result = _docker("wait", failure)
        assert result.stdout.strip() != "0"
        assert "Check DATABASE_URL" in _docker("logs", failure).stdout + _docker("logs", failure).stderr
    finally:
        if holder and holder.poll() is None:
            if not holder.stdin.closed:
                holder.stdin.close()
            holder.kill()
            holder.wait()
        for name in (success, failure, database):
            _docker("rm", "-f", name, check=False)
        _docker("network", "rm", network, check=False)
        _docker("image", "rm", tag, check=False)
