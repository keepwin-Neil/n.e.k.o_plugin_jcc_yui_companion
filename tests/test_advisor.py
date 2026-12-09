import asyncio
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion.advisor import advise, clean_request
from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.equipment_rules import BASIC, NORMAL
from plugin.plugins.jcc_yui_companion.reference_queries import ReferenceQueries
from plugin.plugins.jcc_yui_companion.tactics import TacticsPanel

# 19.19.1 rules list 蓝霸符 as a mana item, which the loadout check relies on.
SEASON = Season("测试赛季", "19", "S20", "19.19.1", "", {
    key: f"https://example.invalid/{key}"
    for key in ("herourl", "equipurl", "raceurl", "joburl", "hexurl", "traiturl", "lineup")
})


def hero(name, price, species, attack_range, max_mana, skill):
    return {
        "name": name, "price": price, "heroType": 0, "showHeroTag": 1, "species": species,
        "attackRange": attack_range, "maxMP": max_mana, "skillName": name + "技能", "skillDesc": skill,
    }


DATA = {
    "herourl": {
        "101": hero("坦克甲", 1, "1", "1", "50", "获得300点护盾，并对附近敌人造成魔法伤害。"),
        "102": hero("射手乙", 2, "1", "4", "0", "被动：每第三次攻击造成（【物理加成】）物理伤害。"),
        "103": hero("法师丙", 3, "2", "4", "40", "造成（【法术加成】）魔法伤害。"),
        "104": hero("治疗丁", 2, "2", "4", "60", "治疗友军，回复200点生命值，并造成（【物理加成】）物理伤害。"),
        "201": {"name": "坦克甲", "initHP": "1080", "maxMP": "50", "skillDesc": "获得500点护盾。"},
    },
    "raceurl": {
        "1": {"name": "测试羁绊", "numList": "2|3", "desc2": "(2)效果二(3)效果三"},
        "2": {"name": "另一羁绊", "numList": "2|4", "desc2": "(2)乙二(4)乙四"},
    },
    "joburl": {},
    "equipurl": {
        "10": {"name": "腰带", "type": BASIC, "basicDesc": "生命上限"},
        "11": {"name": "锁子甲", "type": BASIC, "basicDesc": "护甲"},
        "12": {"name": "斗篷", "type": BASIC, "basicDesc": "魔法抗性"},
        "13": {"name": "女神之泪", "type": BASIC, "basicDesc": "法力回复"},
        "20": {"name": "坚盾甲", "type": NORMAL, "basicDesc": "护甲、生命上限", "synthesis1": 10, "synthesis2": 11},
        "21": {"name": "魔抗衣", "type": NORMAL, "basicDesc": "魔法抗性、生命上限", "synthesis1": 10, "synthesis2": 12},
        "22": {"name": "蓝霸符", "type": NORMAL, "basicDesc": "法力回复", "synthesis1": 13, "synthesis2": 13},
        "23": {"name": "重伤刀", "type": NORMAL, "basicDesc": "物理加成", "desc": "攻击使目标受到重伤效果。",
               "synthesis1": 11, "synthesis2": 13},
        "30": {"name": "测试纹章", "type": "纹章装备", "fetterID": "1", "synthesis1": 12, "synthesis2": 13},
    },
    "hexurl": {
        "1": {"name": "小金库", "level": 1, "desc": "立即获得10金币。"},
        "2": {"name": "经验书", "level": 1, "desc": "立即获得8点经验。"},
        "3": {"name": "铁壁", "level": 2, "desc": "你的弈子们获得20护甲和魔法抗性。"},
        "4": {"name": "暴击术", "level": 2, "desc": "你的弈子们获得【技能暴击】和10%暴击几率。"},
    },
    "lineup": {
        "5001": {"detail": {"line_name": "测试阵容", "hero_location": [
            {"hero_id": "102", "equipment_id": "23", "is_carry_hero": True},
        ]}},
    },
}


