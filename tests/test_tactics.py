import asyncio
import time
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.tactics import TacticsPanel


def test_tactics_reuses_confirmed_facts_and_clears_outdated_recommendations():
    session = CompanionSession(Mock())
    references = Mock()
    lineup = {"name": "后排阵容", "lineup_id": "123", "fit": {"matching_units": ["金克丝"]}}
    references.catalogue.lookup = AsyncMock(return_value={"options": [lineup], "version": "test"})
    action = {"item": "羊刀", "champion": "金克丝", "availability": "craft", "components_used": ["弓", "大棒"]}
    references.equipment_reference = AsyncMock(return_value=({"actions": [action]}, {"next": "先给金克丝。"}))
    tactics = TacticsPanel(session, references)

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

        await session.companion(action="new_match")
        new_state = tactics.state()
        assert new_state["lineups"] is None and new_state["equipment"] is None and new_state["facts"] == {}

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
