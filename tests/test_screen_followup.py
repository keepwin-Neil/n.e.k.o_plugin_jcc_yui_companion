import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from plugin.plugins.jcc_yui_companion import coach
from plugin.plugins.jcc_yui_companion.companion import CompanionSession, ScreenObservation
from plugin.plugins.jcc_yui_companion.look_feedback import LookStatus
from plugin.plugins.jcc_yui_companion.screen_context import SCREEN_OBSERVATION_SECONDS

OWN_BOARD = {"view": "own_board", "evidence": "玩家确认自己的棋盘"}
OPPONENT_BOARD = {
    "view": "opponent_board",
    "evidence": "玩家确认正在侦察",
    "opponent_units": [{"name": "金克丝", "stars": 2}],
}


def setup_screen(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(coach, "time", SimpleNamespace(monotonic=lambda: clock.now))
    session = CompanionSession(Mock())
    refs = Mock()
    refs.catalogue.cached_season.return_value = None
    reviewer = coach.MatchCoach(session, refs, Mock())
    session.screen_observation = ScreenObservation("current", clock.now, requested=True)
    session.mark_look_sent(clock.now)
    return clock, session, reviewer


def test_same_screen_can_follow_up_without_writing_again_and_expires_next_round(monkeypatch):
    clock, session, reviewer = setup_screen(monkeypatch)
    args = {"source": "screen", "observation_id": "current"}

    async def check():
        first = await reviewer.coach(focus="position", screen_context=OWN_BOARD, snapshot={
            "round": "4-2", "gold": 26, "board": [{"name": "金克丝"}],
        }, **args)
        assert first["status"] == "ok" and first["screen"]["visible_board"] == [{"name": "金克丝"}]
        assert session.look_result == LookStatus.READ

        clock.now += 3
        await reviewer.coach(snapshot={"gold": 22})
        revision = session.match_revision
        again = await reviewer.coach(focus="position", snapshot={"gold": 99}, **args)
        assert again["status"] == "ok" and again["facts"]["gold"] == 22
        assert session.match_revision == revision and again["screen"] == first["screen"]

        clock.now += 1
        await reviewer.coach(snapshot={"round": "4-3"})
        later = await reviewer.coach(focus="position", screen_context=OWN_BOARD, **args)
        assert later["status"] == "expired"

    asyncio.run(check())


def test_enemy_board_cannot_replace_the_players_lineup_when_asked_again(monkeypatch):
    clock, session, reviewer = setup_screen(monkeypatch)
    assert session.match.update({"round": "4-2", "board": ({"name": "娑娜"},)}, "player", clock.now - 1)

    async def check():
        args = {"source": "screen", "observation_id": "current", "focus": "position"}
        first = await reviewer.coach(screen_context=OPPONENT_BOARD, **args)
        again = await reviewer.coach(screen_context=OWN_BOARD, snapshot={"board": [{"name": "金克丝"}]}, **args)
        assert first["rules"]["priority"] == "scouting"
        assert again["status"] == "view_required"
        assert again["screen"] == {"view": "unknown"}
        assert session.match.view(clock.now)[0]["board"] == [{"name": "娑娜"}]
        clock.now += SCREEN_OBSERVATION_SECONDS + 1
        assert (await reviewer.coach(screen_context=OPPONENT_BOARD, **args))["status"] == "expired"

    asyncio.run(check())


def test_scouting_view_requires_clarification_if_it_also_reports_own_units(monkeypatch):
    _, session, reviewer = setup_screen(monkeypatch)

    async def check():
        result = await reviewer.coach(
            focus="position", source="screen", observation_id="current",
            screen_context={**OPPONENT_BOARD, "own_units": [{"name": "娑娜"}]},
        )
        assert result["status"] == "view_required" and result["screen"] == {"view": "unknown"}
        assert session.screen_observation.screen is None

    asyncio.run(check())


def test_unknown_view_can_be_resolved_and_early_round_prompts_for_a_new_match(monkeypatch):
    clock, session, reviewer = setup_screen(monkeypatch)
    session.match.update({"round": "4-7", "health": 10}, "player", clock.now - 1)
    args = {"source": "screen", "observation_id": "current", "focus": "position"}

    async def check():
        assert (await reviewer.coach(**args))["status"] == "view_required"
        new_board = await reviewer.coach(screen_context=OWN_BOARD, snapshot={"round": "2-1", "health": 100}, **args)
        assert new_board["status"] == "round_confirmation"
        assert "新一局" in new_board["rules"]["question"]
        assert session.match.view(clock.now)[0] == {"round": "4-7", "health": 10}

    asyncio.run(check())


def test_combat_followup_adds_each_side_separately_without_changing_match_facts(monkeypatch):
    clock, session, reviewer = setup_screen(monkeypatch)
    session.match.update({"round": "4-2", "gold": 22}, "player", clock.now - 1)
    args = {"source": "screen", "observation_id": "current", "focus": "position"}
    combat = {"view": "own_combat", "evidence": "确认双方参与交战"}

    async def check():
        first = await reviewer.coach(screen_context={**combat, "own_units": [{"name": "金克丝"}]}, **args)
        assert first["screen"]["opponent_units"] == []
        revision = session.match_revision
        extra = {
            **combat,
            "own_units": [{"name": "金克丝", "stars": 1}],
            "opponent_units": [{"name": "金克丝", "stars": 2}, {"name": "娑娜"}],
        }
        second = await reviewer.coach(screen_context=extra, snapshot={"gold": 99}, **args)
        assert second["screen"]["own_units"] == [{"name": "金克丝", "stars": 1}]
        assert second["screen"]["opponent_units"] == [{"name": "金克丝", "stars": 2}, {"name": "娑娜"}]
        again = await reviewer.coach(screen_context=extra, **args)
        assert again["screen"] == second["screen"]
        assert again["facts"] == {"round": "4-2", "gold": 22}
        assert session.match_revision == revision
        assert first["screen"]["own_units"] == [{"name": "金克丝"}]

    asyncio.run(check())
