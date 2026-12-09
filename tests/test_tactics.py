import asyncio
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion import YuiJccCompanion, catalogue
from plugin.plugins.jcc_yui_companion.catalogue import Season
from plugin.plugins.jcc_yui_companion.coach import MatchCoach
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.reference_queries import ReferenceQueries
from plugin.plugins.jcc_yui_companion.tactics import TacticsPanel


def test_tactics_reuses_confirmed_facts_and_clears_outdated_recommendations():
    session = CompanionSession(Mock())
    references = Mock()
    lineup = {"name": "后排阵容", "lineup_id": "123", "fit": {"matching_units": ["金克丝"]}}
    references.catalogue.lookup = AsyncMock(return_value={"options": [lineup], "version": "test"})
    action = {"item": "羊刀", "champion": "金克丝", "availability": "craft", "components_used": ["弓", "大棒"]}
    references.equipment_reference = AsyncMock(return_value=({"actions": [action]}, {"next": "先给金克丝。"}))
    tactics = TacticsPanel(session, references)
    references.catalogue.cached_season.return_value = None
    coach = MatchCoach(session, references, session.host.logger)

    async def check():
        await session.companion(action="start")
        assert (await tactics.load_lineups("fit"))["status"] == "needs_board"
        references.catalogue.lookup.assert_not_called()
        session.match.update({"round": "4-2", "health": 26, "board": ({"name": "金克丝"},),
                              "components": ("弓", "大棒")}, "player", time.monotonic())
        session.match.review.advice({"round": "4-2"}, {"priority": "survive", "next": "先补前排。"})

        assert (await tactics.load_lineups("fit"))["status"] == "ok"
        assert (await tactics.load_equipment({"champion": " 金克丝 ", "options": ["羊刀"]}))["status"] == "ok"
        inputs, request = references.equipment_reference.await_args.args
        assert inputs["components"] == ["弓", "大棒"]
        assert request == {"champion": "金克丝", "options": ["羊刀"]}
        state = tactics.state()
        assert state["lineups"]["entries"] == [lineup]
        assert state["advice"][0]["next"] == "先补前排。"
        assert state["equipment"]["actions"] == [action]
        assert state["facts"] == {"round": "4-2", "health": 26}

        await coach.coach(focus="position", snapshot={"health": 21, "gold": 12})
        state = tactics.state()
        assert state["facts"] == {"round": "4-2", "health": 21, "gold": 12}
        assert state["lineups"]["entries"] == [lineup]
        assert state["equipment"]["actions"] == [action]

        await coach.coach(focus="position", snapshot={"components": ["大棒"]})
        state = tactics.state()
        assert state["lineups"] is None and state["equipment"] is None

        round_inputs = {"board": ({"name": "金克丝"},), "components": ("大棒",)}
        assert (await tactics.load_lineups("fit"))["status"] == "ok"
        assert (await tactics.load_equipment({}))["status"] == "ok"
        await session.companion(action="new_match")
        new_state = tactics.state()
        assert new_state["lineups"] is None and new_state["equipment"] is None and new_state["facts"] == {}
        session.match.update(round_inputs, "player", time.monotonic())
        assert tactics.state()["lineups"] is None and tactics.state()["equipment"] is None

    asyncio.run(check())


def test_reporting_a_result_submits_a_response_request_without_claiming_playback():
    host = Mock()
    host.push_message.return_value = {"submitted": True}
    session = CompanionSession(host)
    tactics = TacticsPanel(session, Mock())
    plugin = SimpleNamespace(session=session, tactics=tactics)

    async def check():
        await session.companion(action="start")
        result = await YuiJccCompanion.tactics_reaction(plugin, outcome="match_win")

        response = result.unwrap()
        assert response["response_submitted"] is True
        assert "voice_played" not in response
        state = tactics.state()
        assert state["reaction_delivery"]["submitted"] is True
        notice = host.push_message.call_args.kwargs
        assert notice["ai_behavior"] == "respond"
        assert notice["target_lanlan"] == "YUI"
        assert "赢得了整局" in notice["parts"][0]["text"]

    asyncio.run(check())


def test_equipment_panel_checks_the_reported_carry_slots_and_unknown_comparison_items():
    session = CompanionSession(Mock())
    references = ReferenceQueries(session)
    season = Season("测试赛季", "19", "S20", "1.0", "", {
        "herourl": "https://example.invalid/hero", "equipurl": "https://example.invalid/equip",
    })
    data = {
        "herourl": {"101": {"name": "测试弈子", "heroType": 0, "showHeroTag": 1, "price": 1}},
        "equipurl": {
            "1": {"name": "测试成装", "type": "成型装备"},
        },
    }
    references.catalogue.tables = AsyncMock(return_value=(season, data, {"status": "ok"}))
    tactics = TacticsPanel(session, references)

    async def check():
        session.match.update({
            "round": "3-2", "board": ({"name": "测试弈子"},), "targets": ("测试弈子",),
            "carry_items": ("已装备甲", "已装备乙", "已装备丙"), "items": ("测试成装",),
        }, "player", time.monotonic())
        await tactics.load_equipment({"champion": "测试弈子", "options": ["测试成装", "没识别的装备"]})
        equipment = tactics.state()["equipment"]
        comparison, = equipment["comparisons"]
        assert comparison["free_slots"] == 0 and not comparison["wearable"]
        assert equipment["unmatched_items"] == ["没识别的装备"]
        assert not equipment.get("actions")

    asyncio.run(check())


