import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from plugin.plugins.jcc_yui_companion import YuiJccCompanion, game_chat, game_process, game_profiles
from plugin.plugins.jcc_yui_companion.capture import RENDERER_EXECUTABLE, normalize_executable
from plugin.plugins.jcc_yui_companion.companion import CompanionSession
from plugin.plugins.jcc_yui_companion.live_dialogue import STILL_WORKING, LiveDialogue
from plugin.plugins.jcc_yui_companion.observation import BoardObservation
from plugin.plugins.jcc_yui_companion.prompts import DAILY_CHAT_GUIDE


def test_profiles_accept_names_paths_and_legacy_settings():
    custom = r"D:\Games\Elden Ring\eldenring.exe"
    profiles = game_profiles.configured_profiles({
        "game_profiles": [
            {"name": "艾尔登法环", "executables": ["EldenRing.exe", custom, "notes.txt", r"..\x.exe", 3]},
            {"name": "空的", "executables": ["readme.md"]},
            {"name": "", "executables": ["Portal2.exe"]},
            "not a profile",
        ],
        "game_chat_executables": [r"E:\Other\Play.exe", "play.exe"],
    })
    by_name = {profile.name: profile for profile in profiles}
    assert profiles[0] == game_profiles.JCC_PROFILE
    assert by_name["艾尔登法环"].executables == {"eldenring.exe"}
    assert by_name["艾尔登法环"].paths == {normalize_executable(custom)}
    assert "空的" not in by_name
    assert by_name["portal2"].executables == {"portal2.exe"}
    assert by_name["play"].paths == {normalize_executable(r"E:\Other\Play.exe")} and not by_name["play"].executables
    assert "英雄联盟" in by_name
    without_common = game_profiles.configured_profiles({"auto_detect_common_games": False})
    assert without_common == (game_profiles.JCC_PROFILE,)

    assert game_profiles.find_profile(profiles, "金铲铲") == game_profiles.JCC_PROFILE
    assert game_profiles.find_profile(profiles, "《英雄联盟》").id == "lol"
    assert game_profiles.find_profile(profiles, "lol").name == "英雄联盟"
    custom_game = game_profiles.find_profile(profiles, "  空洞骑士 ")
    assert custom_game.id == "custom:空洞骑士" and not custom_game.coached
    assert game_profiles.find_profile(profiles, "custom:空洞骑士") == custom_game
    assert game_profiles.find_profile(profiles, "") is None


def test_running_game_follows_profile_order_and_checks_full_paths(monkeypatch):
    profiles = game_profiles.configured_profiles({
        "game_profiles": [{"name": "测试游戏", "executables": [r"D:\Games\Play.exe"]}],
    })
    processes = {7: "league of legends.exe", 9: "play.exe"}
    snapshot = Mock(matching=lambda names: {pid: name for pid, name in processes.items() if name in names})
    image = Mock(return_value=r"C:\Elsewhere\Play.exe")
    monkeypatch.setattr(game_process, "windows_processes", lambda: snapshot)
    monkeypatch.setattr(game_process, "windows_api", lambda: SimpleNamespace(process_executable=image))

    assert game_process.running_game(profiles) == ("lol", True)
    image.return_value = r"d:\games\play.exe"
    assert game_process.running_game(profiles) == ("user1", True)
    processes[3] = RENDERER_EXECUTABLE
    assert game_process.running_game(profiles) == ("jcc", True)
    del processes[3], processes[7]
    image.return_value = ""
    assert game_process.running_game(profiles) == (None, False)
    processes.clear()
    assert game_process.running_game(profiles) == (None, True)


