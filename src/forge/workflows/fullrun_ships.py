"""Shipped nightly full-suite fallback workflow owned by fullrun."""
from __future__ import annotations

import json
from pathlib import Path

from forge.workflows import repo_runtime as repo
from forge.workflows import resources

FALLBACK_PATH = resources.FALLBACK_PATH


def fallback_eligible(top: Path, cfg: dict) -> bool:
    return (repo.test_place(cfg) == "ci" and not cfg.get("full_suite_workflow")
            and not repo.sample_data(top, cfg))


def ships(top: Path, cfg: dict) -> dict[str, str]:
    if not fallback_eligible(top, cfg):
        return {FALLBACK_PATH: ""} if (top / FALLBACK_PATH).is_file() else {}
    template = resources.TEMPLATES / "nightly-fallback.yml"
    return {FALLBACK_PATH: template.read_text("utf-8").replace(
        "<runner>", json.dumps(cfg.get("runner", repo.DEFAULTS["runner"])))}
