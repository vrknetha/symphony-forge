"""Close checks committed SQL before review and limits waivers to one line."""

from test_close import env  # noqa: F401 -- pytest supplies the close fixture

STORY = "FORGE-DB-BOUNDARIES-1"


def test_1_close_refuses_a_cross_module_raw_sql_join(env):
    service = "libs/orders/server/src/service.ts"
    item, _ = env.start_fix({
        "apps/api/prisma/schema/catalog.prisma": (
            'model Product {\n  id Int @id\n  name String\n  deletedAtUtc DateTime?\n'
            '  @@index([id], where: { deletedAtUtc: null })\n'
            '  @@map("products")\n  @@schema("catalog")\n}\n'
        ),
        "libs/catalog/server/src/service.ts": "export class CatalogService {}\n",
        service: (
            'const rows = await prisma.$queryRaw`\n'
            '  SELECT o.id FROM orders.sales o\n'
            '  JOIN\n'
            '    "catalog"."products" p ON p.id = o.product_id\n'
            '`;\n'
            'const details = await prisma.$queryRaw<Array<{ id: number; name: string }>>`\n'
            '  SELECT o.id, p.name FROM orders.sales o\n'
            '  JOIN catalog.products p ON p.id = o.product_id\n'
            '`;\n'
        ),
    })

    refused = env.close(item)

    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert f"{service}:4" in refused.stderr
    assert f"{service}:8" in refused.stderr
    assert "catalog.products" in refused.stderr
    assert "Use the catalog service" in refused.stderr
    assert "forge-db-ignore: <reason>" in refused.stderr
    assert not env.review_calls()
    assert not env.gh_calls("api", "--paginate", "--jq", ".check_runs[]")


def test_3_close_uses_line_waivers_in_changed_files(env):
    service = "apps/api/app/orders/service.py"
    retry = "apps/api/app/core/retry_keys.py"
    keys = (
        'class IdempotencyKey(Base):\n'
        '    __tablename__ = "idempotency_key"\n'
        '    __table_args__ = ({"schema": "mcp"},)\n'
    )
    env.repo.write(retry, keys)
    env.repo.write("apps/api/app/orders/models.py", (
        'class Sale(Base):\n'
        '    __tablename__ = "sales"\n'
        '    __table_args__ = {"schema": "orders"}\n'
    ))
    env.repo.write("apps/api/app/catalog/models.py", (
        'class Product(Base):\n'
        '    __tablename__ = "product"\n'
        '    __table_args__ = {"schema": "catalog"}\n'
        'class Category(Base):\n'
        '    __tablename__ = "category"\n'
        '    __table_args__ = {"schema": "catalog"}\n'
    ))
    query = (
        'rows = session.execute(text("""\n'
        'SELECT s.id FROM orders.sales s\n'
        'JOIN catalog.product p ON p.id = s.product_id -- forge-db-ignore:  \n'
        'JOIN catalog.category c ON c.id = p.category_id\n'
        '"""))\n'
    )
    env.repo.write(service, query)
    env.commit(env.repo.path, "apps/api/app/orders/legacy.py", query)
    env.repo.git("push", "-q", "origin", "main")

    # Only the second query is new. Both earlier joins must still count.
    source = query + (
        'details = session.execute(text(\n'
        '    "SELECT s.id FROM orders.sales s\\n"  # Details for the export\n'
        '    "JOIN "\n'
        '    "catalog.product p ON p.id = s.product_id"\n'
        '))\n'
    )
    item, where = env.start_fix({
        service: source,
        retry: keys + 'statement = text("SELECT key FROM mcp.idempotency_key")\n',
        "apps/api/app/orders/tests/sample.py": query,
        "apps/api/app/orders/generated/report.py": query,
        "apps/api/app/orders/migrations/initial.py": query,
    })
    blank = env.close(item)
    assert blank.returncode == 1, blank.stdout + blank.stderr
    assert f"{service}:3" in blank.stderr and "catalog.product" in blank.stderr

    source = source.replace("ignore:  ", "ignore: temporary catalog export")
    env.commit(where, service, source)
    second = env.close(item)
    assert second.returncode == 1, second.stdout + second.stderr
    assert f"{service}:3" not in second.stderr
    assert f"{service}:4" in second.stderr and "catalog.category" in second.stderr
    assert f"{service}:9" in second.stderr and "catalog.product" in second.stderr
    assert not env.review_calls()

    source = source.replace('p.category_id\n"""))', 'p.category_id -- forge-db-ignore: export labels\n"""))')
    source = source.replace('s.product_id"', 's.product_id"  # forge-db-ignore: export details')
    env.commit(where, service, source)
    closed = env.close(item)
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "Ready:" in closed.stdout
