"""Copy the Python assistant storage template into a new client app."""

import shutil
from pathlib import Path

from assistant_copy import assistant_template, replace_once


def copy_assistant_python(app: Path) -> None:
    """Apply the Python README steps to an app created by ``forge init``."""
    skill = assistant_template(app, "python")

    api = app / "apps" / "api"
    shutil.copytree(
        skill / "apps" / "api" / "app" / "assistant", api / "app" / "assistant"
    )
    shutil.copyfile(
        skill / "apps" / "api" / "migrations" / "versions" / "20261106_assistant.py",
        api / "migrations" / "versions" / "20261106_assistant.py",
    )
    shutil.copyfile(
        skill / "apps" / "api" / "tests" / "test_assistant_chats.py",
        api / "tests" / "test_assistant_chats.py",
    )
    replace_once(
        api / "tests" / "test_module_schemas.py",
        "EXPECTED_TABLE_SCHEMAS = (\n",
        "EXPECTED_TABLE_SCHEMAS = (\n"
        '    "assistant.chat",\n'
        '    "assistant.checkpoint_blobs",\n'
        '    "assistant.checkpoint_migrations",\n'
        '    "assistant.checkpoint_writes",\n'
        '    "assistant.checkpoints",\n',
    )

    pyproject = api / "pyproject.toml"
    replace_once(
        pyproject,
        '    "mcp==2.3.0",',
        '    "mcp==2.3.0",\n    "langgraph-checkpoint-postgres==3.2.0",',
    )
    replace_once(
        pyproject,
        "[tool.mypy]\n",
        "[[tool.importlinter.contracts]]\n"
        'name = "assistant internals"\n'
        'type = "protected"\n'
        'protected_modules = ["app.assistant.*"]\n'
        'allowed_importers = ["app.assistant"]\n'
        'broken_contract_guidance = "Use the assistant public service."\n\n'
        "[tool.mypy]\n",
    )

    migration_env = api / "migrations" / "env.py"
    replace_once(
        migration_env,
        "from alembic import context\n",
        "from alembic import context\n"
        "from alembic.runtime.environment import NameFilterParentNames, NameFilterType\n",
    )
    replace_once(
        migration_env,
        "import app.auth\n",
        "import app.assistant\nimport app.auth\n",
    )
    replace_once(
        migration_env,
        "def run_migrations_offline() -> None:\n",
        "def include_name(\n"
        "    name: str | None,\n"
        "    type_: NameFilterType,\n"
        "    parent_names: NameFilterParentNames,\n"
        ") -> bool:\n"
        "    return not (\n"
        '        type_ == "table"\n'
        '        and parent_names.get("schema_name") == "assistant"\n'
        "        and name\n"
        "        in {\n"
        '            "checkpoints",\n'
        '            "checkpoint_blobs",\n'
        '            "checkpoint_writes",\n'
        '            "checkpoint_migrations",\n'
        "        }\n"
        "    )\n\n\n"
        "def run_migrations_offline() -> None:\n",
    )
    replace_once(
        migration_env,
        "\n        include_schemas=True,\n",
        "\n        include_schemas=True,\n        include_name=include_name,\n",
    )
    replace_once(
        migration_env,
        "\n            include_schemas=True,\n",
        "\n            include_schemas=True,\n            include_name=include_name,\n",
    )

    main = api / "app" / "main.py"
    replace_once(
        main,
        "from app.auth import router as auth_router\n",
        "from app.assistant import assistant_lifespan\n"
        "from app.auth import router as auth_router\n",
    )
    replace_once(
        main,
        "        async with manager.run():\n            yield\n",
        "        async with assistant_lifespan(\n"
        "            session_factory, settings.database_url, settings.app_env\n"
        "        ) as checkpoints:\n"
        "            application.state.assistant_checkpoints = checkpoints\n"
        "            async with manager.run():\n"
        "                yield\n",
    )
