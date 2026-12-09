import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

from plugin.plugins.jcc_yui_companion import coach, companion
from plugin.plugins.jcc_yui_companion.companion import CompanionSession, ScreenObservation
from plugin.plugins.jcc_yui_companion.look_feedback import LookStatus
from plugin.plugins.jcc_yui_companion.screen_context import SCREEN_OBSERVATION_SECONDS
from plugin.plugins.jcc_yui_companion.tactics import TacticsPanel

OWN_BOARD = {"view": "own_board", "evidence": "玩家确认自己的棋盘"}
OPPONENT_BOARD = {
    "view": "opponent_board",
    "evidence": "玩家确认正在侦察",
    "opponent_units": [{"name": "金克丝", "stars": 2}],
}


def setup_screen(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(coach, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(companion, "time", SimpleNamespace(monotonic=lambda: clock.now))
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
    session.match.update({"round": "4-7", "health": 10, "opening_encounter": "黄金终章"}, "player", clock.now - 1)
    tactics = TacticsPanel(session, reviewer.references)
    args = {"source": "screen", "observation_id": "current", "focus": "position"}

    async def check():
        assert (await reviewer.coach(**args))["status"] == "view_required"
        clock.now += 3
        assert session.match.update({"gold": 8}, "player", clock.now)
        new_board = await reviewer.coach(screen_context=OWN_BOARD, snapshot={"round": "2-1", "health": 100}, **args)
        assert new_board["status"] == "round_confirmation"
        assert "新一局" in new_board["rules"]["question"]
        status = await session.companion(action="status")
        assert status["match_needs_confirmation"] and status["match_confirmation_round"] == "2-1"
        assert session.screen_observation is None
        assert session.match.view(clock.now)[0] == {
            "round": "4-7", "health": 10, "gold": 8, "opening_encounter": "黄金终章",
        }
        assert (await reviewer.coach(focus="tempo"))["status"] == "match_confirmation"
        assert (await reviewer.augment_pool(round="2-1"))["status"] == "match_confirmation"
        assert tactics.state()["match_needs_confirmation"] and tactics.state()["facts"] == {}
        assert (await reviewer.coach(focus="tempo", source="example", snapshot={"health": 100}))["status"] == "ok"
        assert (await session.companion(action="start"))["mode"] == "idle"
        assert session.match_needs_confirmation

        await session.companion(action="new_match")
        assert (await reviewer.coach(snapshot={"round": "2-1"}))["facts"] == {"round": "2-1"}
        assert not (await session.companion(action="status"))["match_needs_confirmation"]

    asyncio.run(check())


def test_a_delayed_screenshot_from_an_older_round_expires_without_a_match_prompt(monkeypatch):
    clock, session, reviewer = setup_screen(monkeypatch)
    clock.now += 8
    assert session.match.update({"round": "4-3", "gold": 25}, "player", clock.now - 1)

    async def check():
        result = await reviewer.coach(
            focus="position", source="screen", observation_id="current",
            screen_context=OWN_BOARD, snapshot={"round": "4-2", "gold": 35},
        )
        assert result["status"] == "expired"
        assert not session.match_needs_confirmation
        assert session.match.view(clock.now)[0] == {"round": "4-3", "gold": 25}

    asyncio.run(check())


def test_continuing_after_a_round_misread_keeps_the_watch_interval_and_match_records(monkeypatch):
    clock, session, reviewer = setup_screen(monkeypatch)
    session.next_watch = clock.now + 80
    session.last_frame = b"last frame"
    session.match_board_pid = 10
    assert session.match.update({"round": "5-1", "gold": 25}, "player", clock.now - 1)

    async def check():
        await reviewer.coach(
            focus="position", source="screen", observation_id="current",
            screen_context=OWN_BOARD, snapshot={"round": "4-7"},
        )
        assert session.match_needs_confirmation
        await session.companion(action="resume_match")
        assert not session.match_needs_confirmation
        assert session.match_board_pid == 10
        assert session.next_watch == clock.now + 80 and session.last_frame == b"last frame"
        assert (await reviewer.coach(focus="tempo"))["facts"] == {"round": "5-1", "gold": 25}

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
