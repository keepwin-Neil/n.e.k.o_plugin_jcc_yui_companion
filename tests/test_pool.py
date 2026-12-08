from dataclasses import replace

from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.pool import copy_estimate, holdings, report

SEASON = Season("棱彩音乐盛典", "19", "S20", "19.19.1", "", {"herourl": "https://example.invalid/heroes"})
TABLES = {
    "herourl": {
        "14557": {"name": "金克丝", "heroType": 0, "showHeroTag": 1, "price": 4},
        "24557": {"name": "金克丝", "heroType": 0, "showHeroTag": 1, "price": 4},
        "14558": {"name": "测试弈子", "heroType": 0, "showHeroTag": 1, "price": 4},
    },
}


def test_holdings_convert_stars_and_reject_contradictory_totals():
    assert holdings({"stars": [3, 2, 1], "copies": 13}) == (13, True)
    assert holdings({"stars": [3, 2, 1], "copies": 12}) == (None, False)
    assert copy_estimate(7, 4, 10, 3)["status"] == "inconsistent_counts"
    estimate = copy_estimate(7, 2, 10, 3)
    assert estimate["needed_for_target"] == 2
    assert estimate["remaining_at_most"] == 1
    assert estimate["enough_even_at_upper_bound"] is False


def test_published_pool_count_requires_matching_version_and_single_champion():
    args = {"champion": "金克丝", "cost": None, "own": 7, "opponents": 1,
            "starting_copies": None, "target_stars": 3}
    verified = report(SEASON, TABLES, **args)
    assert verified["starting_copies"] == 10 and verified["remaining_at_most"] == 2
    assert verified["catalog_by_cost"] == [{"cost": 4, "entries": 2}]
    unknown = report(replace(SEASON, version="19.19.2"), TABLES, **args)
    assert unknown["total_status"] == "unverified" and unknown["needed_for_target"] == 2
    assert "remaining_at_most" not in unknown and "season_release_notes" not in unknown
    other = report(SEASON, TABLES, **(args | {"champion": "测试弈子"}))
    assert other["starting_copies"] is None
    custom = report(SEASON, TABLES, **(args | {"starting_copies": 12}))
    assert custom["remaining_at_most"] == 4 and custom["total_basis"] == "玩家给出的基数"
