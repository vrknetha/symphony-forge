from test_story import DOC, new_story, setup

STORY = "forge-reads-the-s-in-start-conditions-as"


def test_1_cold_reads_report_an_invalid_after_cell_and_warn_referring_plans(repo):
    setup(repo, keys=("SHOP", "TURN-1", "CART-1"))
    shop = new_story(repo, "SHOP")
    (shop / "plans/SHOP.md").write_text(
        DOC.replace("| none | no |", "| Start conditions | no |"), encoding="utf-8")
    rejected = repo.forge("read", "SHOP")

    for key in ("TURN-1", "CART-1"):
        tree = new_story(repo, key)
        (tree / f"plans/{key}.md").write_text(
            DOC.replace("| none | no |", "| SHOP/SAVE | no |"), encoding="utf-8")
        read = repo.forge("read", key)
        assert read.returncode == 0, read.stdout + read.stderr
        assert f"cold read of plans/{key}.md found nothing" in read.stdout
        assert "Warning:" in read.stderr and "could not read After dependency SHOP/SAVE" in read.stderr, read.stderr

    assert rejected.returncode == 1
    assert "plans/SHOP.md is malformed" in rejected.stderr
    assert "Tasks row SAVE" in rejected.stderr
    assert "After cell" in rejected.stderr and "Start conditions" in rejected.stderr
