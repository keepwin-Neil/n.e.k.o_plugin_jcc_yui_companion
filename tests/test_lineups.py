import json

from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.catalogue_entries import name_key_for
from plugin.plugins.jcc_yui_companion.lineups import fit_lineups, lineup_records


def test_lineup_prefers_owned_carry_limits_results_and_spends_components_once():
    season = Season("棱彩音乐盛典", "19", "S20", "19.19.1", "", {"lineup": "https://example.invalid/lineups"})
    heroes = {"101": {"name": "莫德凯撒"}, "102": {"name": "金克丝"}, "103": {"name": "凯尔"}}
    gear = {
        "1": {"name": "无用大棒"},
        "2": {"name": "反曲之弓"},
        "3": {"name": "拳套"},
        "4": {"name": "鬼索的狂暴之刃", "synthesis1": 1, "synthesis2": 2},
        "5": {"name": "珠光护手", "synthesis1": 1, "synthesis2": 3},
    }
    guides = {
        hero_id: {"detail": json.dumps({"line_name": name, "hero_location": [{
            "hero_id": hero_id, "equipment_id": "4,5", "is_carry_hero": True,
        }]})}
        for hero_id, name in (("102", "攻略甲"), ("103", "攻略乙"), ("101", "攻略丙"))
    }
    guides["invalid"] = {"detail": "invalid JSON"}
    records = lineup_records(guides, heroes, gear, season)

    assert len(records) == 3
    fits = fit_lineups(records, gear, {
        "units": ["铁男"], "components": ["大棒", "弓", "拳套"],
    }, name_key=name_key_for(season))
    assert len(fits) == 2
    best = fits[0]["fit"]
    assert best["carry"] == "莫德凯撒" and best["carry_in_hand"] is True
    assert [item["item"] for item in best["craftable_items"]] == ["鬼索的狂暴之刃"]
    assert best["unconfirmed_items"] == ["珠光护手"]
