from dataclasses import replace

from plugin.plugins.jcc_yui_companion.augment_pool import report, reports_from_observations
from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.catalogue_entries import Record

VERIFIED = Season("棱彩音乐盛典", "19", "S20", "19.19.1", "", {})
SOURCE = "https://example.invalid/augments"
RECORDS = [
    Record("augment", name, SOURCE, {"rarity": tier, "effect": effect})
    for name, tier, effect in [
        ("金蛋", "棱彩", "等待数回合后孵化。"),
        ("存心失利", "金色", "获得金币。"),
        ("高级贷款+", "银色", "下一次强化变为棱彩。"),
        ("珠光莲花 I", "银色", "提供技能暴击。"),
    ]
]


def ask(season=VERIFIED, round_="4-2", **kwargs):
    options = dict(queries=(), panel=[], offer_rarity=None, encounter="", previous_augment="",
                   previous_picks=[], list_all=False)
    return report(season, RECORDS, round_, **(options | kwargs))


def test_augment_pool_uses_schedule_only_for_a_verified_version():
    assert ask(round_="4-1")["status"] == "no_offer"
    assert ask(round_="4-1", offer_rarity="棱彩")["status"] == "conflicting_offer"
    unknown = ask(replace(VERIFIED, version="19.19.2"), round_="4-1", encounter="黄金前奏")
    assert unknown["status"] == "unknown"
    assert "scheduled_offer_rounds" not in unknown


def test_encounter_uses_the_previous_offer_and_respects_a_tier_modifier():
    query = ({"name": "金蛋"}, {"name": "存心失利"})
    unknown = ask(encounter="黄金终章", queries=query)
    assert unknown["status"] == "conditional" and unknown["previous_augment_round"] == "3-2"
    modified = ask(encounter="黄金终章", previous_picks=["高级贷款+"], queries=query)
    assert modified["status"] == "conditional"
    assert modified["matches"][0]["entries"][0]["availability"] == "excluded_if_tier"
    confirmed = ask(encounter="黄金终章", previous_picks=["存心失利"], queries=query)
    assert [entry["entries"][0]["availability"] for entry in confirmed["matches"]] == ["excluded", "unknown"]


def test_panel_overrides_encounter_and_observed_variant_is_available_with_or_without_catalogue():
    query = ({"name": "金蛋"},)
    seen = [{"name": "金蛋", "rarity": "棱彩", "source": "player", "panel_state": "seen_in_round"}]
    actual = ask(encounter="黄金终章", panel=[{"name": "金蛋"}], observations=seen, queries=query)
    assert actual["status"] == "observed" and actual["offer_rarity"] == "棱彩"
    assert actual["matches"][0]["entries"][0]["availability"] == "observed"
    cached = reports_from_observations(query + ({"name": "珠光莲花 I"},), seen, "4-2")
    assert cached["status"] == "partial"
    assert cached["matches"][0]["observed_options"] == seen
    assert cached["matches"][1]["observed_options"] == []
