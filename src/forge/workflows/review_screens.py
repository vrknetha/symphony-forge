"""Collect screenshots for the commit that close sends to review."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import zipfile
import zlib
from pathlib import Path
from typing import Any

from forge import repo
from forge.workflows import merge_checks, prcheck, ui_checks


def enabled(top: Path, cfg: dict[str, Any], head: str, files: list[str], *,
            check_required=None) -> bool:
    if (cfg["repo"] != "client" or cfg["test_place"] != "ci" or "tests" not in cfg["checks"]
            or not ui_checks.screen_change(top, files)):
        return False
    required = check_required(top, repo.default_branch(top), head) if check_required is not None else None
    if required is not None and "tests" not in required:
        return False
    workflow = repo.read_blob(top, f"{head}:{prcheck.WORKFLOW_PATH}") or ""
    _, _, content = workflow.partition("\n")
    marker, _, body = content.partition("\n")
    return (marker == prcheck.workflow_digest(body) and "      - name: Upload render screenshots\n" in body
            and "          name: forge-screens-" in body)


def local(top: Path, head: str) -> tuple[Path, ...]:
    folder = top / ".forge" / "screens"
    if not folder.is_dir() or folder.resolve() != top.resolve() / ".forge" / "screens":
        return ()
    committed = int(repo.git("log", "-1", "--format=%ct", head, cwd=top))
    return tuple(path for path in sorted(folder.glob("*.png"))
                 if not path.is_symlink() and path.is_file() and path.stat().st_mtime > committed)


def download(top: Path, item: str, number: int, head: str, run: dict[str, Any], folder: Path) -> tuple[Path, ...]:
    """An expired or missing upload never invalidates passing tests."""
    try:
        result = repo.run("gh", "pr", "view", str(number), "--json", "number,headRefOid,baseRefOid",
                          cwd=top, timeout=60)
        pr = json.loads(result.stdout) if not result.returncode else None
        if (not isinstance(pr, dict) or pr.get("number") != number or pr.get("headRefOid") != head
                or not pr.get("baseRefOid") or not run.get("run_attempt")):
            return ()
        prefix = f"forge-screens-{number}-{head}-{pr['baseRefOid']}-{run['run_attempt']}-"
        uploads = merge_checks._ask(top, item, ".artifacts",
                              f"repos/{{owner}}/{{repo}}/actions/runs/{run['id']}/artifacts?per_page=100")
    except (repo.Refused, ValueError, subprocess.TimeoutExpired):
        return ()
    images = []
    for upload in uploads:
        name = upload.get("name", "")
        if (upload.get("expired") or not isinstance(upload.get("id"), int)
                or not re.fullmatch(re.escape(prefix) + r"[1-9]\d*", name)):
            continue
        # The shared text runner decodes stdout. Stream this binary response to a temporary file.
        with (folder / "screens.zip").open("w+b") as archive:
            try:
                subprocess.run([shutil.which("gh") or "gh", "api",
                                f"repos/{{owner}}/{{repo}}/actions/artifacts/{upload['id']}/zip"],
                               cwd=top, stdout=archive, stderr=subprocess.DEVNULL, check=True, timeout=60)
                with zipfile.ZipFile(archive) as files:
                    for entry in files.infolist():
                        # checkScreen writes flat names. Never extract arbitrary archive paths.
                        if not re.fullmatch(r"[^/\\:\x00-\x1f]+\.png", entry.filename):
                            continue
                        path = folder / entry.filename
                        if path.exists():
                            path = folder / f"{name.removeprefix(prefix)}-{entry.filename}"
                        with files.open(entry) as source:
                            signature = source.read(8)
                            if signature != b"\x89PNG\r\n\x1a\n":
                                continue
                            with path.open("xb") as image:
                                image.write(signature)
                                shutil.copyfileobj(source, image)
                        images.append(path)
            except (OSError, subprocess.SubprocessError, zipfile.BadZipFile, zlib.error, RuntimeError):
                continue
    return tuple(images)
