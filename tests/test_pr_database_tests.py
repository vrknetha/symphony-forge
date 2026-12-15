"""Prove related client database tests gate pull requests and merge queues."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

from test_setup import _fresh_client
from test_testplace_workflow import _jobs
from workflow_expression import expression

STORY = "FORGE-DBPR-1"
LABEL = "forge-dbpr-test"
DB_LIST = """\
[[groups]]
name = "conversations"
tests = ["apps/api/test/conversations*.json"]
source = ["apps/api/src/conversations/**"]
shared = ["prisma/schema.sql"]
command = "{python} scripts/run_db_group.py conversations"

[[groups]]
name = "billing"
tests = ["apps/api/test/billing*.json"]
source = ["apps/api/src/billing/**"]
shared = ["prisma/schema.sql"]
command = "{python} scripts/run_db_group.py billing"
"""
DB_RUNNER = """\
import json, os, sqlite3, subprocess, sys
from pathlib import Path

group = sys.argv[1]
Path(os.environ["DB_RECEIPT"]).open("a", encoding="utf-8").write(group + "\\n")
if group != "conversations":
    sys.exit(0)
schema = Path("prisma/schema.sql").read_text(encoding="utf-8")
delete = Path("apps/api/src/conversations/delete.sql").read_text(encoding="utf-8")
expect = json.loads(Path("apps/api/test/conversations.db.test.json").read_text(encoding="utf-8"))
sql = f"DROP TABLE IF EXISTS conversations;\\n{schema}\\n{delete}\\nSELECT id FROM conversations ORDER BY id;\\n"
if container := os.environ.get("PG_CONTAINER"):
    done = subprocess.run(
        ["docker", "exec", "-i", container, "psql", "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-At"],
        input=sql, text=True, capture_output=True, timeout=60,
    )
    if done.returncode != 0:
        sys.exit(done.stderr or done.stdout)
    surviving = [int(line) for line in done.stdout.splitlines() if line.strip().isdigit()]
else:
    conn = sqlite3.connect(":memory:")
    conn.executescript(f"DROP TABLE IF EXISTS conversations;\\n{schema}\\n{delete}\\n")
    surviving = [row[0] for row in conn.execute("SELECT id FROM conversations ORDER BY id")]
for row_id in expect["must_delete"]:
    if row_id in surviving:
        sys.exit(f"expected row {row_id} deleted, surviving={surviving}")
for row_id in expect["must_keep"]:
    if row_id not in surviving:
        sys.exit(f"expected row {row_id} kept, surviving={surviving}")
