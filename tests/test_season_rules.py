from dataclasses import replace

from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.catalogue_entries import name_key_for
from plugin.plugins.jcc_yui_companion.equipment import analyze as plan_equipment
from plugin.plugins.jcc_yui_companion.equipment_rules import NORMAL
from plugin.plugins.jcc_yui_companion.knowledge import reference_records
from plugin.plugins.jcc_yui_companion.synergies import analyze as analyze_traits

SEASON = Season("棱彩音乐盛典", "19", "S20", "19.19.1", "", {
    "equipurl": "https://example.invalid/items", "herourl": "https://example.invalid/heroes",
})


def test_guest_variants_and_multi_slot_logic_are_scoped_to_the_verified_patch():
    data = {
        "herourl": {
            "101": {"name": "娑娜", "species": 1, "heroType": 0, "showHeroTag": 1},
            "102": {"name": "纳什男爵", "species": "3|4", "heroType": 0, "showHeroTag": 1},
            "103": {"name": "测试弈子", "species": 4, "heroType": 0, "showHeroTag": 1},
        },
        "raceurl": {
            "1": {"name": "音乐总监", "prefix": "选择一支要客串的乐队。", "numList": "1"},
            "2": {"name": "K/DA", "prefix": "根据总星级计数", "numList": "2|4"},
            "3": {"name": "一只怪乐团", "prefix": "占用2个弈子栏位。", "numList": "1"},
            "4": {"name": "测试羁绊", "numList": "2"},
        },
        "joburl": {},
    }
    facts = {
        "board": [{"name": "娑娜", "stars": 2, "form": "K/DA"}, {"name": "测试弈子"}],
        "bench": [{"name": "纳什男爵"}], "open_slots": 1, "board_complete": True,
    }
    verified = analyze_traits(SEASON, data, facts)
    guest = next(trait for trait in verified["traits"] if trait["name"] == "K/DA")
    assert (guest["count"], guest["count_basis"]) == (2, "星级总和")
    assert verified["bench_options"] == []

    unverified = analyze_traits(replace(SEASON, version="19.19.2"), data, facts)
    assert not any(trait["name"] == "K/DA" for trait in unverified["traits"])
    assert unverified["has_uncertainty"] is True
    assert unverified["bench_options"] == []
    assert unverified["notes"] == ["这个版本的特殊羁绊计数还待核对，请以游戏羁绊栏为准。"]


def test_equipment_canonical_names_and_mana_recommendations_follow_version():
    data = {
        "herourl": {"101": {"name": "莫德凯撒", "heroType": 0, "showHeroTag": 1, "price": 3, "maxMP": 40}},
        "equipurl": {"1": {"name": "朔极之矛", "type": NORMAL, "basicDesc": "法力回复"}},
    }
    facts = {
        "board": [{"name": "铁男", "equipment": [], "equipment_complete": True}],
        "items": ["青龙刀"],
    }
    request = {"champion": "铁男", "options": ["青龙刀"]}
    verified, _ = plan_equipment(SEASON, data, facts, request)
    assert verified["actions"][0]["item"] == "朔极之矛"
    assert "帮助更频繁施法" in verified["actions"][0]["reasons"]
    old_key = name_key_for(SEASON)
    assert old_key("青龙刀") == old_key("朔极之矛")
    with_alias = reference_records("equipment", data, SEASON, None)[0]
    assert with_alias.score("青龙刀") == 3

    unknown = replace(SEASON, version="19.19.2")
    no_alias = reference_records("equipment", data, unknown, None)[0]
    assert no_alias.score("青龙刀") == 0
    reference, rules = plan_equipment(unknown, data, {}, {"champion": "莫德凯撒", "options": ["朔极之矛"]})
    assert reference["comparisons"][0]["item"] == "朔极之矛"
    assert "帮助更频繁施法" not in reference["comparisons"][0]["reasons"]
    assert rules["priority"] == "equipment_reference"


def test_two_wearers_with_the_same_emblem_still_count_as_two_units():
    data = {
        "herourl": {
            key: {"name": name, "species": 1, "heroType": 0, "showHeroTag": 1}
            for key, name in (("101", "甲"), ("102", "乙"))
        },
        "raceurl": {"1": {"name": "原有羁绊", "numList": "2"}, "2": {"name": "测试羁绊", "numList": "2"}},
        "joburl": {},
        "equipurl": {"10": {"name": "测试羁绊纹章", "fetterID": 2}},
    }
    result = analyze_traits(SEASON, data, {
        "board": [{"name": name, "emblems": ["测试羁绊纹章"]} for name in ("甲", "乙")],
        "board_complete": True,
    })
    assert {row["name"]: row["count"] for row in result["traits"]} == {"原有羁绊": 2, "测试羁绊": 2}
