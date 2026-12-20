"""Prove related client database tests gate pull requests and merge queues."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from test_setup import _fresh_client
from test_testplace_workflow import _jobs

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


def _clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key != "PG_CONTAINER"}
    if extra:
        env.update(extra)
    return env


def _commit(repo, client: Path, tmp_path: Path, message: str) -> str:
    repo.git("add", "-A", cwd=client)
    repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
             "commit", "-qm", message, cwd=client)
    return repo.git("rev-parse", "HEAD", cwd=client)


def _eval_expr(text: str, ctx: dict[str, Any]) -> Any:
    """Evaluate a GitHub Actions expression or bare if-condition preserving falsy '' semantics."""
    stripped = text.strip()
    inner = re.fullmatch(r"\$\{\{(.+)\}\}", stripped, re.S)
    code = inner[1] if inner else stripped
    code = re.sub(
        r"(?:github|needs|steps)\.[A-Za-z0-9_.-]+",
        lambda match: repr(ctx.get(match[0], "")),
        code,
    )
    code = code.replace("always()", "True").replace("cancelled()", repr(ctx.get("cancelled", False)))
    return eval(code.replace("&&", " and ").replace("||", " or "),
                {"fromJSON": json.loads, "false": False, "true": True})


def _select(client: Path, tmp_path: Path, event: str, base: str, head: str) -> tuple[subprocess.CompletedProcess, dict[str, str]]:
    output = tmp_path / "db-select-out"
    output.unlink(missing_ok=True)
    env = _clean_env({
        "GITHUB_EVENT_NAME": event, "BASE_SHA": base, "HEAD_SHA": head,
        "GITHUB_OUTPUT": str(output),
    })
    res = subprocess.run([sys.executable, "-I", "-S", ".forge/pr-database.py", "select"],
                         cwd=client, env=env, capture_output=True, text=True, timeout=30)
    data = dict(line.split("=", 1) for line in output.read_text("utf-8").splitlines()) if output.exists() else {}
    return res, data


def _run_workflow(
    parsed: dict[str, Any],
    client: Path,
    receipt: Path,
    *,
    event: str,
    step_outputs: dict[str, str],
    docs_result: str = "success",
    tests_result: str = "success",
    docs_only: str = "false",
    reuse: str = "false",
    parent_conclusion: str = "",
    db_result_override: str | None = None,
    pg_container: str = "",
) -> tuple[bool, subprocess.CompletedProcess | None, int]:
    """Execute the generated docs-check outputs, database-tests job and tests-passed gate."""
    jobs = parsed["jobs"]
    ctx: dict[str, Any] = {
        "github.event_name": event,
        "github.event.deleted": False,
        "needs.docs-check.result": docs_result,
        "needs.tests.result": tests_result,
        "steps.database.outputs.selected": step_outputs.get("selected", ""),
        "steps.database.outputs.groups": step_outputs.get("groups", ""),
        "needs.docs-check.outputs.docs-only": "" if event == "merge_group" else docs_only,
        "needs.docs-check.outputs.reuse": "" if event == "merge_group" else reuse,
        "needs.docs-check.outputs.parent-conclusion": "" if event == "merge_group" else parent_conclusion,
    }
    docs_job = jobs["docs-check"]
    assert bool(_eval_expr(docs_job["if"], ctx)) is True
    for name, expr in docs_job["outputs"].items():
        if name.startswith("database-"):
            ctx[f"needs.docs-check.outputs.{name}"] = _eval_expr(expr, ctx)

    db_job = jobs["database-tests"]
    db_ran = bool(_eval_expr(db_job["if"], ctx))
    db_proc: subprocess.CompletedProcess | None = None
    if db_result_override is not None:
        ctx["needs.database-tests.result"] = db_result_override
    elif db_ran:
        [run_step] = [step for step in db_job["steps"] if step.get("name") == "Run related database tests"]
        receipt.unlink(missing_ok=True)
        step_env = {key: str(_eval_expr(val, ctx)) for key, val in run_step.get("env", {}).items()}
        env = _clean_env(step_env | {"DB_RECEIPT": str(receipt),
                                     **({"PG_CONTAINER": pg_container} if pg_container else {})})
        cmd = shlex.split(run_step["run"])
        cmd[0] = sys.executable
        db_proc = subprocess.run(cmd, cwd=client, env=env, capture_output=True, text=True, timeout=60)
        ctx["needs.database-tests.result"] = "success" if db_proc.returncode == 0 else "failure"
    else:
        ctx["needs.database-tests.result"] = "skipped"

    gate_job = jobs["tests-passed"]
    assert bool(_eval_expr(gate_job["if"], ctx)) is True
    [gate_step] = [step for step in gate_job["steps"] if step.get("shell") == "bash"]
    gate_env = {key: str(_eval_expr(val, ctx)) for key, val in gate_step["env"].items()}
    bash = shutil.which("bash") or "bash"
    gate = subprocess.run([bash, "-c", gate_step["run"]], env=_clean_env(gate_env),
                          capture_output=True, text=True, timeout=30)
    return db_ran, db_proc, gate.returncode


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
    fast_cmd = f"{json.dumps(python)} -c \"print('fast ok')\""
    cfg = re.sub(r"(?m)^test = .*$", f"test = {json.dumps(full_cmd)}\nfast_test = {json.dumps(fast_cmd)}", cfg)
    (client / "forge.toml").write_text(cfg, encoding="utf-8")
    synced = repo.forge("sync", cwd=client)
    assert synced.returncode == 0, synced.stdout + synced.stderr
    base = _commit(repo, client, tmp_path, "Add database test groups")
    return client, base


@pytest.mark.platform
def test_1_related_database_failures_block_the_required_check(repo, db_client, tmp_path, pg_container, monkeypatch):
    client, base = db_client
    receipt = tmp_path / "db-receipt.txt"
    parsed = yaml.load((client / ".github/workflows/forge.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    assert {"docs-check", "tests", "database-tests", "tests-passed"} <= set(parsed["jobs"])
    # Inherited PG_CONTAINER must never reach the disposable runner when no fixture container is passed.
    monkeypatch.setenv("PG_CONTAINER", "do-not-touch-existing-container")

    # Branch A: source-only change widens delete scope (passes alone against base test).
    repo.git("checkout", "-q", "-b", "pr-source", base, cwd=client)
    (client / "apps/api/src/conversations/delete.sql").write_text(
        "DELETE FROM conversations WHERE tenant_id = 1;\n", encoding="utf-8")
    source_head = _commit(repo, client, tmp_path, "Widen delete scope")
    for event in ("pull_request", "merge_group"):
        res, out = _select(client, tmp_path, event, base, source_head)
        assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations"]'}, (event, res.stderr)
        ran, proc, gate = _run_workflow(parsed, client, receipt, event=event, step_outputs=out, pg_container=pg_container)
        assert ran is True and proc is not None and proc.returncode == 0 and gate == 0, (event, proc and proc.stderr)
        assert receipt.read_text("utf-8").splitlines() == ["conversations"]

    # Branch B: test-only change asserts archived row survives (passes alone against base source).
    repo.git("checkout", "-q", "-b", "pr-test", base, cwd=client)
    (client / "apps/api/test/conversations.db.test.json").write_text(
        json.dumps({"must_delete": [1], "must_keep": [2, 3]}) + "\n", encoding="utf-8")
    test_head = _commit(repo, client, tmp_path, "Protect archived conversation")
    res, out = _select(client, tmp_path, "pull_request", base, test_head)
    assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations"]'}, res.stderr
    ran, proc, gate = _run_workflow(parsed, client, receipt, event="pull_request", step_outputs=out, pg_container=pg_container)
    assert ran is True and proc is not None and proc.returncode == 0 and gate == 0

    # Combined checkout: both changes together fail on PR and merge_group and block tests-passed.
    repo.git("checkout", "-q", "-b", "combined", source_head, cwd=client)
    repo.git("-c", f"core.hooksPath={(tmp_path / 'no-hooks').as_posix()}",
             "merge", "-q", "--no-edit", test_head, cwd=client)
    combined_head = repo.git("rev-parse", "HEAD", cwd=client)
    for event, diff_base, diff_head in (("pull_request", source_head, test_head),
                                        ("merge_group", base, combined_head)):
        res, out = _select(client, tmp_path, event, diff_base, diff_head)
        assert res.returncode == 0 and out == {"selected": "true", "groups": '["conversations"]'}, (event, res.stderr)
        ran, proc, gate = _run_workflow(parsed, client, receipt, event=event, step_outputs=out, pg_container=pg_container)
        assert ran is True and proc is not None and proc.returncode != 0
        assert "expected row 2 kept" in proc.stderr
        assert gate != 0, event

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
    ran, proc, gate = _run_workflow(parsed, client, receipt, event="pull_request", step_outputs=out, pg_container=pg_container)
    assert ran is True and proc is not None and proc.returncode == 0 and gate == 0
    assert receipt.read_text("utf-8").splitlines() == ["conversations", "billing"]

    # Multiline cleanup and pipelines must not mask a failing test on POSIX runners.
    if os.name != "nt":
        for bad_cmd in ("false\ntrue", "false | true"):
            (client / ".forge/database-tests.toml").write_text(
                '[[groups]]\nname = "conversations"\ntests = ["t"]\nsource = ["s"]\n'
                f"command = {json.dumps(bad_cmd)}\n", encoding="utf-8")
            failed = subprocess.run([sys.executable, "-I", "-S", ".forge/pr-database.py", "run"],
                                    cwd=client, env=_clean_env({"DATABASE_GROUPS": '["conversations"]'}),
                                    capture_output=True, text=True, timeout=30)
            assert failed.returncode != 0, bad_cmd


@pytest.mark.platform
def test_2_unrelated_changes_skip_database_work_and_main_runs_it_all(repo, db_client, tmp_path, monkeypatch):
    client, base = db_client
    receipt = tmp_path / "db-receipt.txt"
    monkeypatch.setenv("PG_CONTAINER", "do-not-touch-existing-container")
    cfg_path = client / "forge.toml"
    cfg_path.write_text('test_runner = "linux-docker-4c"\n' + cfg_path.read_text("utf-8"), encoding="utf-8")
    (client / "package.json").write_text('{"name":"client","engines":{"node":"22"}}\n', encoding="utf-8")
    (client / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    assert repo.forge("sync", cwd=client).returncode == 0
    synced_head = _commit(repo, client, tmp_path, "Configure test runner and pnpm")
    workflow = (client / ".github/workflows/forge.yml").read_text(encoding="utf-8")
    parsed = yaml.load(workflow, Loader=yaml.BaseLoader)
    db_job = parsed["jobs"]["database-tests"]
    assert db_job["permissions"] == {"contents": "read"}
    assert db_job["runs-on"] == "linux-docker-4c"
    uses = [step.get("uses", "") for step in db_job["steps"]]
    assert any(u.startswith("actions/setup-node@") for u in uses)
    assert any(u.startswith("pnpm/action-setup@") for u in uses)
    assert any(u.startswith("actions/cache@") for u in uses)

    repo.git("checkout", "-q", "--detach", base, cwd=client)
    (client / "README.md").write_text("docs update\n", encoding="utf-8")
    unrelated = _commit(repo, client, tmp_path, "Edit README")
    for event in ("pull_request", "merge_group"):
        res, out = _select(client, tmp_path, event, base, unrelated)
        assert res.returncode == 0 and out == {"selected": "false", "groups": "[]"}, (event, res.stderr)
        ran, _, gate = _run_workflow(parsed, client, receipt, event=event, step_outputs=out)
        assert ran is False and gate == 0, event
        # Missing database-selected output must fail closed on both events through real YAML expressions.
        ran, _, gate = _run_workflow(parsed, client, receipt, event=event, step_outputs={})
        assert ran is False and gate != 0, event
        # Failed docs-check or non-success database-tests for selected work must block tests-passed.
        for docs_res, outputs, db_override in (
            ("failure", {"selected": "false", "groups": "[]"}, "skipped"),
            ("success", {"selected": "true", "groups": '["conversations"]'}, "skipped"),
            ("success", {"selected": "true", "groups": '["conversations"]'}, "cancelled"),
            ("success", {"selected": "true", "groups": '["conversations"]'}, ""),
        ):
            _, _, gate = _run_workflow(parsed, client, receipt, event=event, step_outputs=outputs,
                                       docs_result=docs_res, db_result_override=db_override)
            assert gate != 0, (event, docs_res, outputs, db_override)
    # Reused pull_request results pass only on success and fail closed on failure/empty while preserving the DB gate.
    for conclusion, expected_ok in (("success", True), ("failure", False), ("", False)):
        _, _, gate = _run_workflow(parsed, client, receipt, event="pull_request",
                                   step_outputs={"selected": "false", "groups": "[]"},
                                   tests_result="skipped", reuse="true", parent_conclusion=conclusion)
        assert (gate == 0) is expected_ok, (conclusion, gate)
    _, _, gate = _run_workflow(parsed, client, receipt, event="pull_request",
                               step_outputs={"selected": "true", "groups": '["conversations"]'},
                               tests_result="skipped", reuse="true", parent_conclusion="success",
                               db_result_override="skipped")
    assert gate != 0

    # Fail-closed selector table: invalid TOML, missing/empty tests or source, missing list, bad ancestor.
    for broken_toml in (
        "not = valid [toml", "other = 1\n", "groups = []\n",
        '[[groups]]\nname = "a"\ntests = []\nsource = ["s"]\ncommand = "echo ok"\n',
        '[[groups]]\nname = "a"\ntests = ["t"]\ncommand = "echo ok"\n',
        '[[groups]]\nname = "a"\ntests = ["t"]\nsource = []\ncommand = "echo ok"\n',
    ):
        (client / ".forge/database-tests.toml").write_text(broken_toml, encoding="utf-8")
        res, out = _select(client, tmp_path, "pull_request", base, unrelated)
        assert res.returncode != 0 and "selected" not in out, broken_toml
    (client / ".forge/database-tests.toml").unlink()
    res, out = _select(client, tmp_path, "pull_request", base, unrelated)
    assert res.returncode != 0 and "selected" not in out
    repo.git("checkout", "-q", "--", ".forge/database-tests.toml", cwd=client)
    res, out = _select(client, tmp_path, "merge_group", unrelated, base)
    assert res.returncode != 0 and "ancestor" in res.stderr and "selected" not in out

    # Generated full-suite job on main still runs every database group (not fast_test).
    full_job = parsed["jobs"]["full-suite"]
    assert bool(_eval_expr(full_job["if"], {"github.event_name": "schedule"})) is True
    assert bool(_eval_expr(full_job["if"], {"github.event_name": "workflow_dispatch"})) is True
    assert bool(_eval_expr(full_job["if"], {"github.event_name": "pull_request"})) is False
    [full_step] = [step["run"] for step in full_job["steps"] if str(step.get("run", "")).startswith("forge test")]
    assert full_step == "forge test --full"
    repo.git("checkout", "-q", "-B", "main", synced_head, cwd=client)
    receipt.unlink(missing_ok=True)
    full_env = _clean_env({
        "GITHUB_RUN_ID": "1", "GITHUB_EVENT_NAME": "schedule",
        "FORGE_GROUP": "1", "FORGE_GROUPS": "1", "DB_RECEIPT": str(receipt),
    })
    full_ran = subprocess.run([sys.executable, str(repo.bin / "forge"), *shlex.split(full_step)[1:]],
                              cwd=client, env=full_env, capture_output=True, text=True, timeout=60)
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