def run(facts, **request):
    return advise(SEASON, DATA, facts, clean_request(request))


def test_craft_lists_options_and_spends_a_shared_component_once():
    facts = {
        "round": "3-2", "health": 70, "components": ["腰带", "锁子甲", "斗篷"],
        "board": [
            {"name": "坦克甲", "equipment": [], "equipment_complete": True},
            {"name": "射手乙", "equipment": [], "equipment_complete": True},
        ],
    }
    result = run(facts, topic="craft")

    assert {entry["item"] for entry in result["craftable"]} == {"坚盾甲", "魔抗衣"}
    assert len(result["plan"]) == 1
    assert result["plan"][0]["champion"] == "坦克甲"
    assert "前排装" in result["plan"][0]["timing"]
    assert len(result["leftover_components"]) == 1
    assert set(result["contested_components"]["腰带"]) == {"坚盾甲", "魔抗衣"}
    assert {"item": "重伤刀", "have": ["锁子甲"], "missing": "女神之泪"} in result["one_away"]


def test_craft_asks_for_components_first():
    assert run({"board": [{"name": "坦克甲"}]}, topic="craft")["status"] == "needs_components"


def test_loadout_scores_a_misfit_and_points_to_a_better_holder():
    facts = {"board": [
        {"name": "射手乙", "equipment": ["蓝霸符"], "equipment_complete": True},
        {"name": "坦克甲", "equipment": [], "equipment_complete": True},
    ]}
    result = run(facts, topic="loadout")

    row = result["champions"][0]
    assert row["champion"] == "射手乙"
    assert row["items"][0]["fit"] < 40
    assert row["fit_grade"] == "不太合适"
    assert result["swaps"][0]["to"] == "坦克甲"
    assert "不是对局胜率" in result["basis"]


def test_item_strength_combines_guide_use_and_champion_fit():
    result = run({}, topic="strength", kind="equipment", champion="射手乙")

    best = result["entries"][0]
    assert best["item"] == "重伤刀"
    assert (best["popularity"], best["carry_uses"]) == (100, 1)
    blue = next(entry for entry in result["entries"] if entry["item"] == "蓝霸符")
    assert blue["fit"] < best["fit"]


def test_augment_pairing_flags_an_economy_heavy_start():
    facts = {"augment_picks": ("小金库", "经验书")}
    result = run(facts, topic="augments", names=["铁壁", "暴击术"])

    assert "经济" in result["notes"][0]
    assert result["candidates"][0]["pairs_well"]
    assert {pick["name"] for pick in result["picked"]} == {"小金库", "经验书"}


def test_matchup_reads_damage_type_sustain_and_contested_units():
    facts = {
        "components": ["腰带", "锁子甲"],
        "board": [
            {"name": "射手乙", "equipment": [], "equipment_complete": True},
            {"name": "坦克甲", "equipment": [], "equipment_complete": True},
        ],
    }
    opponent = [{"name": "射手乙", "stars": 2, "equipment": ["重伤刀"]}, {"name": "治疗丁"}]
    result = run(facts, topic="matchup", opponent=opponent)

    armor = result["counter_items"][0]
    assert armor["need"] == "armor"
    assert armor["items"][0] == {
        "item": "坚盾甲", "ready": False, "craftable_now": True, "recipe": ["腰带", "锁子甲"],
        "champion": "坦克甲", "fit": armor["items"][0]["fit"],
    }
    assert any(entry["need"] == "重伤" for entry in result["counter_items"])
    assert result["contested"] == ["射手乙"]
    assert result["threats"][0]["champion"] == "射手乙"


def test_matchup_needs_the_opponent_board():
    assert run({}, topic="matchup")["status"] == "needs_opponent"


