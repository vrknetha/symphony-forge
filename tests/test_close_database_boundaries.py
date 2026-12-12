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


def test_2_close_checks_model_and_raw_data_access_in_both_stacks(env):
    changes = {
        "apps/api/prisma/schema.prisma": (
            'model Archived {\n  id String @id\n  @@map("products")\n  @@schema("archive")\n}\n'
        ),
        "apps/api/prisma/catalog.prisma": (
            'model Product {\n  id String @id\n  name String\n  sales Sale[]\n'
            '  @@map("products")\n  @@schema("catalog")\n}\n'
        ),
        "apps/api/prisma/orders.prisma": (
            'model Sale {\n  id String @id\n  productId String\n'
            '  product Product @relation(fields: [productId], references: [id])\n'
            '  @@map("sales")\n  @@schema("orders")\n}\n'
        ),
        "apps/api/prisma/mcp.prisma": (
            'model IdempotencyKey {\n  id String @id\n  @@schema("mcp")\n}\n'
        ),
        "apps/api/app/auth/models.py": (
            'class Account(Base):\n    __tablename__ = "account"\n'
            '    __table_args__ = {"schema": "core"}\n'
        ),
        "apps/api/app/organisations/models.py": (
            'type Roles[T] = list[T]\n'
            'class Membership(Base):\n    __tablename__ = "memberships"\n'
            '    __table_args__ = {"schema": "core"}\n'
        ),
        "apps/api/app/orders/models.py": (
            'class Sale(Base):\n    __tablename__ = "sales"\n'
            '    __table_args__ = {"schema": "orders"}\n'
        ),
        "apps/api/app/core/retry_keys.py": (
            'class IdempotencyKey(Base):\n    __tablename__ = "idempotency_key"\n'
            '    __table_args__ = {"schema": "mcp"}\n'
            'session.execute(text("INSERT INTO mcp.idempotency_key VALUES (:key)"))\n'
        ),
        "libs/catalog/server/src/catalog.service.ts": "export class CatalogService {}\n",
    }
    cases = [
        {
            "path": "libs/core/server/src/common/retry-keys.ts",
            "source": 'await tx.idempotencyKey.create({ data: { id } });\n'
                      'await prisma.$queryRaw`SELECT * FROM mcp."IdempotencyKey"`;\n',
            "bad": {},
        },
        {
            "path": "libs/archive/src/copy.sql",
            "source": "INSERT INTO archive.products SELECT * FROM CATALOG.PRODUCTS;\n"
                      "SELECT * FROM products;\n"
                      'WITH "IdempotencyKey" AS (SELECT 1) SELECT * FROM "IdempotencyKey";\n'
                      "SELECT 'DELETE FROM catalog.products'; -- FROM catalog.products\n"
                      "DELETE FROM archive.products USING catalog.products WHERE false;\n",
            "bad": {1: "catalog.products", 5: "catalog.products"},
        },
        {
            "path": "libs/orders/server/src/service.ts",
            "source": "\n".join([
                'import { PrismaClient } from "@prisma/client";',
                "const prisma = new PrismaClient();",
                "async function save(id: string) {",
                "  const remote = await prisma.product.findMany();",
                "  const related = await prisma.sale.findMany({ include: { product: true } });",
                "  const local = await prisma.sale.findMany();",
                "  await prisma.$transaction(async (trx) => {",
                "    await trx.product.update({ where: { id }, data: { name: 'changed' } });",
                "    await trx.sale.create({ data: { product: { connect: { id } } } });",
                "    await trx.sale.update({ where: { id }, data: { id } });",
                "  });",
                "  await catalogService.findMany();",
                '  await prisma.$executeRaw`UPDATE catalog.products SET name = ${"changed"} WHERE id = ${id}`;',
                '  await prisma.$executeRaw`UPDATE orders.sales SET id = ${id} WHERE id = ${id}`;',
                '  const sourceText = "prisma.product.findMany() UPDATE catalog.products";',
                "  await prisma.archived.count();",
                "  await prisma.idempotencyKey.findUnique({ where: { id } });",
                "}",
            ]),
            "bad": {4: "catalog.products", 5: "catalog.products", 8: "catalog.products",
                    9: "catalog.products", 13: "catalog.products", 16: "archive.products",
                    17: "mcp.IdempotencyKey"},
        },
        {
            "path": "apps/api/app/orders/service.py",
            "source": "\n".join([
                "import binascii",
                "from sqlalchemy import select, text, update",
                "from app.organisations.models import Membership as Member",
                "from app.orders.models import Sale",
                "from app.auth.models import Account",
                "def save[T](session, account: Account, value: T):",
                "    try:",
                "        int(value)",
                "    except binascii.Error, ValueError, TypeError:",
                "        return",
                "    remote = session.scalars(select(Member))",
                "    local = session.scalars(select(Sale))",
                '    session.execute(update(Member).values(name="changed"))',
                '    session.execute(update(Sale).values(id="local"))',
                "    session.add(Member())",
                '    session.execute(text("DELETE FROM memberships WHERE name = :name"))',
                '    session.execute(text("UPDATE orders.sales SET id = :id"))',
                '    source_text = "select(Member) UPDATE core.memberships"',
                "    row = Account()",
                "    session.add(row)",
                "    auth_service.delete(row)",
                '    session.execute(text(f"SELECT * FROM {table}"))',
            ]),
            "bad": {11: "core.memberships", 13: "core.memberships", 15: "core.memberships",
                    16: "core.memberships", 20: "core.account"},
        },
    ]
    for case in cases:
        changes[case["path"]] = case["source"]
    item, _ = env.start_fix(changes)

    refused = env.close(item)

    assert refused.returncode == 1, refused.stdout + refused.stderr
    for case in cases:
        bad = case["bad"]
        for line, _ in enumerate(case["source"].splitlines(), 1):
            prefix = f'{case["path"]}:{line} queries '
            if line in bad:
                assert prefix + bad[line] + "." in refused.stderr, refused.stderr
            else:
                assert prefix not in refused.stderr, refused.stderr
    assert "apps/api/app/core/retry_keys.py:" not in refused.stderr
    assert "Use the organisations service" in refused.stderr
    assert "Use the auth service" in refused.stderr
    assert "Use the catalog service" in refused.stderr
    assert "Use the core service" in refused.stderr
    assert not env.review_calls()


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