def test_open_equipment_result_tracks_the_automatic_catalogue_refresh(monkeypatch):
    clock = SimpleNamespace(now=1.0)
    monkeypatch.setattr(catalogue, "time", SimpleNamespace(monotonic=lambda: clock.now))
    session = CompanionSession(Mock())
    references = ReferenceQueries(session)
    client = references.catalogue
    tactics = TacticsPanel(session, references)
    plugin = SimpleNamespace(references=references, tactics=tactics)
    equipment_effect = "提供 10 点攻击力"
    failing = False
    season = Season("测试赛季", "19", "S20", "1.0", "", {
        "herourl": "https://example.invalid/hero", "equipurl": "https://example.invalid/equip",
    })
    load_season = AsyncMock(return_value=season)
    monkeypatch.setattr(client, "_load_season", load_season)

    async def load_rows(_season, resource, _url):
        if resource == "herourl":
            return {"101": {"name": "测试弈子", "heroType": 0, "showHeroTag": 1, "price": 1}}
        assert resource == "equipurl"
        if failing:
            raise catalogue.SourceUnavailable("simulated outage")
        return {"1": {"name": "测试装备", "type": "成型装备", "desc": equipment_effect}}

    monkeypatch.setattr(client, "_load_rows", load_rows)
    equipment_reference = AsyncMock(wraps=references.equipment_reference)
    monkeypatch.setattr(references, "equipment_reference", equipment_reference)

    async def check():
        nonlocal equipment_effect, failing

        assert (await tactics.load_equipment({"champion": "测试弈子", "options": ["测试装备"]}))["status"] == "ok"
        state = tactics.state()["equipment"]
        assert state["comparisons"][0]["effect"] == "提供 10 点攻击力"
        assert not state["stale"]
        await YuiJccCompanion.refresh_equipment_catalogue(plugin)
        assert equipment_reference.await_count == 1

        clock.now += catalogue.REFRESH_SECONDS + 1
        failing = True
        await YuiJccCompanion.refresh_equipment_catalogue(plugin)
        state = tactics.state()["equipment"]
        assert state["comparisons"][0]["effect"] == "提供 10 点攻击力"
        assert state["stale"]
        assert equipment_reference.await_count == 1

        clock.now += catalogue.RETRY_SECONDS + 1
        failing = False
        equipment_effect = "提供 20 点攻击力"
        await YuiJccCompanion.refresh_equipment_catalogue(plugin)
        state = tactics.state()["equipment"]
        assert state["comparisons"][0]["effect"] == "提供 20 点攻击力"
        assert not state["stale"]
        await YuiJccCompanion.refresh_equipment_catalogue(plugin)
        assert equipment_reference.await_count == 2

        clock.now += catalogue.REFRESH_SECONDS + 1
        load_season.return_value = replace(season, version="1.1")
        failing = True
        await YuiJccCompanion.refresh_equipment_catalogue(plugin)
        assert tactics.state()["equipment"] == {"status": "catalogue_unavailable"}
        assert equipment_reference.await_count == 2
        clock.now += catalogue.RETRY_SECONDS + 1
        failing = False
        equipment_effect = "提供 30 点攻击力"
        await YuiJccCompanion.refresh_equipment_catalogue(plugin)
        state = tactics.state()["equipment"]
        assert state["version"] == "1.1"
        assert state["comparisons"][0]["effect"] == "提供 30 点攻击力"
        assert not state["stale"]
        session.host.push_message.assert_not_called()

    asyncio.run(check())


def test_reactions_use_confirmed_outcomes_without_ending_or_changing_the_match():
    host = Mock()
    host.push_message.return_value = {"submitted": True}
    session = CompanionSession(host)
    tactics = TacticsPanel(session, Mock())

    async def check():
        await session.companion(action="start")
        session.persona_id = "caster"
        session.match.update({"round": "4-2", "gold": 25}, "player", time.monotonic())
        result = await session.companion(action="reaction", outcome="battle_loss")
        assert result["reaction"] == {"outcome": "battle_loss", "persona": "caster", "round": "4-2"}
        assert session.mode == "quiet" and session.match.current_round == "4-2"
        assert tactics.state()["reaction"] == result["reaction"]
        host.push_message.assert_not_called()
        assert tactics.ask_for_reaction() is True
        notice = host.push_message.call_args.kwargs
        assert notice["target_lanlan"] == "YUI" and notice["ai_behavior"] == "respond"
        assert "输掉了这一轮战斗" in notice["parts"][0]["text"]
        missing = await session.companion(action="reaction")
        assert missing["status"] == "invalid_outcome"
        await session.companion(action="reaction", outcome="match_win")
        finished = await session.companion(action="finish")
        assert finished["reaction"]["outcome"] == "match_win"
        assert tactics.state()["reaction"]["round"] is None
        await session.companion(action="new_match")
        assert tactics.state()["reaction"] is None

    asyncio.run(check())
