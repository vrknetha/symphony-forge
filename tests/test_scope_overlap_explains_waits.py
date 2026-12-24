"""Independent test paths do not block parts; production overlaps explain the wait.

Authoring gate: real task admission protects both contracts. The old prefix rule
blocks test folders and hides production paths. Existing start tests cover only
production overlaps and do not assert their explanation. No production seam is needed.
"""
import pytest

from test_task import DOC, story
from test_story import DOC as PLAN, new_story, setup

STORY = "FIX-A-FOLDER-IN-SCOPE-SUCH-AS-A-TEST-FOLDER"
pytestmark = pytest.mark.platform


def _prepare(repo):
    version = repo.forge("--version").stdout.split()[-1]
    repo.write("forge.toml", f'version = "{version}"\n')
    repo.git("add", "-A")
    repo.git("commit", "-qm", "Configure the client")
    repo.git("push", "-q", "origin", "main")


@pytest.mark.parametrize("folder, adopted", [("tests", False), ("pkg/test", False),
                                             ("pkg/__tests__", False), ("pkg/spec", False)])
def test_1_shared_test_paths_do_not_delay_parts(repo, folder, adopted):
    _prepare(repo)
    doc = DOC.replace("`src/api/**`", f"`{folder}/`").replace(
        "`src/**/routes/*`", f"`{folder}/test_routes.py`")
    story(repo, doc=doc, approved=doc)
    first = repo.forge("task", "start", "BOARD/API")
    assert first.returncode == 0, first.stdout + first.stderr
    story(repo, doc=doc, approved=doc, key="OTHER")
    second = repo.forge("task", "start", "OTHER/ROUTES")
    assert second.returncode == 0, second.stdout + second.stderr


@pytest.mark.parametrize("scope, shared, adopted", [("src/**/routes/*", "src/api/", False),
                                                    ("**/*.py", "**/*.py", False)])
def test_2_real_scope_overlap_refusal_names_the_path(repo, scope, shared, adopted):
    _prepare(repo)
    story(repo)
    first = repo.forge("task", "start", "BOARD/API")
    assert first.returncode == 0, first.stdout + first.stderr
    doc = DOC.replace("`src/**/routes/*`", f"`{scope}`")
    story(repo, doc=doc, approved=doc, key="OTHER")
    refused = repo.forge("task", "start", "OTHER/ROUTES")
    assert refused.returncode == 1, refused.stdout + refused.stderr
    # Another story must merge first; its review no longer permits stacking.
    assert (f"OTHER/ROUTES is waiting for BOARD/API on {shared}."
            in refused.stderr)
    assert f"Scope overlap: {shared}." in refused.stderr


def test_3_plan_read_accepts_parts_that_share_only_a_test_folder(repo):
    # Planning is a separate gate before admission: an already-approved story
    # cannot expose a stale plan checker. The real read owns this contract.
    # Only the third-party reader is stubbed; no production seam is needed.
    setup(repo)
    top = new_story(repo, "SHOP")
    doc = PLAN.replace("`src/basket.py`", "`tests/`").replace(
        "`src/page.py`", "`tests/test_page.py`").replace("| SAVE | yes |", "| none | yes |")
    (top / "plans/SHOP.md").write_text(doc, encoding="utf-8")
    read = repo.forge("read", "SHOP")
    assert read.returncode == 0, read.stdout + read.stderr
    assert "found nothing" in read.stdout