"""


def _commit(repo, client: Path, tmp_path: Path, message: str) -> str:
    repo.git("add", "-A", cwd=client)
    repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
             "commit", "-qm", message, cwd=client)
    return repo.git("rev-parse", "HEAD", cwd=client)


def _eval_gate(tests_passed_job: str, env_values: dict[str, str]) -> int:
    match = re.search(r"^        run: (.+)$", tests_passed_job, re.M)
    assert match, tests_passed_job
    bash = shutil.which("bash") or "bash"
    return subprocess.run([bash, "-c", match[1]], env=os.environ | env_values,
                          capture_output=True, text=True, timeout=30).returncode


def _select(client: Path, tmp_path: Path, event: str, base: str, head: str) -> tuple[subprocess.CompletedProcess, dict[str, str]]:
    output = tmp_path / "db-select-out"
    output.unlink(missing_ok=True)
    env = os.environ | {
        "GITHUB_EVENT_NAME": event, "BASE_SHA": base, "HEAD_SHA": head,
        "GITHUB_OUTPUT": str(output),
    }
    res = subprocess.run([sys.executable, "-I", "-S", ".forge/pr-database.py", "select"],
                         cwd=client, env=env, capture_output=True, text=True, timeout=30)
    data = dict(line.split("=", 1) for line in output.read_text("utf-8").splitlines()) if output.exists() else {}
    return res, data


def _run_db(client: Path, groups_json: str, receipt: Path, pg_container: str = "") -> subprocess.CompletedProcess:
    receipt.unlink(missing_ok=True)
    env = os.environ | {"DATABASE_GROUPS": groups_json, "DB_RECEIPT": str(receipt)}
    if pg_container:
        env["PG_CONTAINER"] = pg_container
    return subprocess.run([sys.executable, "-I", "-S", ".forge/pr-database.py", "run"],
                          cwd=client, env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture
def pg_container():
    if os.environ.get("FORGE_CONTAINERS") != "1" or sys.platform == "win32":
        yield ""
        return
    name = f"{LABEL}-{os.getpid()}-{int(time.time())}"
    started = subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "--label", f"{LABEL}={int(time.time())}",
         "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
         "postgres:18-alpine"],
        capture_output=True, text=True, timeout=180,
    )
    assert started.returncode == 0, started.stdout + started.stderr
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            ready = subprocess.run(["docker", "exec", name, "pg_isready", "-U", "postgres"],
                                   capture_output=True, text=True, timeout=15)
            if ready.returncode == 0:
                break
            time.sleep(0.5)
        else:
            pytest.fail("Temporary Postgres container did not become ready in time")
        yield name
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=60)


@pytest.fixture
def db_client(repo, gh, tmp_path):
    client, initialized = _fresh_client(repo, gh, tmp_path)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    repo.git("checkout", "-b", "fix/db-check", cwd=client)
    python = Path(sys.executable).as_posix()
    for rel, text in {
        ".forge/database-tests.toml": DB_LIST.format(python=python),
        "scripts/run_db_group.py": DB_RUNNER,
        "prisma/schema.sql": (
            "CREATE TABLE conversations (id INT PRIMARY KEY, status TEXT NOT NULL, tenant_id INT NOT NULL);\n"
            "INSERT INTO conversations VALUES (1, 'active', 1), (2, 'archived', 1), (3, 'active', 2);\n"
        ),
        "apps/api/src/conversations/delete.sql": "DELETE FROM conversations WHERE tenant_id = 1 AND status = 'active';\n",
        "apps/api/test/conversations.db.test.json": json.dumps({"must_delete": [1], "must_keep": [3]}) + "\n",
        "apps/api/src/billing/invoice.txt": "v1\n",
        "apps/api/test/billing.db.test.json": "{}\n",
        "README.md": "client app\n",
    }.items():
        path = client / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    cfg = (client / "forge.toml").read_text(encoding="utf-8")
    full_cmd = f"{json.dumps(python)} scripts/run_db_group.py conversations && {json.dumps(python)} scripts/run_db_group.py billing"
    cfg = re.sub(r"(?m)^test = .*$", f"test = {json.dumps(full_cmd)}", cfg)
    (client / "forge.toml").write_text(cfg, encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    base = _commit(repo, client, tmp_path, "Add database test groups")
    return client, base


@pytest.mark.platform
def test_1_related_database_failures_block_the_required_check(repo, db_client, tmp_path, pg_container):
    client, base = db_client
    receipt = tmp_path / "db-receipt.txt"
    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    jobs = _jobs(workflow)
    assert {"docs-check", "tests", "database-tests", "tests-passed"} <= set(jobs)

    # Branch A: source-only change widens delete scope (passes alone against base test).
    repo.git("checkout", "-q", "-b", "pr-source", base, cwd=client)
    (client / "apps/api/src/conversations/delete.sql").write_text(
        "DELETE FROM conversations WHERE tenant_id = 1;\n", encoding="utf-8")
    source_head = _commit(repo, client, tmp_path, "Widen delete scope")
    res, out = _select(client, tmp_path, "pull_request", base, source_head)
    assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations"]'}, res.stderr
    ran = _run_db(client, out["groups"], receipt, pg_container)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert receipt.read_text("utf-8").splitlines() == ["conversations"]

    # Branch B: test-only change asserts archived row survives (passes alone against base source).
    repo.git("checkout", "-q", "-b", "pr-test", base, cwd=client)
    (client / "apps/api/test/conversations.db.test.json").write_text(
        json.dumps({"must_delete": [1], "must_keep": [2, 3]}) + "\n", encoding="utf-8")
    test_head = _commit(repo, client, tmp_path, "Protect archived conversation")
    res, out = _select(client, tmp_path, "pull_request", base, test_head)
    assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations"]'}, res.stderr
    ran = _run_db(client, out["groups"], receipt, pg_container)
    assert ran.returncode == 0, ran.stdout + ran.stderr

    # Combined checkout: both changes together fail on PR and merge_group and block tests-passed.
    repo.git("checkout", "-q", "-b", "combined", source_head, cwd=client)
    repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
             "merge", "-q", "--no-edit", test_head, cwd=client)
    combined_head = repo.git("rev-parse", "HEAD", cwd=client)
    for event, diff_base, diff_head in (("pull_request", source_head, test_head),
                                        ("merge_group", base, combined_head)):
        res, out = _select(client, tmp_path, event, diff_base, diff_head)
        assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations"]'}, (event, res.stderr)
        failed = _run_db(client, out["groups"], receipt, pg_container)
        assert failed.returncode != 0
        assert "expected row 2 kept" in failed.stderr
        assert _eval_gate(jobs["tests-passed"], {
            "DOCS_CHECK": "success", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false",
            "DATABASE_SELECTED": out["selected"], "DATABASE_RESULT": "failure",
        }) != 0

    # Shared schema selects both groups once; move selects both old and new group once.
    repo.git("checkout", "-q", "--detach", base, cwd=client)
    (client / "prisma/schema.sql").write_text(
        (client / "prisma/schema.sql").read_text("utf-8") + "-- index\n", encoding="utf-8")
    shared_head = _commit(repo, client, tmp_path, "Change shared schema")
    res, out = _select(client, tmp_path, "pull_request", base, shared_head)
    assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations", "billing"]'}

    repo.git("checkout", "-q", "--detach", base, cwd=client)
    repo.git("mv", "apps/api/src/billing/invoice.txt", "apps/api/src/conversations/invoice.txt", cwd=client)
    move_head = _commit(repo, client, tmp_path, "Move file across groups")
    res, out = _select(client, tmp_path, "pull_request", base, move_head)
    assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations", "billing"]'}
    ran = _run_db(client, out["groups"], receipt, pg_container)
    assert ran.returncode == 0 and receipt.read_text("utf-8").splitlines() == ["conversations", "billing"]


@pytest.mark.platform
def test_2_unrelated_changes_skip_database_work_and_main_runs_it_all(repo, db_client, tmp_path):
    client, base = db_client
    receipt = tmp_path / "db-receipt.txt"
    cfg_path = client / "forge.toml"
    cfg_path.write_text('test_runner = "linux-docker-4c"\n' + cfg_path.read_text("utf-8"), encoding="utf-8")
    (client / "package.json").write_text('{"name":"client","engines":{"node":"22"}}\n', encoding="utf-8")
    (client / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    assert repo.forge("sync", cwd=client).returncode == 0
    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    parsed = yaml.load(workflow, Loader=yaml.BaseLoader)
    db_job = parsed["jobs"]["database-tests"]
    assert db_job["permissions"] == {"contents": "read"}
    assert db_job["runs-on"] == "linux-docker-4c"
    uses = [step.get("uses", "") for step in db_job["steps"]]
    assert any(u.startswith("actions/setup-node@") for u in uses)
    assert any(u.startswith("pnpm/action-setup@") for u in uses)
    assert any(u.startswith("actions/cache@") for u in uses)

    jobs = _jobs(workflow)
    db_if = re.search(r"^    if: (.+)$", jobs["database-tests"], re.M)[1]
    repo.git("checkout", "-q", "--detach", base, cwd=client)
    (client / "README.md").write_text("docs update\n", encoding="utf-8")
    unrelated = _commit(repo, client, tmp_path, "Edit README")
    for event in ("pull_request", "merge_group"):
        res, out = _select(client, tmp_path, event, base, unrelated)
        assert res.returncode == 0 and out == {"selected": "false", "groups": "[]"}, (event, res.stderr)
        cond = db_if.replace("needs.docs-check.outputs.database-selected", repr(out["selected"]))
        assert expression("${{ " + cond + " }}", event_name=event, docs_result="success") is False
        assert _eval_gate(jobs["tests-passed"], {
            "DOCS_CHECK": "success", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false",
            "DATABASE_SELECTED": out["selected"], "DATABASE_RESULT": "skipped",
        }) == 0

    # Fail-closed table: invalid list, missing list, non-ancestor merge_group base, and bad gate results.
    for broken_toml in ("not = valid [toml", "other = 1\n", "groups = []\n",
                        '[[groups]]\nname = "a"\ntests = []\ncommand = "echo ok"\n'):
        (client / ".forge/database-tests.toml").write_text(broken_toml, encoding="utf-8")
        res, out = _select(client, tmp_path, "pull_request", base, unrelated)
        assert res.returncode != 0 and "selected" not in out
    (client / ".forge/database-tests.toml").unlink()
    res, out = _select(client, tmp_path, "pull_request", base, unrelated)
    assert res.returncode != 0 and "selected" not in out
    repo.git("checkout", "-q", "--", ".forge/database-tests.toml", cwd=client)
    res, out = _select(client, tmp_path, "merge_group", unrelated, base)
    assert res.returncode != 0 and "ancestor" in res.stderr and "selected" not in out

    for env_case in (
        {"DOCS_CHECK": "failure", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false", "DATABASE_SELECTED": "false", "DATABASE_RESULT": "skipped"},
        {"DOCS_CHECK": "success", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false", "DATABASE_SELECTED": "", "DATABASE_RESULT": "skipped"},
        {"DOCS_CHECK": "success", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false", "DATABASE_SELECTED": "true", "DATABASE_RESULT": "skipped"},
        {"DOCS_CHECK": "success", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false", "DATABASE_SELECTED": "true", "DATABASE_RESULT": "cancelled"},
        {"DOCS_CHECK": "success", "TEST_GROUP_RESULT": "success", "DOCS_ONLY": "false", "DATABASE_SELECTED": "true", "DATABASE_RESULT": ""},
    ):
        assert _eval_gate(jobs["tests-passed"], env_case) != 0, env_case

    # Full suite command on main still runs every database group.
    receipt.unlink(missing_ok=True)
    full_cmd = json.loads(re.search(r"^test = (.+)$", cfg_path.read_text("utf-8"), re.M)[1])
    full_ran = subprocess.run(full_cmd, shell=True, cwd=client, env=os.environ | {"DB_RECEIPT": str(receipt)},
                              capture_output=True, text=True, timeout=60)
    assert full_ran.returncode == 0, full_ran.stdout + full_ran.stderr
    assert receipt.read_text("utf-8").splitlines() == ["conversations", "billing"]


@pytest.mark.platform
def test_3_setup_pushes_the_list_with_its_database_check(repo, gh, tmp_path):
    # Fresh setup with pre-existing .forge/database-tests.toml commits and pushes both files.
    client = tmp_path / "fresh-db"
    remote = tmp_path / "fresh-db.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(client)], check=True)
    repo.git("remote", "add", "origin", str(remote), cwd=client)
    (client / ".forge").mkdir()
    (client / ".forge/database-tests.toml").write_text(DB_LIST.format(python="python3"), encoding="utf-8")
    gh.respond("api", stdout="{}")
    gh.respond("api", "repos/{owner}/{repo}/branches/main/protection", exit=1,
               stdout='{"message":"Branch not protected","status":"404"}')
    initialized = repo.forge("init", "--actions", "yes", cwd=client)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    pushed = set(repo.git("ls-tree", "-r", "--name-only", "origin/main", cwd=client).splitlines())
    assert {".forge/database-tests.toml", ".forge/pr-database.py", ".github/workflows/forge.yml"} <= pushed
    workflow = repo.git("show", "origin/main:.github/workflows/forge.yml", cwd=client)
    assert {"docs-check", "tests", "database-tests", "tests-passed"} <= set(_jobs(workflow))

    # Shipped starter without a separate database list keeps its normal check without database-tests.
    starter, ok = _fresh_client(repo, gh, tmp_path / "starter", "--starter", "python")
    assert ok.returncode == 0, ok.stdout + ok.stderr
    starter_files = set(repo.git("ls-tree", "-r", "--name-only", "origin/main", cwd=starter).splitlines())
    assert ".forge/pr-database.py" not in starter_files
    assert "database-tests" not in _jobs(repo.git("show", "origin/main:.github/workflows/forge.yml", cwd=starter))
