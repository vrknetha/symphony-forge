"""forge land <item> <item> closes and merges just those items and leaves the rest alone."""
import pytest

from test_close import env  # noqa: F401
from test_fix_when_the_installed_forge_differs_from_th import _calls, _uv
from test_upgrade_pending import OLD, _pin_old
from test_queue_land_all import _fix, _number, client  # noqa: F401
from test_train_land_all import _merge_heads, _ready, train  # noqa: F401

STORY = "FIX-FORGE-LAND-ALL-TAKES-EVERY-ITEM-IN-CLOSE"
pytestmark = pytest.mark.platform


def _submitted_heads_include_originals(env, heads, slugs):
    submitted = dict(_merge_heads(env))
    numbers = {_number(f"fix/{slug}") for slug in slugs}
    assert set(submitted) == numbers
    for slug in slugs:
        number = _number(f"fix/{slug}")
        assert env.repo.git("merge-base", heads[slug], submitted[number]) == heads[slug]


def test_1_two_named_items_are_closed_and_merged_and_the_third_is_left_alone(train, monkeypatch):
    env = train
    heads = _ready(env, monkeypatch, ("aa", "bb", "cc"))
    unknown = env.repo.forge("land", "aa", "nope")
    assert unknown.returncode == 1 and "nope" in unknown.stderr, unknown.stdout + unknown.stderr
    assert not env.gh_calls("pr", "merge")
    done = env.repo.forge("land", "aa", "bb", timeout=600)
    lines = done.stdout.splitlines()
    text = done.stdout + done.stderr
    assert done.returncode == 0, text
    assert "aa: Closing aa." in lines and "bb: Closing bb." in lines, text
    _submitted_heads_include_originals(env, heads, ("aa", "bb"))
    assert not any(line.startswith(("cc: ", "Starting cc.")) for line in lines), text
    assert not any(call[:2] == ["pr", "create"] and "forge-merge-train/" in " ".join(call)
                   for call in env.gh.calls()), text
    assert not any(call[:2] in (["run", "rerun"], ["workflow", "run"])
                   or call[:1] == ["api"] and "POST" in call for call in env.gh.calls()), text


def test_2_named_items_run_the_pinned_release(repo):
    log = _uv(repo)
    version = _pin_old(repo)
    ran = repo.forge("land", "aa", "bb")
    assert ran.stderr == f"Forge {version} is installed, but this repo pins {OLD}, so {OLD} runs through uv.\n"
    assert [call["args"][-3:] for call in _calls(log)] == [["land", "aa", "bb"]]


def test_3_a_named_batch_skips_an_earlier_merge_and_lands_the_remaining_item(train, monkeypatch):
    env = train
    heads = _ready(env, monkeypatch, ("aa",))
    merged = env.repo.forge("merge", "aa")
    assert merged.returncode == 0, merged.stdout + merged.stderr
    assert not env.repo.git("branch", "--list", "fix/aa")
    heads.update(_ready(env, monkeypatch, ("bb",), first=2))

    done = env.repo.forge("land", "aa", "bb", timeout=600)
    text = done.stdout + done.stderr
    assert done.returncode == 0, text
    assert "Left out aa: its pull request already merged." in done.stdout.splitlines(), text
    assert "bb merged." in done.stdout.splitlines(), text
    _submitted_heads_include_originals(env, heads, ("aa", "bb"))