def test_4_bold_label_and_brace_lists_in_scope_extract_only_real_paths(repo):
    _prepare(repo)
    story(repo)
    first = repo.forge("task", "start", "BOARD/API")
    assert first.returncode == 0, first.stdout + first.stderr

    other_doc = (
        DOC.replace(
            "| PAGE | The page | The board page | 1 | `web/board.py`, `web/templates/` | `tests/test_board.py` | none | yes |",
            "| PAGE | The page | The board page | 1 | **4 production files**. `pkg/a/schema/{x,y,z}.ts`, `pkg/a/index.ts` | `tests/test_board.py` | none | yes |",
        )
        .replace(
            "| HELP | The help | A help line | 1 | `web/help.py` | `tests/test_help.py` | none | no |",
            "| HELP | The help | A help line | 1 | **2 production files**. `src/api/{routes,handlers}.ts` | `tests/test_help.py` | none | no |",
        )
    )
    story(repo, doc=other_doc, approved=other_doc, key="OTHER")

    # Leading bold label does not falsely overlap BOARD/API (src/api/**).
    started = repo.forge("task", "start", "OTHER/PAGE")
    assert started.returncode == 0, started.stdout + started.stderr

    # A real overlap with a bold label and brace list names the expanded path, not the bold label.
    blocked_api = repo.forge("task", "start", "OTHER/HELP")
    assert blocked_api.returncode == 1, blocked_api.stdout + blocked_api.stderr
    assert "Scope overlap: src/api/routes.ts" in blocked_api.stderr, blocked_api.stderr
    assert "**2 production files**" not in blocked_api.stderr, blocked_api.stderr

    # Brace expansion preserves the folder prefix on middle entries (y.ts -> pkg/a/schema/y.ts).
    third_doc = (
        DOC.replace("`web/help.py`", "`pkg/a/schema/y.ts`")
        .replace("`web/board.py`, `web/templates/`", "**Backend**. pkg/other.ts")
        .replace("`web/templates/board.html`", "**Web**. pkg/web/a.ts, **API**. src/api/b.ts")
        .replace("`src/**/routes/*`", "src/other/**, src/api/**")
        .replace("`src/api/**`", "`pkg/x.ts`, src/api/mixed.ts")
    )
    story(repo, doc=third_doc, approved=third_doc, key="THIRD")
    blocked_brace = repo.forge("task", "start", "THIRD/HELP")
    assert blocked_brace.returncode == 1, blocked_brace.stdout + blocked_brace.stderr
    assert "OTHER/PAGE" in blocked_brace.stderr, blocked_brace.stderr
    assert "Scope overlap: pkg/a/schema/y.ts." in blocked_brace.stderr, blocked_brace.stderr

    # One-word bold label on a plain path does not falsely overlap BOARD/API.
    plain_bold = repo.forge("task", "start", "THIRD/PAGE")
    assert plain_bold.returncode == 0, plain_bold.stdout + plain_bold.stderr

    # Multiple one-word bold labels, unbackticked ** globs, and mixed backticked cells keep every real path.
    for part, expected in (("THIRD/STYLE", "src/api/b.ts"), ("THIRD/ROUTES", "src/api/"), ("THIRD/API", "src/api/mixed.ts")):
        blocked = repo.forge("task", "start", part)
        assert blocked.returncode == 1, (part, blocked.stdout + blocked.stderr)
        assert f"Scope overlap: {expected}" in blocked.stderr, (part, blocked.stderr)

    # Colon/dash punctuation, commas inside bold labels, and backticked **/folder/** globs preserve real paths.
    zeta_doc = (
        DOC.replace("`web/help.py`", "**Backend**: `src/api/colon.ts`")
        .replace("`web/board.py`, `web/templates/`", "**Frontend** - `pkg/a/schema/x.ts`")
        .replace("`web/templates/board.html`", "`**/migrations/**`")
        .replace("`src/**/routes/*`", "**2 production files, 1 test**. `pkg/comma/clean.ts`")
        .replace("`src/api/**`", "**2 production files, 1 test**. `src/api/comma.ts`")
    )
    story(repo, doc=zeta_doc, approved=zeta_doc, key="ZETA")
    # Bold label with a comma must not leak a leading-wildcard fragment or lose the real path.
    comma_ok = repo.forge("task", "start", "ZETA/ROUTES")
    assert comma_ok.returncode == 0, comma_ok.stdout + comma_ok.stderr
    for part, expected in (("ZETA/HELP", "src/api/colon.ts"), ("ZETA/PAGE", "pkg/a/schema/x.ts"), ("ZETA/API", "src/api/comma.ts")):
        blocked = repo.forge("task", "start", part)
        assert blocked.returncode == 1, (part, blocked.stdout + blocked.stderr)
        assert f"Scope overlap: {expected}" in blocked.stderr, (part, blocked.stderr)
    # `**/migrations/**` must survive cell_list intact (not become empty) and overlap BOARD/API.
    glob_blocked = repo.forge("task", "start", "ZETA/STYLE")
    assert glob_blocked.returncode == 1, glob_blocked.stdout + glob_blocked.stderr
    assert "Scope overlap: **/migrations/**" in glob_blocked.stderr, glob_blocked.stderr
