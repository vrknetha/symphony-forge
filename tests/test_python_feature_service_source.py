"""A generated service carries changes made to the installed Projects starter."""

import json
import re
import shutil
from pathlib import Path

import pytest

from test_setup import _fresh_client

SOURCE = Path(__file__).resolve().parents[1] / "src"
SERVICE = Path("apps/api/app/projects/service.py")
STORY = "forge-maintains-the-python-projects-serv"


@pytest.mark.platform
def test_1_python_feature_uses_the_installed_projects_service(repo, gh, tmp_path):
    # Exercise the real command from a private copy of the package.
    client, initialized = _fresh_client(repo, gh, tmp_path, "--starter", "python")
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    installed = tmp_path / "installed"
    shutil.copytree(SOURCE / "forge", installed / "forge", ignore=shutil.ignore_patterns("__pycache__"))
    shim = repo.bin / "forge"
    shim.write_text(
        re.sub(
            r"(?m)^sys\.path\.insert\(0, .*\)$",
            lambda _: f"sys.path.insert(0, {json.dumps(installed.as_posix(), ensure_ascii=False)})",
            shim.read_text("utf-8"),
        ),
        "utf-8",
    )
    template = installed / "forge/templates/starter-python" / SERVICE
    template.write_text(
        template.read_text("utf-8").replace(
            "The project was not found.", "This project is no longer available."
        ),
        "utf-8",
    )

    result = repo.forge("task", "feature", "reviews", "--one", "review", "--field", "name:text", cwd=client)
    assert result.returncode == 0, result.stdout + result.stderr
    generated = (client / "apps/api/app/reviews/service.py").read_text("utf-8")
    assert "This review is no longer available." in generated
