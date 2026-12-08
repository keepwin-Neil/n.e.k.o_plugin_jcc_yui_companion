from collections import Counter

import pytest
from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.chase import chase_advice
from plugin.plugins.jcc_yui_companion.equipment import analyze as plan_equipment
from plugin.plugins.jcc_yui_companion.equipment_rules import BASIC, NORMAL, Item, item_supply
from plugin.plugins.jcc_yui_companion.personas import PERSONAS
from plugin.plugins.jcc_yui_companion.synergies import analyze as analyze_traits


@pytest.mark.parametrize(("persona", "limit"), [("original", 10), ("strategist", 6), ("reroll", 14)])
def test_chase_reserves_purchase_gold_and_respects_persona_limit(persona, limit):
    facts = {
        "round": "4-2", "gold": 60, "health": 55,
        "chase": {"champion": "弈子甲", "target_stars": 3, "match_gold_floor": 40, "opponents": 0},
    }
    pool = {"needed_for_target": 1, "remaining_at_most": 4, "cost": 4}
    result = chase_advice(facts, pool, {}, {"priority": "economy"}, persona=PERSONAS[persona])

    assert result["priority"] == "bounded_roll"
    assert result["stop_gold"] == 40
    assert result["reserve_for_purchases"] == 4
    assert result["spending_on_refreshes"] == 16
    assert result["first_search_gold"] == limit


def test_chase_holds_when_round_floor_leaves_no_gold_for_a_reroll():
    facts = {"gold": 45, "health": 55, "chase": {
        "champion": "弈子甲", "target_stars": 2, "gold_floor": 40, "match_gold_floor": 30,
    }}
    result = chase_advice(facts, {"needed_for_target": 1, "cost": 4}, {}, {"priority": "economy"})

    assert result["priority"] == "hold_gold"
    assert result["stop_gold"] == 40
    assert result["spending_on_refreshes"] == 1


def test_chase_stops_when_the_reported_pool_cannot_complete_the_upgrade():
    facts = {"chase": {"champion": "弈子甲", "target_stars": 3}}
    pool = {"needed_for_target": 2, "remaining_at_most": 1}
    assert chase_advice(facts, pool, {}, {"priority": "economy"})["priority"] == "stop_chasing"


def test_recipe_counts_duplicate_components_and_can_reuse_an_equipped_piece():
    glove = Item("拳套", BASIC, "", "", [])
    gloves = Item("合成拳套", NORMAL, "", "", [glove.name, glove.name])
    inventory = Counter()
    components = Counter({glove.name: 1})

    assert item_supply(gloves, inventory, components, [], True)[0] == "reference"
    assert item_supply(gloves, inventory, components, [glove], False) == ("craft", [glove.name], glove.name)


def test_equipment_planner_spends_each_component_at_most_once():
    season = Season("测试赛季", "19", "S20", "1.0", "", {
        "equipurl": "https://example.invalid/equip", "herourl": "https://example.invalid/hero",
    })
    data = {
        "herourl": {
            "101": {"name": "弈子甲", "price": 1, "heroType": 0, "showHeroTag": 1},
        },
        "equipurl": {
            "1": {"name": "腰带", "type": BASIC},
            "2": {"name": "锁子甲", "type": BASIC},
            "3": {"name": "斗篷", "type": BASIC},
            "4": {"name": "护甲甲", "type": NORMAL, "basicDesc": "护甲、生命上限", "synthesis1": 1, "synthesis2": 2},
            "5": {"name": "护甲乙", "type": NORMAL, "basicDesc": "魔法抗性、生命上限", "synthesis1": 1, "synthesis2": 3},
        },
    }
    facts = {
        "board": [{"name": "弈子甲", "equipment": [], "equipment_complete": True}],
        "components": ["腰带", "锁子甲", "斗篷"],
    }
    result, rules = plan_equipment(season, data, facts, {"champion": "弈子甲", "role": "tank"})

    assert rules["priority"] == "equipment_pick"
    assert len(result["actions"]) == 1
    assert result["actions"][0]["availability"] == "craft"
    assert "腰带" in result["actions"][0]["components_used"]


