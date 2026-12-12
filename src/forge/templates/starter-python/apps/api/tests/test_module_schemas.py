"""Module schema ownership through the running API and Postgres."""

import subprocess

import httpx
import pytest
from test_api import sign_up
from test_soft_delete import psql

EXPECTED_TABLE_SCHEMAS = (
    "core.account",
    "core.invite",
    "core.membership",
    "core.organisation",
    "core.password_reset_token",
    "core.session",
    "core.sign_in_attempt",
    "history.change_record",
    "mcp.idempotency_key",
    "notifications.notification",
    "projects.project",
)


@pytest.mark.parametrize(
    "expected_table_schemas",
    [
        pytest.param(
            EXPECTED_TABLE_SCHEMAS,
            id="each module keeps its tables in its own schema",
        )
    ],
)
def test_each_module_keeps_its_tables_in_its_own_schema(
    client: httpx.Client, expected_table_schemas: tuple[str, ...]
) -> None:
    # Audit: a migration that leaves a table in public breaks schema ownership, while a
    # cross-schema foreign key couples business modules. Existing API CRUD tests do not check
    # either database rule. This test uses HTTP and the migrated Postgres database directly.
    _, csrf = sign_up(client)
    created = client.post(
        "/api/v1/projects",
        headers={"x-csrf-token": csrf},
        json={"name": "Schema-owned project", "status": "active"},
    )
    assert created.status_code == 201, created.text
    project_id = created.json()["data"]["id"]
    read = client.get(f"/api/v1/projects/{project_id}")
    assert read.status_code == 200, read.text
    assert read.json()["data"]["id"] == project_id

    tables = psql(
        "SELECT string_agg(table_schema || '.' || table_name, ',' "
        "ORDER BY table_schema, table_name) FROM information_schema.tables "
        "WHERE table_type = 'BASE TABLE' "
        "AND table_schema NOT IN ('pg_catalog', 'information_schema') "
        "AND table_name <> 'alembic_version'"
    )
    assert tables.returncode == 0, tables.stderr
    assert ",".join(expected_table_schemas) in [
        line.strip() for line in tables.stdout.splitlines()
    ]

    foreign_keys = psql(
        """
        BEGIN;
        CREATE TEMP VIEW module_links AS
        SELECT c.conname FROM pg_constraint c
        JOIN pg_class source ON source.oid = c.conrelid
        JOIN pg_namespace source_schema ON source_schema.oid = source.relnamespace
        JOIN pg_class target ON target.oid = c.confrelid
        JOIN pg_namespace target_schema ON target_schema.oid = target.relnamespace
        WHERE c.contype = 'f'
          AND source_schema.nspname <> target_schema.nspname
          AND source_schema.nspname NOT IN ('core', 'information_schema') AND source_schema.nspname !~ '^pg_'
          AND target_schema.nspname NOT IN ('core', 'information_schema') AND target_schema.nspname !~ '^pg_';

        CREATE SCHEMA fk_orders;
        CREATE SCHEMA fk_items;
        CREATE TABLE fk_items.item (id uuid PRIMARY KEY);
        CREATE TABLE fk_orders.orders (
          id uuid PRIMARY KEY,
          parent_id uuid REFERENCES fk_orders.orders(id),
          account_id uuid REFERENCES core.account(id)
        );
        DO $$
        BEGIN
          IF (SELECT count(*) FROM module_links) <> 0 THEN
            RAISE EXCEPTION 'Unexpected foreign key between modules: %', (SELECT conname FROM module_links LIMIT 1);
          END IF;
          ALTER TABLE fk_orders.orders ADD COLUMN item_id uuid REFERENCES fk_items.item(id);
          IF (SELECT count(*) FROM module_links) <> 1 THEN
            RAISE EXCEPTION 'Expected one foreign key between the new schemas';
          END IF;
        END $$;
        ROLLBACK;
        """
    )
    assert foreign_keys.returncode == 0, foreign_keys.stderr

    drift = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "compose.test.yml",
            "exec",
            "-T",
            "api",
            "uv",
            "run",
            "--no-sync",
            "alembic",
            "check",
        ],
        cwd="../..",
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert drift.returncode == 0, drift.stdout + drift.stderr
