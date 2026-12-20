"""The waiting-list API ships to new apps."""
from pathlib import Path

import pytest

from test_setup import _fresh_client
from test_starter_tree import LIVE, _require_cases, live_python_run, live_run

STORY = "FORGE-AFTERDEMO-1"


@pytest.mark.platform
@pytest.mark.timeout(1800)
@pytest.mark.parametrize("starter", ["typescript", "python"])
def test_1_a_waiting_record_shows_in_the_persons_list(
    repo, gh, tmp_path, starter, tmp_path_factory,
):
    # Audit: init must deliver the notifications API files in either starter. Runtime behavior
    # belongs to the copied API cases; no existing init or API test covers this feature. These are the real Forge
    # boundaries, and no production seam is used.
    init_args = ("--starter", "python") if starter == "python" else ("--starter",)
    client, initialized = _fresh_client(repo, gh, tmp_path, *init_args)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    if starter == "python":
        api = client / "apps/api"
        assert (api / "app/notifications").is_dir()
        assert (api / "tests/test_notifications.py").is_file()
        migrations = api / "migrations/versions"
        assert any(
            path.is_file() and path.name.endswith("_notifications.py")
            for path in migrations.iterdir()
        )
        if LIVE:
            _require_cases(
                live_python_run(tmp_path_factory)["api"],
                ("test_a_person_sees_the_records_that_wait_for_them_with_a_count",),
            )
        return

    expected = (
        Path("apps/api/prisma/schema/notifications.prisma"),
        Path("apps/api/test/notifications.e2e-spec.ts"),
    )
    for relative in expected:
        assert (client / relative).is_file(), relative
    assert (client / "libs/notifications").is_dir()
    migrations = client / "apps/api/prisma/migrations"
    assert any(
        path.is_dir() and path.name.endswith("_notifications") and (path / "migration.sql").is_file()
        for path in migrations.iterdir()
    )

    if LIVE:
        _require_cases(live_run(tmp_path_factory)["api"], (
            "a person sees the records that wait for them, with a count",
        ))