def test_emblem_opens_the_next_tier_on_a_unit_without_the_trait():
    facts = {
        "components": ["斗篷", "女神之泪"],
        "board": [{"name": "坦克甲"}, {"name": "射手乙"}, {"name": "法师丙"}],
    }
    result = run(facts, topic="emblems")

    option = result["options"][0]
    assert (option["emblem"], option["trait"], option["to_tier"]) == ("测试纹章", "测试羁绊", 3)
    assert option["craftable_now"] is True
    assert [holder["champion"] for holder in option["holders"]] == ["法师丙"]


def test_library_lists_a_category_without_long_effects():
    heroes = run({}, topic="library", category="hero", cost=2)
    assert [entry["name"] for entry in heroes["entries"]] == ["射手乙", "治疗丁"]
    items = run({}, topic="library", category="equipment")
    assert items["entries"][0]["kind"] == BASIC
    assert items["total"] == len(DATA["equipurl"])


DATA["herourl"]["101"]["initHP"] = "600"
NEEDS_FACTS = {
    "components": ["锁子甲"],
    "board": [{"name": "坦克甲"}, {"name": "射手乙"}, {"name": "法师丙"}],
}


def test_needs_name_missing_frontline_items_carry_items_and_near_traits():
    result = run(NEEDS_FACTS, topic="needs")

    kinds = [need["need"] for need in result["needs"]]
    assert kinds[:2] == ["前排装", "主C装备"]
    assert "羁绊" in kinds
    assert result["main_carry"] == "射手乙"
    assert "女神之泪" in result["wanted_components"]


def test_carousel_prefers_the_slot_that_completes_an_item_and_a_trait():
    slots = [{"champion": "法师丙", "item": "女神之泪"}, {"champion": "治疗丁", "item": "锁子甲"}]
    result = run(NEEDS_FACTS, topic="carousel", carousel=slots)

    assert result["slots"][0]["champion"] == "法师丙"
    assert "拿到就能合重伤刀" in result["slots"][0]["reasons"]
    assert run(NEEDS_FACTS, topic="carousel")["wanted_components"]


def test_star_stats_read_each_published_star_row():
    result = run({}, topic="stars", champion="坦克甲")

    assert [(level["stars"], level["health"]) for level in result["levels"]] == [(1, "600"), (2, "1080")]
    assert run({}, topic="stars")["status"] == "clarify"


def make_panel():
    session = CompanionSession(Mock())
    references = ReferenceQueries(session)
    return session, references, TacticsPanel(session, references)


def test_panel_keeps_library_but_drops_match_advice_after_a_new_match():
    session, references, panel = make_panel()
    references.advice = AsyncMock(side_effect=lambda facts, request: {
        "status": "ok", "topic": request["topic"], "answer_guide": "不给面板", "table_revisions": {},
    })

    async def check():
        assert (await panel.analyze({"topic": "library", "category": "hero"}))["status"] == "ok"
        assert (await panel.analyze({"topic": "craft"}))["status"] == "ok"
        analysis = panel.state()["analysis"]
        assert set(analysis) == {"library", "craft"}
        assert "answer_guide" not in analysis["craft"]
        assert analysis["library"]["request"] == {"category": "hero"}
        with session.lock:
            session.reset_match()
        assert set(panel.state()["analysis"]) == {"library"}
        assert (await panel.analyze({"topic": "nope"}))["status"] == "invalid_topic"

    asyncio.run(check())


def test_chat_tool_reports_missing_tables_and_adds_the_answer_guide():
    session, references, _ = make_panel()
    references.catalogue.tables = AsyncMock(return_value=(SEASON, {"herourl": DATA["herourl"]}, {
        "status": "ok", "version": "19.19.1", "answer_guide": "x",
    }))

    async def check():
        result = await references.advise(topic="craft")
        assert result["status"] == "unavailable"
        assert result["topic"] == "craft"
        assert "不是胜率统计" in result["answer_guide"]
        assert (await references.advise(topic="bogus"))["status"] == "invalid_topic"

    asyncio.run(check())
