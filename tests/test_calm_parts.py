"""New client apps receive the shared calm screen parts and restrained defaults."""
import re
from pathlib import Path

import pytest

from test_noscreens_starters import _assert_no_screens
from test_setup import _fresh_client

STORY = "FORGE-CALM-1"
STARTERS = pytest.mark.parametrize(
    "init_args", [("--starter",), ("--starter", "python")], ids=["react", "python"]
)

# Audit:
# 1. These checks protect the init contract for the new shared parts and the starter's written
#    visual rules.
# 2. They catch init omitting a component, a missing export, a new screen, or a style regression.
# 3. Closest: test_polish_parts.py::test_3_new_apps_have_shared_loading_empty_and_error_parts_and_a_rule_to_use_them
#    and test_noscreens_starters.py::test_1_a_new_app_has_no_screens_and_keeps_its_api. They do
#    not cover these components or the calm style rules, so this test owns that delivery contract.
# 4. No production seam is needed because forge init is the boundary under test.


def _new_app(repo, gh, tmp_path, init_args) -> Path:
    client, initialized = _fresh_client(repo, gh, tmp_path, *init_args)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    return client


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.platform
@STARTERS
def test_4_new_apps_receive_shared_record_and_form_parts_with_their_behavior_tests(
    repo, gh, tmp_path, init_args,
):
    client = _new_app(repo, gh, tmp_path, init_args)
    components = client / "libs/shared/ui/src/components"
    sources = {
        "record-list.tsx": ("RecordList",),
        "form-section.tsx": ("FormSection", "MoreDetails", "likelyDefaults", "rememberLastUsed"),
    }
    for filename, exports in sources.items():
        source = components / filename
        assert source.is_file(), source
        text = _read(source)
        for name in exports:
            assert re.search(rf"export\s+(?:function\s+{name}\b|\{{[^}}]*\b{name}\b)", text), (source, name)

    states = _read(components / "states.tsx")
    button = _read(components / "ui/button.tsx")
    table = _read(components / "ui/table.tsx")
    assert "useLoadingView" in states
    assert "pending" in button
    assert "TableNumberHead" in table and "TableNumberCell" in table
    assert "\u00a0" in _read(client / "libs/shared/util/src/format.ts")

    web_test = client / "apps/web/src/calm-parts.test.tsx"
    cases = _read(web_test)
    for outcome in ("seven-column list", "leaves them editable", "a field is invalid",
                    "its label and spinner", "at least 400 milliseconds", "within 200 milliseconds"):
        assert outcome in cases, outcome
    _assert_no_screens(client)


@pytest.mark.platform
@STARTERS
def test_5_new_apps_follow_the_starters_written_card_and_text_rules(repo, gh, tmp_path, init_args):
    client = _new_app(repo, gh, tmp_path, init_args)
    ui = client / "libs/shared/ui/src"
    card = _read(ui / "components/ui/card.tsx")
    assert not re.search(r"\bshadow(?:-[\w-]+)?\b", card), card

    for source in ui.rglob("*.tsx"):
        text = _read(source)
        assert not re.search(r"\b(font-semibold|font-bold|text-lg)\b", text), source

    states = _read(ui / "components/states.tsx")
    assert 'variant="icon"' not in states