def test_traits_count_distinct_units_and_show_the_bench_upgrade():
    season = Season("测试赛季", "19", "S20", "1.0", "", {})
    heroes = {
        key: {"name": name, "species": 1, "heroType": 0, "showHeroTag": 1}
        for key, name in [("101", "弈子甲"), ("102", "弈子乙"), ("103", "弈子丙")]
    }
    data = {
        "herourl": heroes, "raceurl": {"1": {"name": "测试羁绊", "numList": "2|3", "desc2": "(2)效果二(3)效果三"}},
        "joburl": {},
    }
    facts = {
        "board": [{"name": "弈子甲", "stars": 1}, {"name": "弈子甲", "stars": 2}, {"name": "弈子乙"}],
        "board_complete": True, "bench": [{"name": "弈子丙"}], "open_slots": 1,
    }

    result = analyze_traits(season, data, facts)
    trait = result["traits"][0]
    assert (trait["count"], trait["active_tier"], trait["active_effect"]) == (2, 2, "效果二")
    assert result["bench_options"][0]["gains"] == [{
        "name": "测试羁绊", "from": 2, "to": 3, "unique": False,
        "previous_effect": "效果二", "new_effect": "效果三",
    }]


def test_star_based_trait_keeps_unknown_stars_as_a_range():
    season = Season("测试赛季", "19", "S20", "19.19.1", "", {})
    data = {
        "herourl": {"101": {"name": "弈子甲", "species": 1, "heroType": 0, "showHeroTag": 1}},
        "raceurl": {"1": {"name": "K/DA", "numList": "2|4", "prefix": "总星级"}},
        "joburl": {},
    }

    result = analyze_traits(season, data, {"board": [{"name": "弈子甲"}], "board_complete": True})
    trait = result["traits"][0]
    assert (trait["count"], trait["possible_count"], trait["possible_active_tier"]) == (1, 4, 4)
    assert result["has_uncertainty"] is True


@pytest.mark.parametrize("member", [
    {"name": "阿卡丽", "form": "K/DA"},
    {"name": "K/DA 阿卡丽"},
    {"name": "阿卡丽（K/DA）"},
])
def test_trait_counts_the_confirmed_form_with_official_name_suffixes(member):
    season = Season("棱彩音乐盛典", "19", "S20", "19.19.1", "", {})
    data = {
        "herourl": {
            "15550": {"name": "阿卡丽(K/DA)", "species": 507, "heroType": 0, "showHeroTag": 1},
            "15551": {"name": "阿卡丽(真实伤害)", "species": 512, "heroType": 0, "showHeroTag": 1},
        },
        "raceurl": {
            "507": {"name": "K/DA", "numList": "3|5", "prefix": "基于其总星级发布新歌"},
            "512": {"name": "真实伤害", "numList": "3|5"},
        },
        "joburl": {},
    }
    result = analyze_traits(season, data, {"board": [{**member, "stars": 3}], "board_complete": True})
    assert [(row["name"], row["count"], row["active_tier"]) for row in result["traits"]] == [("K/DA", 3, 3)]
    assert result["has_uncertainty"] is False
    unknown = analyze_traits(season, data, {"board": [{"name": "阿卡丽", "stars": 3}], "board_complete": True})
    assert {row["name"]: (row["count"], row["possible_count"]) for row in unknown["traits"]} == {
        "K/DA": (0, 3), "真实伤害": (0, 1),
    }
    assert unknown["has_uncertainty"] is True

    contradictory = analyze_traits(season, data, {
        "board": [{"name": "阿卡丽(K/DA)", "form": "真实伤害", "stars": 3}], "board_complete": True,
    })
    assert contradictory["has_uncertainty"] is True
    assert not any(row["active_tier"] for row in contradictory["traits"])