def session_with_clock(monkeypatch, settings=None):
    clock = SimpleNamespace(now=0.0, game=None, certain=True)
    host = Mock()
    host.push_message.return_value = {"submitted": True}
    host.config.set = AsyncMock()
    host.config.dump = AsyncMock(return_value={"companion": settings or {}})
    monkeypatch.setattr(game_chat, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(game_chat, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(game_chat, "running_game", lambda _: (clock.game, clock.certain))
    session = CompanionSession(host)
    asyncio.run(session.load_settings())
    return clock, session


def pushed(session, key):
    return [
        call.kwargs["parts"][0]["text"] for call in session.host.push_message.call_args_list
        if call.kwargs["coalesce_key"] == key
    ]


def test_auto_mode_switches_between_games_and_names_the_game(monkeypatch):
    clock, session = session_with_clock(monkeypatch)

    async def poll(now, game, certain=True):
        clock.now, clock.game, clock.certain = now, game, certain
        return await session.game_chat.refresh(session.role)

    async def check():
        assert await poll(0, None) is None
        entered = await poll(2, "lol")
        assert entered.after == "lol" and entered.entered("lol")
        assert session.game_chat.view()["game"]["name"] == "英雄联盟"
        assert "《英雄联盟》" in session.reply_guide() and "jcc_ 开头" in session.reply_guide()
        switched = await poll(4, "jcc")
        assert switched.left("lol") and switched.entered("jcc")
        # Unreadable process lists keep the mode for a while, then let go.
        assert await poll(6, None, certain=False) is None
        assert await poll(60, None, certain=False) is None
        left = await poll(66, None, certain=False)
        assert left.left("jcc") and left.after is None

    asyncio.run(check())
    guides = pushed(session, "jcc-game-chat")
    assert guides[0] == DAILY_CHAT_GUIDE and guides[-1] == DAILY_CHAT_GUIDE
    assert "《英雄联盟》" in guides[1] and "金铲铲之战" in guides[2]
    assert pushed(session, "jcc-game-chat-notice") == [
        "已切到游戏聊天（英雄联盟）。", "已切到游戏聊天（金铲铲之战）。", "游戏已关闭，回到日常聊天。",
    ]


def test_notices_can_be_turned_off_and_common_games_ignored(monkeypatch):
    clock, session = session_with_clock(monkeypatch, {"game_chat_notice": False, "auto_detect_common_games": False})
    assert [game["id"] for game in session.game_chat.view()["games"]] == ["jcc"]
    clock.game = "jcc"
    asyncio.run(session.game_chat.refresh(session.role))
    assert session.game_chat.active
    assert pushed(session, "jcc-game-chat-notice") == []


def test_player_can_name_the_game_for_manual_game_chat(monkeypatch):
    clock, session = session_with_clock(monkeypatch)

    async def check():
        result = await session.companion(action="game_mode", game_mode="game", game="原神")
        assert result["status"] == "ok" and "原神" in result["message"]
        assert result["game_chat"]["game"]["id"] == "genshin"
        assert "《原神》" in session.reply_guide()
        custom = await session.companion(action="game_mode", game_mode="game", game="空洞骑士")
        assert custom["game_chat"]["game"]["name"] == "空洞骑士"
        # The game name is ignored when the player switches back to daily or automatic chat.
        daily = await session.companion(action="game_mode", game_mode="daily", game="原神")
        assert not daily["game_chat"]["active"]
        panel = await YuiJccCompanion.set_game_chat_mode(SimpleNamespace(session=session), "game")
        assert panel.unwrap()["game_chat"]["game"]["name"] == "空洞骑士"

    asyncio.run(check())
    saved = [call.args[:2] for call in session.host.config.set.await_args_list]
    assert saved == [
        ("companion.game_chat_mode", "game"), ("companion.game_chat_game", "原神"),
        ("companion.game_chat_game", "空洞骑士"), ("companion.game_chat_mode", "daily"),
        ("companion.game_chat_mode", "game"),
    ]

    _, reloaded = session_with_clock(monkeypatch, {"game_chat_mode": "game", "game_chat_game": "空洞骑士"})
    assert reloaded.game_chat.view()["game"]["name"] == "空洞骑士"


def test_closing_jcc_pauses_watching_and_keeps_the_match(monkeypatch):
    clock, session = session_with_clock(monkeypatch)
    monkeypatch.setattr(session, "_capture_problem", lambda: "")
    plugin = SimpleNamespace(
        session=session, references=SimpleNamespace(warm=AsyncMock()), push_message=Mock(),
        plugin_id="jcc_yui_companion", logger=Mock(),
    )

    async def check():
        clock.game = "jcc"
        await YuiJccCompanion.detect_game_chat(plugin)
        await plugin._warmup
        plugin.references.warm.assert_awaited_once()
        await session.companion(action="watch", from_panel=True)
        session.match.update({"round": "3-2", "gold": 30}, "player", clock.now)
        clock.game, clock.now = None, 2
        await YuiJccCompanion.detect_game_chat(plugin)
        assert session.mode == "watching"
        clock.now = 9
        await YuiJccCompanion.detect_game_chat(plugin)

    asyncio.run(check())
    assert session.mode == "quiet"
    assert session.match.view(clock.now)[0]["gold"] == 30
    notice = plugin.push_message.call_args.kwargs
    assert notice["ai_behavior"] == "blind" and "继续本局" in notice["parts"][0]["text"]
    # A quiet companion is left alone when the game closes.
    assert session.pause_for_game_exit() == ""


def test_read_only_queries_answer_within_budget_and_finish_in_background():
    async def check():
        live = LiveDialogue()
        release = asyncio.Event()
        calls = []

        async def lookup(*, names=None, **_):
            calls.append(names)
            await release.wait()
            return {"status": "ok", "names": names}

        parameters = {"properties": {"names": {}}}
        tool = live.wrap("jcc_knowledge", lookup, budget=0.01, parameters=parameters)
        first = await tool(names=["无尽之刃"], _call_id="a")
        assert first == STILL_WORKING
        # The same question asked again joins the lookup that is already running.
        assert await tool(names=["无尽之刃"], _call_id="b") == STILL_WORKING
        release.set()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert await tool(names=["无尽之刃"], _call_id="c") == {"status": "ok", "names": ["无尽之刃"]}
        assert calls == [["无尽之刃"]]
        fast = await tool(names=["羊刀"])
        assert fast["status"] == "ok"
        view = live.view(live.clock())
        assert view["turns"] == 4 and view["in_progress"] == 0 and view["slow_turns"] == 2
        assert [turn["status"] for turn in view["recent"]] == ["still_working", "ok", "ok"]
        assert live.player_recently_spoke(live.clock())

    asyncio.run(check())


def test_failed_calls_are_recorded_and_raised():
    async def check():
        live = LiveDialogue()

        async def broken(**_):
            raise RuntimeError("boom")

        tool = live.wrap("jcc_coach", broken)
        try:
            await tool(focus="economy")
        except RuntimeError:
            pass
        else:
            raise AssertionError("expected the handler error")
        assert live.view(live.clock())["recent"][-1]["status"] == "error"

    asyncio.run(check())


def test_automatic_watch_comment_waits_while_the_player_is_talking(monkeypatch):
    host = Mock()
    session = CompanionSession(host)
    session.mode = "watching"
    session.watch_until = float("inf")
    capture = Mock()
    monkeypatch.setattr("plugin.plugins.jcc_yui_companion.observation.check_launch_invitation", AsyncMock())
    monkeypatch.setattr("plugin.plugins.jcc_yui_companion.observation.capture_game", capture)
    session.live.last_heard = session.live.clock()

    asyncio.run(BoardObservation(host, session).observe_board())
    capture.assert_not_called()
    assert session.live.deferred == 1 and session.next_watch > 0
    assert session.companion is not None
    status = asyncio.run(session.companion(action="status"))
    assert status["live"]["deferred_watch_cues"] == 1


def test_screen_streak_readings_replace_each_other():
    from plugin.plugins.jcc_yui_companion.match_input import TOOL_PARAMETERS, clean_snapshot

    snapshot_schema = TOOL_PARAMETERS["properties"]["snapshot"]["properties"]
    assert "win_streak" in snapshot_schema and "连胜火焰" in snapshot_schema["win_streak"]["description"]
    assert clean_snapshot({"win_streak": 3}) == {"win_streak": 3, "loss_streak": 0}
    assert clean_snapshot({"loss_streak": 2}) == {"loss_streak": 2, "win_streak": 0}
    assert clean_snapshot({"win_streak": 2, "loss_streak": 2}) == {}
    assert clean_snapshot({"win_streak": 0}) == {"win_streak": 0}
