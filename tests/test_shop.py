import asyncio
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.knowledge import hero_records
from plugin.plugins.jcc_yui_companion.pool import report
from plugin.plugins.jcc_yui_companion.reference_queries import ReferenceQueries
from plugin.plugins.jcc_yui_companion.shop import compare_turn, completing_offers, price_offers

SAVE = {"priority": "save"}


def test_shop_counts_neither_same_name_wrong_form_nor_unconfirmed_price_as_a_match():
    facts = {
        "gold": 30,
        "chase": {"champion": "金克丝", "target_stars": 3, "own": 7, "gold_floor": 20},
        "shop": [{"name": "金克丝", "cost": 4}, {"name": "金克丝", "cost": 4, "form": "另一形态"}],
    }
    assert completing_offers(facts) == []
    facts["shop"].append({"name": "金克丝"})
    priced = price_offers(completing_offers(facts), {})
    assert priced[0]["cost"] is None
    assert compare_turn(facts, {}, priced, SAVE, SAVE)["priority"] == "clarify"


def test_shop_estimates_the_cheapest_confirmed_pair_and_respects_the_gold_floor():
    facts = {
        "gold": 30,
        "chase": {"champion": "金克丝", "target_stars": 3, "own": 7, "gold_floor": 20},
        "shop": [{"name": "金克丝"}, {"name": "金克丝", "cost": 5}, {"name": "金克丝", "cost": 3}],
    }
    priced = price_offers(completing_offers(facts), {"金克丝": 4})
    result = compare_turn(facts, {}, priced, SAVE, SAVE)
    assert (result["priority"], result["copies_to_buy"], result["estimated_spend_gold"]) == ("buy_upgrade", 2, 7)
    assert "spend_gold" not in result
    assert compare_turn({**facts, "gold": 26}, {}, priced, SAVE, SAVE)["priority"] == "clarify"

    facts["shop"] = [{"name": "金克丝", "cost": 4}, {"name": "金克丝", "cost": 4}]
    priced = price_offers(completing_offers(facts), {"金克丝": 1})
    assert compare_turn(facts, {}, priced, SAVE, SAVE)["spend_gold"] == 8
    assert compare_turn({**facts, "gold": 27}, {}, priced, SAVE, SAVE)["priority"] == "hold_shop_offer"


def test_shop_estimate_and_guide_use_the_same_one_star_cost_tier():
    season = Season("测试赛季", "19", "S20", "19.19.1", "", {"herourl": "https://example.invalid/heroes"})
    rows = {
        "17550": {"name": "纳什男爵", "heroType": 0, "showHeroTag": 1, "price": 5, "sellPrice": 7},
        "27550": {"name": "纳什男爵", "heroType": 0, "showHeroTag": 1, "price": 5, "sellPrice": 20},
    }
    data = {"herourl": rows}
    args = {"champion": "纳什男爵", "cost": None, "own": None, "opponents": None,
            "starting_copies": None, "target_stars": None}
    refs = ReferenceQueries(Mock())
    refs.catalogue.tables = AsyncMock(return_value=(season, data, {"stale": False}))

    assert report(season, data, **args)["cost"] == 7
    assert hero_records(rows, {}, season, 2)[0].facts["cost"] == 7
    assert asyncio.run(refs.shop_prices({"纳什男爵"})) == {"纳什男爵": 7}
    refs.catalogue.tables.return_value = (season, data, {"stale": True})
    assert asyncio.run(refs.shop_prices({"纳什男爵"})) == {}


def test_shop_prefers_current_carry_under_pressure_while_preserving_the_budget():
    facts = {
        "round": "4-2", "health": 14, "gold": 12,
        "targets": ["主C"], "pairs": ["主C", "临时一费"],
        "board": [{"name": "主C", "equipment": ["一件成装"]}],
        "shop": [{"name": "临时一费", "cost": 1}, {"name": "主C", "cost": 4}],
    }
    offers = price_offers(completing_offers(facts), {})
    assert compare_turn(facts, {}, offers, SAVE, {"priority": "survive"})["champion"] == "主C"
    affordable = {**facts, "chase": {"gold_floor": 10}}
    assert compare_turn(affordable, {}, offers, SAVE, {"priority": "survive"})["champion"] == "临时一费"


def test_shop_finds_a_confirmed_same_form_upgrade_without_mixing_offers():
    facts = {
        "gold": 28, "pairs": ["阿卡丽"],
        "board": [{"name": "阿卡丽", "form": "K/DA"}],
        "bench": [{"name": "阿卡丽", "form": "K/DA"}],
        "shop": [
            {"name": "阿卡丽", "form": "真实伤害", "cost": 3},
            {"name": "阿卡丽", "form": "K/DA", "cost": 4},
            {"name": "阿卡丽", "cost": 1},
        ],
    }
    offers = price_offers(completing_offers(facts), {})
    assert len(offers) == 1 and offers[0]["cost"] == 4
    advice = compare_turn(facts, {}, offers, SAVE, {"priority": "survive"})
    assert advice["form"] == "K/DA"
    assert "K/DA 阿卡丽" in advice["next"]

    facts["bench"] = [{"name": "阿卡丽", "form": "真实伤害"}]
    assert completing_offers(facts) == []


def test_shop_can_count_two_explicit_one_star_copies_and_asks_for_the_actual_price():
    unit = {"name": "阿卡丽", "form": "K/DA", "stars": 1}
    facts = {"gold": 25, "bench": [unit, unit.copy()], "shop": [{"name": "阿卡丽", "form": "K/DA"}]}
    offers = price_offers(completing_offers(facts), {"阿卡丽": 4})
    advice = compare_turn(facts, {}, offers, SAVE, SAVE)
    assert advice["priority"] == "clarify"
    assert "K/DA 阿卡丽" in advice["question"]


def test_shop_matches_suffix_and_separate_form_without_mixing_the_other_variant():
    facts = {
        "gold": 28,
        "board": [{"name": "阿卡丽(K/DA)", "stars": 1}],
        "bench": [{"name": "阿卡丽", "form": "K/DA", "stars": 1}],
        "shop": [
            {"name": "阿卡丽（真实伤害）", "cost": 1},
            {"name": "阿卡丽", "form": "K/DA", "cost": 5},
            {"name": "阿卡丽(K/DA)", "form": "真实伤害", "cost": 2},
        ],
    }
    offers = price_offers(completing_offers(facts), {})
    offer, = offers
    assert (offer["name"], offer["form"], offer["cost"]) == ("阿卡丽", "K/DA", 5)
    advice = compare_turn(facts, {}, offers, SAVE, {"priority": "survive"})
    assert advice["spend_gold"] == 5 and "就在场上" in advice["reason"]

    facts["shop"] = [{"name": "阿卡丽(K/DA)"}]
    offers = price_offers(completing_offers(facts), {"阿卡丽": 5})
    assert offers[0]["cost"] is None
    assert compare_turn(facts, {}, offers, SAVE, SAVE)["priority"] == "clarify"
