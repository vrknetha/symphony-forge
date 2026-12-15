"""forge read accepts a trailing full stop on Design: none (<why>). while refusing invalid forms."""
from __future__ import annotations

import re

from test_story import DOC, new_story, setup

STORY = "fix-design-none-trailing-period"


def test_1_design_none_accepts_trailing_full_stop_and_refuses_invalid_forms(repo):
    setup(repo)
    folder = new_story(repo, "SHOP")
    doc = folder / "plans/SHOP.md"

    def write_design(design_block: str) -> None:
        doc.write_text(re.sub(r"Design: .*", design_block, DOC), encoding="utf-8")

    refused_cases = [
        "Design: none",
        "Design: none.",
        "Design: none ()",
        "Design: none ().",
        "Design: none (   ).",
        "Design: none (only a label changes) extra",
        "Design: none (only a label changes). extra",
        "Design: none (only a label changes)..",
        "Design: none (copy only). See issue (#264).",
        "Design: none (). See issue (#264).",
        "Design: none (copy only) (extra)",
        "Design: none (first).\nDesign: none (second).",
        f"Design: docs/design/baskets/ ({'0' * 40})\nDesign: none (only a label changes).",
    ]
    for case in refused_cases:
        write_design(case)
        refused = repo.forge("read", "SHOP")
        assert refused.returncode == 1, f"{case!r}: {refused.stdout}{refused.stderr}"
        assert "reason" in refused.stderr and "Next:" in refused.stderr, f"{case!r}: {refused.stderr}"

    for valid in (
        "Design: none (only a label changes).",
        "Design: none (only a label changes)",
        "Design: none (copy tweak (footer) only).",
    ):
        write_design(valid)
        read = repo.forge("read", "SHOP")
        assert read.returncode == 0, f"{valid!r}: {read.stdout}{read.stderr}"
