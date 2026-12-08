from plugin.plugins.jcc_yui_companion.augments import resolve_option, selection_rules
from plugin.plugins.jcc_yui_companion.catalogue_entries import Record
from plugin.plugins.jcc_yui_companion.personas import PERSONAS

SOURCE = "https://example.invalid/augments"


def test_augment_requires_effect_or_rarity_for_same_name_variants():
    entries = [
        Record("augment", "盲盒 II", SOURCE, {"rarity": "金色", "effect": "获得1件装备。"}),
        Record("augment", "盲盒 II", SOURCE, {"rarity": "金色", "effect": "获得2件装备。"}),
    ]
    assert len(resolve_option({"name": "盲盒 II"}, entries, False)["variants"]) == 2
    confirmed = resolve_option({"name": "盲盒 II", "effect": "获得2件装备。"}, entries, False)
    assert confirmed["effect"] == "获得2件装备。"
    assert confirmed["effect_source"] == "金铲铲官网"
    stale = resolve_option({"name": "盲盒 II", "effect": "获得2件装备。"}, entries, True)
    assert stale["effect_source"] == "上次查询"


def test_augment_compares_known_options_without_recommending_the_unverified_one():
    entries = [
        {"name": "未知强化"},
        {"name": "应急护盾", "effect": "你的弈子获得护盾和护甲。"},
        {"name": "耐心学习", "effect": "几个回合后获得金币。"},
    ]
    rules = selection_rules({"entries": entries}, {"round": "4-2", "health": 16})
    assert rules["priority"] == "augment_pick"
    assert rules["option"] == "应急护盾"
    assert rules["partial_panel"] and rules["unresolved_options"] == ["未知强化"]
    assert rules["option_index"] == 2


def test_augment_reroll_persona_breaks_ties_only_when_panel_and_context_support_it():
    entries = [
        {"name": "即时刷新", "effect": "获得3次免费刷新。"},
        {"name": "即时金币", "effect": "获得4金币。"},
        {"name": "即时经验", "effect": "获得4经验值。"},
    ]
    facts = {"round": "3-2", "health": 75}
    original = selection_rules({"entries": entries}, facts)
    assert original["priority"] == "compare_augments"
    assert "option_index" not in original
    reroll = PERSONAS["reroll"]
    assert selection_rules({"entries": entries}, facts, persona=reroll)["option"] == "即时刷新"
    assert selection_rules({"entries": entries, "stale": True}, facts, persona=reroll)["priority"] == "compare_augments"
    pressured = selection_rules({"entries": entries}, {**facts, "health": 15}, persona=reroll)
    assert pressured["priority"] == "compare_augments"
